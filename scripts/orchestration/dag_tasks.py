import os
import json
import shutil
from monitoring.evidently.drift_detection import run_drift_check
from scripts.model_training.registry_manager import (
    evaluate_onnx_on_validation,
    promote_candidate
)


def fetch_release_from_storage(artifact_uri: str, dest_dir: str):
    """Fetches versioned release artifacts from S3-compatible storage (or local S3 mirror)."""
    os.makedirs(dest_dir, exist_ok=True)
    files = ("manifest.json", "model_quantized.onnx", "model.onnx", "scaler.pkl")

    if artifact_uri.startswith("s3://"):
        bucket, prefix = artifact_uri.replace("s3://", "", 1).rstrip("/").split("/", 1)
        access_key = os.getenv("S3_ACCESS_KEY")
        secret_key = os.getenv("S3_SECRET_KEY")

        if access_key and secret_key:
            import boto3
            s3 = boto3.client(
                "s3",
                endpoint_url=os.getenv("S3_ENDPOINT_URL", "https://storage.yandexcloud.net"),
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
            )
            for fname in files:
                s3.download_file(bucket, f"{prefix}/{fname}", os.path.join(dest_dir, fname))
        else:
            mirror_dir = os.path.join("s3_local_mirror", bucket, prefix)
            if not os.path.exists(mirror_dir):
                raise FileNotFoundError(f"Release artifacts not found in S3 mirror: {mirror_dir}")
            for fname in files:
                src = os.path.join(mirror_dir, fname)
                if os.path.exists(src):
                    shutil.copy2(src, os.path.join(dest_dir, fname))
    else:
        src_dir = artifact_uri.replace("local://", "", 1)
        for fname in files:
            src = os.path.join(src_dir, fname)
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(dest_dir, fname))


def check_drift_callable(**context) -> bool:
    """Evaluates Data Drift, Concept Drift & Performance Decay via Evidently AI."""
    retrain_needed = run_drift_check(threshold=0.35, cooldown_hours=24, inject_drift=False)
    print(f"Drift & Decay check completed. Retraining triggered: {retrain_needed}")
    return retrain_needed


def validate_and_compare_callable(**context) -> dict:
    """Downloads release manifest & ONNX artifacts from S3 URI, verifies SHA256, and evaluates on validation set."""
    ti = context.get("ti")
    xcom_meta = ti.xcom_pull(task_ids="retrain_and_quantize_model") if ti else None

    if isinstance(xcom_meta, dict) and "artifact_uri" in xcom_meta:
        artifact_uri = xcom_meta["artifact_uri"]
    else:
        with open("models/latest_manifest.json", encoding="utf-8") as f:
            artifact_uri = json.load(f)["artifact_uri"]

    staging_dir = os.path.join("/tmp", "airflow_candidate_eval")
    fetch_release_from_storage(artifact_uri, staging_dir)

    with open(os.path.join(staging_dir, "manifest.json"), encoding="utf-8") as f:
        manifest = json.load(f)

    model_path = os.path.join(staging_dir, "model_quantized.onnx")
    scaler_path = os.path.join(staging_dir, "scaler.pkl")

    eval_metrics = evaluate_onnx_on_validation(
        model_path=model_path,
        scaler_path=scaler_path,
        expected_sha256=manifest["model_sha256"]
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
        "brier_score": eval_metrics["brier_score"]
    }
    print(f"Candidate validated from S3 URI: {json.dumps(candidate_payload)}")
    return candidate_payload


def promote_model_callable(**context) -> dict:
    """Promotes Candidate to Champion and returns full deployment metadata (version, artifact_uri, model_sha256)."""
    ti = context["ti"]
    candidate_payload = ti.xcom_pull(task_ids="validate_candidate_model")
    result = promote_candidate(candidate_payload, reason="Airflow automated drift retraining")

    if not result["promoted"]:
        raise RuntimeError(f"Model promotion blocked by quality gate: {result['message']}")

    champ = result["active_champion"]
    deployment_spec = {
        "version": champ["version"],
        "artifact_uri": champ["artifact_uri"],
        "model_sha256": champ["sha256"]
    }
    print(f"Model promoted to Champion: {json.dumps(deployment_spec)}")
    return deployment_spec
