"""Airflow callables for the credit-scoring retraining workflow.

Airflow workers resolve storage credentials from their own environment first,
then from Airflow Variables. Credentials are never logged. The local S3 mirror
is permitted only in an explicitly local/non-production execution context.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from monitoring.airflow_drift import run_drift_check
from scripts.model_training.registry_manager import (
    evaluate_onnx_on_validation,
    promote_candidate,
)

PROJECT_ROOT = Path(os.getenv("MLOPS_PROJECT_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
RELEASE_FILES = (
    "manifest.json",
    "model_quantized.onnx",
    "model.onnx",
    "scaler.pkl",
    "metrics.json",
)
REQUIRED_DVC_ASSETS = (
    "data/processed/reference.csv",
    "data/processed/current.csv",
    "data/processed/validation.csv",
    "models/latest_manifest.json",
)


def _airflow_variable(name: str, default: str | None = None) -> str | None:
    """Read a Variable at task runtime; importing this module does not require Airflow."""
    try:
        from airflow.sdk import Variable
    except ImportError:
        try:
            from airflow.models import Variable
        except ImportError:
            return default
        # Airflow 2.x compatibility path (not used by the supplied Airflow 3 image).
        try:
            return Variable.get(name, default_var=default)
        except Exception:
            return default

    try:
        # The Airflow 3 Task SDK renamed `default_var` to `default`.
        return Variable.get(name, default=default)
    except Exception:
        # Fail closed later for production S3 operations; do not print DB details
        # or any value that might contain a secret.
        return default


def _setting(env_name: str, variable_name: str, default: str | None = None) -> str | None:
    value = os.getenv(env_name)
    if value:
        return value
    return _airflow_variable(variable_name, default)


def _storage_config() -> dict[str, str | None]:
    return {
        "bucket": _setting("S3_BUCKET", "s3_bucket", "credit-scoring-mlops-production-bucket"),
        "access_key": os.getenv("S3_ACCESS_KEY") or os.getenv("AWS_ACCESS_KEY_ID")
        or _airflow_variable("s3_access_key"),
        "secret_key": os.getenv("S3_SECRET_KEY") or os.getenv("AWS_SECRET_ACCESS_KEY")
        or _airflow_variable("s3_secret_key"),
        "endpoint_url": _setting(
            "S3_ENDPOINT_URL", "s3_endpoint_url", "https://storage.yandexcloud.net"
        ),
        "region": _setting("AWS_DEFAULT_REGION", "s3_region", "ru-central1"),
        "registry_key": os.getenv("S3_REGISTRY_KEY", "models/registry.json"),
    }


def _is_production() -> bool:
    return os.getenv("MLOPS_ENVIRONMENT", "local").strip().lower() == "production"


def _airflow_integration_test_mode() -> bool:
    return os.getenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "false").strip().lower() == "true"


def _configure_integration_test_dvc_remote(dvc_executable: str) -> None:
    """Point the test worker at its namespace-local S3 endpoint; never touch production."""
    if not _airflow_integration_test_mode():
        return
    if os.getenv("MLOPS_ENVIRONMENT", "").strip().lower() != "local":
        raise RuntimeError("Airflow integration-test DVC configuration requires MLOPS_ENVIRONMENT=local")

    namespace = os.getenv("MLOPS_KUBERNETES_NAMESPACE", "").strip()
    if namespace != "mlops-airflow-test":
        raise RuntimeError("Airflow integration-test DVC configuration is pinned to mlops-airflow-test")

    config = _storage_config()
    expected_endpoint = f"http://seaweedfs.{namespace}.svc.cluster.local:8333"
    if config["endpoint_url"] != expected_endpoint:
        raise RuntimeError("Airflow integration-test DVC endpoint is not the namespace-local SeaweedFS service")
    if not str(config["bucket"] or "").startswith("credit-scoring-airflow-integration-"):
        raise RuntimeError("Airflow integration-test DVC bucket must be unique to a run")

    commands = (
        [dvc_executable, "remote", "modify", "yandex-s3", "url", f"s3://{config['bucket']}/dvc-store"],
        [dvc_executable, "remote", "modify", "yandex-s3", "endpointurl", expected_endpoint],
        [dvc_executable, "remote", "modify", "yandex-s3", "use_ssl", "false"],
    )
    for command in commands:
        subprocess.run(command, cwd=PROJECT_ROOT, check=True, capture_output=True, text=True)


def _local_mirror_allowed() -> bool:
    mode = os.getenv("S3_STORAGE_MODE", "auto").strip().lower()
    return mode in {"auto", "local", "mirror"} and not _is_production()


def _s3_client(required: bool = False):
    config = _storage_config()
    access_key = config["access_key"]
    secret_key = config["secret_key"]
    if not access_key or not secret_key:
        if required or _is_production() or os.getenv("S3_STORAGE_MODE", "auto").lower() == "s3":
            raise RuntimeError(
                "S3 credentials are missing. Set Airflow Variables "
                "s3_access_key and s3_secret_key (or inject AWS/S3 environment variables)."
            )
        return None

    import boto3

    return boto3.client(
        "s3",
        endpoint_url=config["endpoint_url"],
        region_name=config["region"],
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
    )


def _runtime_env() -> dict[str, str]:
    """Build a child-process environment for DVC without exposing values in logs."""
    config = _storage_config()
    env = os.environ.copy()
    if config["access_key"]:
        env["AWS_ACCESS_KEY_ID"] = str(config["access_key"])
        env["S3_ACCESS_KEY"] = str(config["access_key"])
    if config["secret_key"]:
        env["AWS_SECRET_ACCESS_KEY"] = str(config["secret_key"])
        env["S3_SECRET_KEY"] = str(config["secret_key"])
    if config["endpoint_url"]:
        env["S3_ENDPOINT_URL"] = str(config["endpoint_url"])
        env["AWS_ENDPOINT_URL"] = str(config["endpoint_url"])
    if config["region"]:
        env["AWS_DEFAULT_REGION"] = str(config["region"])
    if config["bucket"]:
        env["S3_BUCKET"] = str(config["bucket"])
    return env


def _sync_dvc_lock_from_storage() -> Path:
    """Download the exact DVC pipeline lock produced by the latest Trainer run."""
    config = _storage_config()
    lock_path = PROJECT_ROOT / "dvc.lock"
    client = _s3_client(required=_is_production())

    if client is not None:
        try:
            client.download_file(str(config["bucket"]), "dvc-state/dvc.lock", str(lock_path))
        except Exception as exc:
            # Do not require botocore just to import this module in non-S3 test
            # environments. Only treat explicit object-not-found responses as seed state.
            response = getattr(exc, "response", {})
            error_code = response.get("Error", {}).get("Code", "") if isinstance(response, dict) else ""
            if error_code not in {"404", "NoSuchKey", "NotFound"}:
                raise
            raise FileNotFoundError(
                "The DVC lockfile is not present in the S3 remote. Seed the remote once "
                "from the Trainer image before enabling the Airflow DAG."
            ) from exc
    elif _local_mirror_allowed():
        mirror_lock = PROJECT_ROOT / "s3_local_mirror" / str(config["bucket"]) / "dvc-state/dvc.lock"
        if mirror_lock.is_file():
            shutil.copy2(mirror_lock, lock_path)
        elif not lock_path.is_file():
            raise FileNotFoundError(
                "No dvc.lock was found locally or in the local mirror. Run the Trainer pipeline once first."
            )
    else:
        raise RuntimeError("Production DVC state must be loaded from S3; local fallback is disabled.")

    # DVC uses Git SCM to detect the pipeline state. This image has a minimal
    # Git repository, so register the downloaded lockfile before `dvc pull`.
    subprocess.run(["git", "add", "dvc.lock"], cwd=PROJECT_ROOT, check=True)
    staged = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=PROJECT_ROOT,
        check=False,
    )
    if staged.returncode == 1:
        subprocess.run(
            [
                "git", "-c", "user.name=MLOps Airflow", "-c",
                "user.email=airflow-image@localhost.invalid", "commit", "-m",
                "Sync DVC lockfile from S3",
            ],
            cwd=PROJECT_ROOT,
            check=True,
        )
    elif staged.returncode != 0:
        raise RuntimeError("Unable to inspect the staged DVC lockfile in the Airflow worker Git context.")
    return lock_path


def _ensure_dvc_assets() -> None:
    """Pull the latest locked data/model snapshot into an Airflow worker."""
    dvc_executable = shutil.which("dvc")
    if not dvc_executable or not (PROJECT_ROOT / "dvc.yaml").is_file():
        raise RuntimeError(
            "Airflow worker lacks DVC or the project metadata. Build and deploy deployment/docker/Dockerfile.airflow."
        )

    _configure_integration_test_dvc_remote(dvc_executable)
    _sync_dvc_lock_from_storage()
    subprocess.run(
        [
            dvc_executable,
            "pull",
            "data/processed/reference.csv",
            "data/processed/current.csv",
            "data/processed/validation.csv",
            "models/latest_manifest.json",
        ],
        cwd=PROJECT_ROOT,
        env=_runtime_env(),
        check=True,
    )

    missing = [rel for rel in REQUIRED_DVC_ASSETS if not (PROJECT_ROOT / rel).is_file()]
    if missing:
        raise FileNotFoundError(
            "DVC pull completed but required project assets are still missing: "
            + ", ".join(missing)
        )


def _registry_path() -> Path:
    path = PROJECT_ROOT / "models" / "registry.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _sync_registry_from_storage() -> Path:
    """Refresh the model registry from S3 so Airflow workers do not rely on local state."""
    config = _storage_config()
    registry_path = _registry_path()
    client = _s3_client(required=_is_production())

    if client is not None:
        try:
            client.download_file(str(config["bucket"]), str(config["registry_key"]), str(registry_path))
        except Exception as exc:
            # Do not require botocore just to import this module in non-S3 test
            # environments. Only treat explicit object-not-found responses as seed state.
            response = getattr(exc, "response", {})
            error_code = response.get("Error", {}).get("Code", "") if isinstance(response, dict) else ""
            if error_code not in {"404", "NoSuchKey", "NotFound"}:
                raise
            if not registry_path.exists():
                registry_path.write_text(
                    json.dumps(
                        {"champion": None, "candidate": None, "previous_champion": None, "history": []},
                        indent=2,
                    ),
                    encoding="utf-8",
                )
        return registry_path

    if _local_mirror_allowed():
        mirror = PROJECT_ROOT / "s3_local_mirror" / str(config["bucket"]) / str(config["registry_key"])
        if mirror.is_file():
            shutil.copy2(mirror, registry_path)

    if not registry_path.exists():
        registry_path.write_text(
            json.dumps(
                {"champion": None, "candidate": None, "previous_champion": None, "history": []},
                indent=2,
            ),
            encoding="utf-8",
        )
    return registry_path


def _persist_registry_to_storage(registry_path: Path) -> None:
    config = _storage_config()
    client = _s3_client(required=_is_production())
    if client is not None:
        client.upload_file(str(registry_path), str(config["bucket"]), str(config["registry_key"]))
        return

    if not _local_mirror_allowed():
        raise RuntimeError("Local registry persistence is disabled outside local/mirror mode.")

    mirror = PROJECT_ROOT / "s3_local_mirror" / str(config["bucket"]) / str(config["registry_key"])
    mirror.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(registry_path, mirror)


def fetch_release_from_storage(artifact_uri: str, dest_dir: str) -> None:
    """Fetch a release from S3 or the explicitly local mirror and verify completeness."""
    destination = Path(dest_dir)
    destination.mkdir(parents=True, exist_ok=True)

    if artifact_uri.startswith("s3://"):
        bucket_prefix = artifact_uri.removeprefix("s3://").strip("/")
        bucket, separator, prefix = bucket_prefix.partition("/")
        if not separator or not bucket or not prefix:
            raise ValueError(f"Invalid S3 artifact URI: {artifact_uri}")

        client = _s3_client(required=_is_production())
        if client is not None:
            for filename in RELEASE_FILES:
                client.download_file(bucket, f"{prefix.rstrip('/')}/{filename}", str(destination / filename))
        elif _local_mirror_allowed():
            mirror_dir = PROJECT_ROOT / "s3_local_mirror" / bucket / prefix
            for filename in RELEASE_FILES:
                source = mirror_dir / filename
                if not source.is_file():
                    raise FileNotFoundError(f"Release file is missing from local mirror: {source}")
                shutil.copy2(source, destination / filename)
        else:
            raise RuntimeError("S3 is required in production; local mirror fallback is disabled.")
    elif artifact_uri.startswith("local://"):
        source_dir = Path(artifact_uri.removeprefix("local://"))
        if not source_dir.is_absolute():
            source_dir = PROJECT_ROOT / source_dir
        for filename in RELEASE_FILES:
            source = source_dir / filename
            if source.is_file():
                shutil.copy2(source, destination / filename)
    else:
        raise ValueError(f"Unsupported artifact URI: {artifact_uri}")

    missing = [name for name in RELEASE_FILES if not (destination / name).is_file()]
    if missing:
        raise FileNotFoundError(f"Release is incomplete; missing files: {', '.join(missing)}")


def _restore_champion_for_drift() -> None:
    """Materialize the active Champion release for drift/performance evaluation.

    DVC's latest model output may be a rejected candidate. Drift must evaluate
    the deployed Champion, so model/scaler/baseline metrics come from the
    immutable release referenced by the central registry. On first bootstrap,
    use the latest seeded release manifest until an initial Champion is promoted.
    """
    registry_path = _sync_registry_from_storage()
    with registry_path.open(encoding="utf-8") as handle:
        registry = json.load(handle)

    champion = registry.get("champion")
    if champion and champion.get("artifact_uri"):
        artifact_uri = str(champion["artifact_uri"])
    else:
        manifest_path = PROJECT_ROOT / "models/latest_manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError(
                "No Champion is registered and no initial models/latest_manifest.json exists. "
                "Seed the DVC/S3 release once before enabling drift detection."
            )
        with manifest_path.open(encoding="utf-8") as handle:
            artifact_uri = str(json.load(handle)["artifact_uri"])

    champion_dir = Path("/tmp/airflow_champion_release")
    if champion_dir.exists():
        shutil.rmtree(champion_dir)
    fetch_release_from_storage(artifact_uri, str(champion_dir))

    model_dir = PROJECT_ROOT / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    for filename in ("model_quantized.onnx", "scaler.pkl", "metrics.json"):
        shutil.copy2(champion_dir / filename, model_dir / filename)


def check_drift_callable(**context: Any) -> bool:
    """Evaluate drift against the deployed Champion and the latest DVC data window."""
    _ensure_dvc_assets()
    _restore_champion_for_drift()
    previous_cwd = Path.cwd()
    try:
        os.chdir(PROJECT_ROOT)
        current_path = PROJECT_ROOT / "data/processed/current.csv"
        cooldown_hours = 24
        if (
            _airflow_integration_test_mode()
            and os.getenv("MLOPS_INTEGRATION_TEST_FORCE_DRIFT", "false").strip().lower() == "true"
        ):
            # This deterministic synthetic scenario is only enabled by the isolated
            # test profile; production observations are never modified or replaced.
            from scripts.data.generate_drift_scenario import generate_scenario

            current_path = Path(
                generate_scenario(
                    "covariate_drift",
                    output_path=str(PROJECT_ROOT / "data/simulation/airflow_integration_covariate_drift.csv"),
                )
            )
            cooldown_hours = 0

        retrain_needed = run_drift_check(
            current_path=str(current_path),
            reference_path=str(PROJECT_ROOT / "data/processed/reference.csv"),
            threshold=0.35,
            cooldown_hours=cooldown_hours,
            inject_drift=False,
        )
    finally:
        os.chdir(previous_cwd)
    print(f"Drift & decay check completed. Retraining triggered: {retrain_needed}")
    return bool(retrain_needed)


def validate_and_compare_callable(**context: Any) -> dict[str, Any]:
    """Restore the DVC-published trainer manifest and evaluate hold-out metrics."""
    _ensure_dvc_assets()

    manifest_path = PROJECT_ROOT / "models/latest_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(
            "DVC pull completed but models/latest_manifest.json does not exist."
        )
    with manifest_path.open(encoding="utf-8") as handle:
        manifest_meta = json.load(handle)
    if not isinstance(manifest_meta, dict):
        raise ValueError("models/latest_manifest.json must contain a JSON object.")
    artifact_uri = str(manifest_meta.get("artifact_uri", "")).strip()
    if not artifact_uri:
        raise ValueError("models/latest_manifest.json does not define artifact_uri.")
    staging_dir = Path("/tmp/airflow_candidate_eval")
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    fetch_release_from_storage(artifact_uri, str(staging_dir))

    with (staging_dir / "manifest.json").open(encoding="utf-8") as handle:
        manifest = json.load(handle)

    eval_metrics = evaluate_onnx_on_validation(
        model_path=str(staging_dir / "model_quantized.onnx"),
        scaler_path=str(staging_dir / "scaler.pkl"),
        val_csv_path=str(PROJECT_ROOT / "data/processed/validation.csv"),
        expected_sha256=manifest["model_sha256"],
    )
    candidate_payload = {
        "version": manifest["model_version"],
        "artifact_uri": manifest["artifact_uri"],
        "manifest_uri": manifest.get("manifest_uri", f"{manifest['artifact_uri']}manifest.json"),
        "sha256": eval_metrics["sha256"],
        "roc_auc": eval_metrics["roc_auc"],
        "f1_score": eval_metrics["f1_score"],
        "precision": eval_metrics["precision"],
        "recall": eval_metrics["recall"],
        "brier_score": eval_metrics["brier_score"],
    }
    print(
        "Candidate validated: "
        + json.dumps({k: v for k, v in candidate_payload.items() if k != "manifest_uri"})
    )
    return candidate_payload


def promote_model_callable(**context: Any) -> dict[str, Any]:
    """Apply quality gates and persist Champion state centrally in S3."""
    ti = context["ti"]
    candidate_payload = ti.xcom_pull(task_ids="validate_candidate_model")
    if not isinstance(candidate_payload, dict):
        raise RuntimeError("Validated candidate metadata is missing from Airflow XCom.")

    registry_path = _sync_registry_from_storage()
    result = promote_candidate(
        candidate_payload,
        reason="Airflow automated drift retraining",
        registry_path=str(registry_path),
    )
    _persist_registry_to_storage(registry_path)

    if not result["promoted"]:
        raise RuntimeError(f"Model promotion blocked by quality gate: {result['message']}")

    champion = result["active_champion"]
    deployment_spec = {
        "version": champion["version"],
        "artifact_uri": champion["artifact_uri"],
        "model_sha256": champion["sha256"],
    }
    print(f"Model promoted to Champion: {json.dumps(deployment_spec)}")
    return deployment_spec
