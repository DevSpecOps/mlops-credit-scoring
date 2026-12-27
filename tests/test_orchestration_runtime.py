"""Regression tests for the Airflow/DVC runtime integration."""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from scripts.model_training import package_release
from scripts.orchestration import dag_tasks, publish_dvc_state


def _write_release(directory: Path, source: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for filename in ("manifest.json", "model_quantized.onnx", "model.onnx", "scaler.pkl", "metrics.json"):
        (directory / filename).write_text(f"{source}:{filename}", encoding="utf-8")


def test_release_package_copies_dvc_metrics_into_versioned_release(tmp_path, monkeypatch):
    import json

    project = tmp_path / "project"
    models = project / "models"
    models.mkdir(parents=True)
    data = project / "data" / "processed"
    data.mkdir(parents=True)

    version = "airflow-integration-baseline"
    (models / ".current_build_version").write_text(version, encoding="utf-8")
    (models / "model.onnx").write_bytes(b"fp32-onnx")
    (models / "model_quantized.onnx").write_bytes(b"int8-onnx")
    (models / "scaler.pkl").write_bytes(b"scaler")
    metrics = {
        "roc_auc": 0.985,
        "f1_score": 0.9237,
        "recall": 0.9008,
        "precision": 0.9478,
        "brier_score": 0.0361,
    }
    metrics_path = models / "metrics.json"
    metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
    (data / "reference.csv").write_text("feature_0,target\n0.1,1\n", encoding="utf-8")

    monkeypatch.chdir(project)
    monkeypatch.setenv("S3_BUCKET", "credit-scoring-airflow-integration-test")
    monkeypatch.setenv("S3_STORAGE_MODE", "local")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
    for key in ("S3_ACCESS_KEY", "S3_SECRET_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(key, raising=False)

    manifest = package_release.build_release_manifest()
    release_dir = models / "releases" / version

    assert json.loads((release_dir / "metrics.json").read_text(encoding="utf-8")) == metrics
    assert manifest["model_version"] == version
    mirrored_metrics = (
        project
        / "s3_local_mirror"
        / "credit-scoring-airflow-integration-test"
        / "models"
        / "releases"
        / version
        / "metrics.json"
    )
    assert json.loads(mirrored_metrics.read_text(encoding="utf-8")) == metrics


def test_drift_uses_registered_champion_not_latest_candidate(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    models = project_root / "models"
    models.mkdir(parents=True)
    registry_path = models / "registry.json"
    registry_path.write_text(
        json.dumps({"champion": {"artifact_uri": "s3://bucket/releases/champion/"}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(dag_tasks, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(dag_tasks, "_sync_registry_from_storage", lambda: registry_path)
    fetched = []

    def fake_fetch(artifact_uri: str, destination: str) -> None:
        fetched.append(artifact_uri)
        _write_release(Path(destination), artifact_uri)

    monkeypatch.setattr(dag_tasks, "fetch_release_from_storage", fake_fetch)
    dag_tasks._restore_champion_for_drift()

    assert fetched == ["s3://bucket/releases/champion/"]
    assert (models / "metrics.json").read_text(encoding="utf-8").startswith(
        "s3://bucket/releases/champion/"
    )


def test_drift_bootstrap_uses_seeded_manifest_without_champion(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    models = project_root / "models"
    models.mkdir(parents=True)
    registry_path = models / "registry.json"
    registry_path.write_text(json.dumps({"champion": None}), encoding="utf-8")
    (models / "latest_manifest.json").write_text(
        json.dumps({"artifact_uri": "s3://bucket/releases/seed/"}), encoding="utf-8"
    )

    monkeypatch.setattr(dag_tasks, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(dag_tasks, "_sync_registry_from_storage", lambda: registry_path)
    fetched = []

    def fake_fetch(artifact_uri: str, destination: str) -> None:
        fetched.append(artifact_uri)
        _write_release(Path(destination), artifact_uri)

    monkeypatch.setattr(dag_tasks, "fetch_release_from_storage", fake_fetch)
    dag_tasks._restore_champion_for_drift()

    assert fetched == ["s3://bucket/releases/seed/"]


def test_drift_bootstrap_fails_clearly_without_seeded_manifest(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    models = project_root / "models"
    models.mkdir(parents=True)
    registry_path = models / "registry.json"
    registry_path.write_text(json.dumps({"champion": None}), encoding="utf-8")
    monkeypatch.setattr(dag_tasks, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(dag_tasks, "_sync_registry_from_storage", lambda: registry_path)

    with pytest.raises(FileNotFoundError, match="Seed the DVC/S3 release once"):
        dag_tasks._restore_champion_for_drift()


def test_release_upload_fails_closed_in_production_without_credentials(tmp_path, monkeypatch):
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    for filename in ("model.onnx", "model_quantized.onnx", "scaler.pkl", "metrics.json", "manifest.json"):
        (release_dir / filename).write_text("artifact", encoding="utf-8")

    for key in ("S3_ACCESS_KEY", "S3_SECRET_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "production")
    monkeypatch.setenv("S3_STORAGE_MODE", "s3")

    with pytest.raises(RuntimeError, match="S3 release upload is required"):
        package_release.upload_release_to_storage(str(release_dir), "bucket", "models/releases/test")


def test_dvc_lock_publish_fails_closed_in_production_without_credentials(tmp_path, monkeypatch):
    (tmp_path / "dvc.lock").write_text("stages: []\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for key in ("S3_ACCESS_KEY", "S3_SECRET_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "production")
    monkeypatch.setenv("S3_STORAGE_MODE", "s3")

    with pytest.raises(RuntimeError, match="S3 credentials are required in production"):
        publish_dvc_state.main()


def test_deploy_task_updates_configmap_for_init_and_api_containers():
    dag_source = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "orchestration"
        / "retraining_dag.py"
    ).read_text(encoding="utf-8")
    assert 'API_CONFIGMAP_NAME = os.getenv("MLOPS_API_CONFIGMAP_NAME", "scoring-api-config")' in dag_source
    assert '"MLOPS_API_CONFIGMAP_NAME": API_CONFIGMAP_NAME' in dag_source
    assert '"MLOPS_API_DEPLOYMENT_NAME": API_DEPLOYMENT_NAME' in dag_source
    assert '"MODEL_SHA256": "{{ ti.xcom_pull(task_ids=\'promote_and_register_model\')[\'model_sha256\'] }}"' in dag_source
    assert 'DEPLOY_IMAGE = os.getenv("MLOPS_DEPLOY_IMAGE")' in dag_source
    assert '"ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-airflow:{{ var.value.trainer_image_tag }}"' in dag_source
    assert 'image=DEPLOY_IMAGE' in dag_source
    deploy_source = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "orchestration"
        / "deploy_api_from_kubernetes.py"
    ).read_text(encoding="utf-8")
    assert "patch_namespaced_config_map" in deploy_source
    assert "patch_namespaced_deployment" in deploy_source
    assert "_wait_for_rollout" in deploy_source
    assert 'cmds=["python", "-m", "scripts.orchestration.deploy_api_from_kubernetes"]' in dag_source
    assert 'API_DEPLOYMENT_NAME = os.getenv("MLOPS_API_DEPLOYMENT_NAME", "credit-scoring-api")' in dag_source
    assert "kubectl patch configmap" not in dag_source
    assert "kubectl rollout restart" not in dag_source


def test_python_deployer_patches_only_target_config_and_waits_for_rollout(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace

    from scripts.orchestration import deploy_api_from_kubernetes as deployer

    events = []

    class FakeCoreApi:
        def patch_namespaced_config_map(self, name, namespace, body):
            events.append(("configmap", name, namespace, body))

    class FakeAppsApi:
        def patch_namespaced_deployment(self, name, namespace, body):
            events.append(("deployment", name, namespace, body))

        def read_namespaced_deployment(self, name, namespace):
            events.append(("read", name, namespace))
            return SimpleNamespace(
                metadata=SimpleNamespace(generation=3),
                spec=SimpleNamespace(replicas=2),
                status=SimpleNamespace(
                    observed_generation=3,
                    updated_replicas=2,
                    available_replicas=2,
                    ready_replicas=2,
                    unavailable_replicas=0,
                    conditions=[],
                ),
            )

    class FakeApiException(Exception):
        pass

    client_module = ModuleType("kubernetes.client")
    client_module.CoreV1Api = FakeCoreApi
    client_module.AppsV1Api = FakeAppsApi
    rest_module = ModuleType("kubernetes.client.rest")
    rest_module.ApiException = FakeApiException
    config_module = SimpleNamespace(load_incluster_config=lambda: events.append(("incluster",)))
    kubernetes_module = ModuleType("kubernetes")
    kubernetes_module.client = client_module
    kubernetes_module.config = config_module
    monkeypatch.setitem(sys.modules, "kubernetes", kubernetes_module)
    monkeypatch.setitem(sys.modules, "kubernetes.client", client_module)
    monkeypatch.setitem(sys.modules, "kubernetes.client.rest", rest_module)

    for name, value in {
        "MLOPS_KUBERNETES_NAMESPACE": "mlops-airflow-test",
        "MLOPS_API_CONFIGMAP_NAME": "scoring-api-config",
        "MLOPS_API_DEPLOYMENT_NAME": "credit-scoring-api",
        "MODEL_VERSION": "v-test-20261227",
        "MODEL_URI": "s3://isolated-bucket/models/releases/v-test-20261227/",
        "MODEL_SHA256": "a" * 64,
        "MLOPS_DEPLOY_ROLLOUT_TIMEOUT_SECONDS": "60",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(deployer.time, "sleep", lambda seconds: None)

    deployer.deploy_promoted_model()

    config_patch = next(event for event in events if event[0] == "configmap")
    deployment_patch = next(event for event in events if event[0] == "deployment")
    assert config_patch[1:3] == ("scoring-api-config", "mlops-airflow-test")
    assert config_patch[3]["data"] == {
        "MODEL_VERSION": "v-test-20261227",
        "MODEL_URI": "s3://isolated-bucket/models/releases/v-test-20261227/",
        "MODEL_SHA256": "a" * 64,
    }
    assert deployment_patch[1:3] == ("credit-scoring-api", "mlops-airflow-test")
    assert deployment_patch[3]["spec"]["template"]["metadata"]["annotations"][
        "mlops.dev/model-version"
    ] == "v-test-20261227"
    assert any(event[0] == "read" for event in events)


def test_python_deployer_rejects_invalid_model_digest_before_kubernetes_access(monkeypatch):
    from scripts.orchestration import deploy_api_from_kubernetes as deployer

    monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "mlops-airflow-test")
    monkeypatch.setenv("MLOPS_API_CONFIGMAP_NAME", "scoring-api-config")
    monkeypatch.setenv("MLOPS_API_DEPLOYMENT_NAME", "credit-scoring-api")
    monkeypatch.setenv("MODEL_VERSION", "v-test")
    monkeypatch.setenv("MODEL_URI", "s3://bucket/model/")
    monkeypatch.setenv("MODEL_SHA256", "not-a-sha256")

    with pytest.raises(ValueError, match="64-character hexadecimal SHA-256"):
        deployer.deploy_promoted_model()


def test_trainer_uses_secret_reference_instead_of_rendered_secret_values():
    dag_source = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "orchestration"
        / "retraining_dag.py"
    ).read_text(encoding="utf-8")
    assert 'V1SecretEnvSource(' in dag_source
    assert 'name="scoring-s3-credentials", optional=False' in dag_source
    assert 'name="scoring-api-secrets"' not in dag_source
    assert '"S3_ACCESS_KEY": "{{ var.value.s3_access_key }}"' not in dag_source
    assert '"S3_SECRET_KEY": "{{ var.value.s3_secret_key }}"' not in dag_source


def test_airflow_drift_runs_evidently_and_writes_native_snapshots(tmp_path, monkeypatch):
    import numpy as np
    import pandas as pd

    from monitoring.airflow_drift import _safe_roc_auc
    assert _safe_roc_auc(np.array([1, 1, 1]), np.array([0.7, 0.8, 0.9])) is None
    assert _safe_roc_auc(np.array([0, 1, 0, 1]), np.array([0.1, 0.8, 0.3, 0.9])) == 1.0
    from monitoring.airflow_drift import run_drift_check

    rng = np.random.default_rng(42)
    reference = pd.DataFrame(rng.normal(0, 1, size=(300, 20)), columns=[f"feature_{i}" for i in range(20)])
    current = reference.iloc[:150].copy()
    for index in range(8):
        current[f"feature_{index}"] += 4.0

    ref_path = tmp_path / "reference.csv"
    cur_path = tmp_path / "current.csv"
    reference.to_csv(ref_path, index=False)
    current.to_csv(cur_path, index=False)
    monkeypatch.chdir(tmp_path)

    triggered = run_drift_check(
        current_path=str(cur_path),
        reference_path=str(ref_path),
        threshold=0.35,
        min_window_size=100,
        cooldown_hours=0,
    )

    summary = json.loads((tmp_path / "monitoring/reports/drift_metrics.json").read_text(encoding="utf-8"))
    assert triggered is True
    assert summary["data_drift"]["drifted_features_share"] >= 0.35
    assert summary["evidently"]["engine"] == "Evidently DataDriftPreset"
    assert summary["evidently"]["version"] == "0.7.23"
    assert summary["evidently"]["feature_count"] == 20
    assert summary["evidently"]["dataset_drift_detected"] is True
    assert summary["evidently"]["drifted_features_share"] >= 0.35
    assert summary["data_drift"]["engine"] == "Evidently DataDriftPreset"
    assert "scipy_cross_check" in summary["data_drift"]
    assert (tmp_path / "monitoring/reports/drift_report.html").is_file()
    assert (tmp_path / "monitoring/reports/evidently_drift_report.html").is_file()
    assert (tmp_path / "monitoring/reports/evidently_drift_report.json").is_file()
    evidently_json = json.loads(
        (tmp_path / "monitoring/reports/evidently_drift_report.json").read_text(encoding="utf-8")
    )
    assert evidently_json.get("metrics")


def test_airflow_requirements_match_airflow_3_4_and_kubernetes_1_35():
    project_root = Path(__file__).resolve().parents[1]
    requirements = (project_root / "requirements-airflow.txt").read_text(encoding="utf-8").lower()
    dockerfile = (project_root / "deployment/docker/Dockerfile.airflow").read_text(encoding="utf-8")
    dag_source = (project_root / "scripts/orchestration/retraining_dag.py").read_text(encoding="utf-8")
    assert "evidently==0.7.23" in requirements
    assert "apache/airflow:3.4.1-python3.11" in dockerfile
    assert '"apache-airflow-providers-cncf-kubernetes==${KUBERNETES_PROVIDER_VERSION}"' in dockerfile
    assert "KUBERNETES_PROVIDER_VERSION=12.0.0" in dockerfile
    assert "STANDARD_PROVIDER_VERSION=1.22.1" in dockerfile
    assert "kubernetes==37.0.3" in requirements
    assert "from airflow.sdk import DAG" in dag_source
    assert "from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator" in dag_source
    assert "from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator" in dag_source


def test_airflow_drift_module_is_packaged_under_monitoring():
    project_root = Path(__file__).resolve().parents[1]
    assert (project_root / "monitoring/airflow_drift.py").is_file()
    assert not (
        project_root / "scripts/orchestration/airflow_drift.py"
    ).exists()


def test_evidently_result_validation_fails_closed():
    from monitoring.airflow_drift import (
        _normalize_evidently_test_status,
        _validate_evidently_drift_aggregate,
    )

    assert _normalize_evidently_test_status("feature_0", "SUCCESS") == "SUCCESS"
    assert _normalize_evidently_test_status("feature_1", "FAIL") == "FAIL"
    for unusable_status in ("WARNING", "ERROR", "UNKNOWN", None):
        with pytest.raises(RuntimeError, match="unusable per-column test status"):
            _normalize_evidently_test_status("feature_0", unusable_status)

    feature_cols = ["feature_0", "feature_1", "feature_2", "feature_3"]
    feature_results = {
        "feature_0": {"drift_detected": True},
        "feature_1": {"drift_detected": False},
        "feature_2": {"drift_detected": True},
        "feature_3": {"drift_detected": False},
    }
    assert _validate_evidently_drift_aggregate(
        feature_cols, feature_results, {"count": 2.0, "share": 0.5}
    ) == (2, 0.5, ["feature_0", "feature_2"])

    with pytest.raises(RuntimeError, match="aggregate count disagrees"):
        _validate_evidently_drift_aggregate(
            feature_cols, feature_results, {"count": 3.0, "share": 0.75}
        )
    with pytest.raises(RuntimeError, match="aggregate share disagrees"):
        _validate_evidently_drift_aggregate(
            feature_cols, feature_results, {"count": 2.0, "share": 0.25}
        )
    with pytest.raises(RuntimeError, match="invalid drifted-column count"):
        _validate_evidently_drift_aggregate(
            feature_cols, feature_results, {"count": 2.5, "share": 0.5}
        )


def test_airflow_integration_dvc_remote_is_restricted_to_namespace_local_storage(monkeypatch):
    calls = []
    monkeypatch.setenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "true")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
    monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "mlops-airflow-test")
    monkeypatch.setenv("S3_BUCKET", "credit-scoring-airflow-integration-unit-test")
    monkeypatch.setenv(
        "S3_ENDPOINT_URL", "http://seaweedfs.mlops-airflow-test.svc.cluster.local:8333"
    )
    monkeypatch.setenv("S3_ACCESS_KEY", "integration-access-key")
    monkeypatch.setenv("S3_SECRET_KEY", "integration-secret-key")
    monkeypatch.setattr(
        dag_tasks.subprocess,
        "run",
        lambda command, **kwargs: calls.append((command, kwargs)) or None,
    )

    dag_tasks._configure_integration_test_dvc_remote("dvc")

    assert [item[0] for item in calls] == [
        [
            "dvc", "remote", "modify", "yandex-s3", "url",
            "s3://credit-scoring-airflow-integration-unit-test/dvc-store",
        ],
        [
            "dvc", "remote", "modify", "yandex-s3", "endpointurl",
            "http://seaweedfs.mlops-airflow-test.svc.cluster.local:8333",
        ],
        ["dvc", "remote", "modify", "yandex-s3", "use_ssl", "false"],
    ]
    assert all(call[1]["check"] is True for call in calls)
    assert all(call[1]["capture_output"] is True for call in calls)


def test_airflow_integration_dvc_remote_fails_closed_for_production(monkeypatch):
    monkeypatch.setenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "true")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "production")
    monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "mlops-airflow-test")
    with pytest.raises(RuntimeError, match="requires MLOPS_ENVIRONMENT=local"):
        dag_tasks._configure_integration_test_dvc_remote("dvc")


def test_airflow_integration_dvc_remote_rejects_production_namespace(monkeypatch):
    monkeypatch.setenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "true")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
    monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "production")
    with pytest.raises(RuntimeError, match="pinned to mlops-airflow-test"):
        dag_tasks._configure_integration_test_dvc_remote("dvc")


def test_airflow_forced_drift_uses_separate_synthetic_file(tmp_path, monkeypatch):
    import hashlib
    import numpy as np
    import pandas as pd

    project_root = tmp_path / "project"
    processed = project_root / "data/processed"
    processed.mkdir(parents=True)
    rng = np.random.default_rng(42)
    frame = pd.DataFrame(
        rng.normal(0, 1, size=(160, 20)),
        columns=[f"feature_{index}" for index in range(20)],
    )
    frame["target"] = rng.integers(0, 2, size=len(frame))
    reference_path = processed / "reference.csv"
    current_path = processed / "current.csv"
    frame.to_csv(reference_path, index=False)
    frame.to_csv(current_path, index=False)
    original_current_sha = hashlib.sha256(current_path.read_bytes()).hexdigest()
    run_args = {}

    monkeypatch.setattr(dag_tasks, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(dag_tasks, "_ensure_dvc_assets", lambda: None)
    monkeypatch.setattr(dag_tasks, "_restore_champion_for_drift", lambda: None)
    monkeypatch.setattr(
        dag_tasks,
        "run_drift_check",
        lambda **kwargs: run_args.update(kwargs) or True,
    )
    monkeypatch.setenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "true")
    monkeypatch.setenv("MLOPS_INTEGRATION_TEST_FORCE_DRIFT", "true")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")

    assert dag_tasks.check_drift_callable() is True
    generated_path = Path(run_args["current_path"])
    assert generated_path == project_root / "data/simulation/airflow_integration_covariate_drift.csv"
    assert generated_path.is_file()
    assert run_args["cooldown_hours"] == 0
    assert run_args["inject_drift"] is False
    assert hashlib.sha256(current_path.read_bytes()).hexdigest() == original_current_sha


def test_airflow_integration_profile_manifests_are_namespace_scoped():
    import yaml

    integration_root = Path(__file__).resolve().parents[1] / "deployment/airflow/integration"
    for filename in ("namespace-rbac.yaml", "seaweedfs.yaml", "airflow.yaml", "api.yaml", "seed-baseline-job.yaml"):
        documents = [item for item in yaml.safe_load_all((integration_root / filename).read_text(encoding="utf-8")) if item]
        for document in documents:
            metadata = document.get("metadata", {})
            if document.get("kind") != "Namespace":
                assert metadata.get("namespace") == "mlops-airflow-test", (filename, document.get("kind"))
            assert metadata.get("namespace") != "production"

    rbac = yaml.safe_load_all((integration_root / "namespace-rbac.yaml").read_text(encoding="utf-8"))
    role_docs = [item for item in rbac if item and item.get("kind") == "Role"]
    assert {item["metadata"]["name"] for item in role_docs} == {"airflow-kpo", "airflow-api-deployer"}
    deploy_role = next(item for item in role_docs if item["metadata"]["name"] == "airflow-api-deployer")
    deploy_permissions = deploy_role["rules"]
    assert all("secrets" not in rule.get("resources", []) for rule in deploy_permissions)

    seaweed_docs = [
        item for item in yaml.safe_load_all((integration_root / "seaweedfs.yaml").read_text(encoding="utf-8"))
        if item
    ]
    service = next(item for item in seaweed_docs if item.get("kind") == "Service")
    assert [port["port"] for port in service["spec"]["ports"]] == [8333]
    api_docs = [
        item for item in yaml.safe_load_all((integration_root / "api.yaml").read_text(encoding="utf-8"))
        if item
    ]
    api_deployment = next(item for item in api_docs if item.get("kind") == "Deployment")
    api_pod_spec = api_deployment["spec"]["template"]["spec"]
    for container in [*api_pod_spec.get("initContainers", []), *api_pod_spec["containers"]]:
        assert {"cpu", "memory"}.issubset(container["resources"]["requests"])
        assert {"cpu", "memory"}.issubset(container["resources"]["limits"])

    seed_docs = [
        item
        for item in yaml.safe_load_all(
            (integration_root / "seed-baseline-job.yaml").read_text(encoding="utf-8")
        )
        if item
    ]
    seed_job = next(item for item in seed_docs if item.get("kind") == "Job")
    seed_pod_spec = seed_job["spec"]["template"]["spec"]
    for container in [*seed_pod_spec.get("initContainers", []), *seed_pod_spec["containers"]]:
        assert {"cpu", "memory"}.issubset(container["resources"]["requests"])
        assert {"cpu", "memory"}.issubset(container["resources"]["limits"])

    seaweed_deployment = next(item for item in seaweed_docs if item.get("kind") == "Deployment")
    seaweed_pod_spec = seaweed_deployment["spec"]["template"]["spec"]
    seaweed_container = seaweed_pod_spec["containers"][0]
    assert {"cpu", "memory"}.issubset(seaweed_container["resources"]["requests"])
    assert {"cpu", "memory"}.issubset(seaweed_container["resources"]["limits"])
    seaweed_args = seaweed_container["args"]
    assert "-admin.allowInsecureBind=false" in seaweed_args
    assert "-s3.config=/etc/seaweedfs/s3.json" in seaweed_args
    assert not seaweed_container.get("envFrom")
    assert {item["name"] for item in seaweed_container["env"]} == {"S3_BUCKET"}
    s3_config_volume = next(item for item in seaweed_pod_spec["volumes"] if item["name"] == "s3-config")
    assert s3_config_volume["secret"]["secretName"] == "seaweedfs-s3-config"
    s3_config_mount = next(item for item in seaweed_container["volumeMounts"] if item["name"] == "s3-config")
    assert s3_config_mount["readOnly"] is True
    airflow_docs = [
        item for item in yaml.safe_load_all((integration_root / "airflow.yaml").read_text(encoding="utf-8"))
        if item
    ]
    airflow_deployment = next(item for item in airflow_docs if item.get("kind") == "Deployment")
    airflow_pod_spec = airflow_deployment["spec"]["template"]["spec"]
    airflow_container = airflow_pod_spec["containers"][0]
    for container in [*airflow_pod_spec.get("initContainers", []), *airflow_pod_spec["containers"]]:
        assert {"cpu", "memory"}.issubset(container["resources"]["requests"])
        assert {"cpu", "memory"}.issubset(container["resources"]["limits"])
    assert airflow_container["command"] == ["sh", "-c"]
    airflow_startup = "\n".join(airflow_container["args"])
    assert "git config --global --add safe.directory /opt/airflow/workspace" in airflow_startup
    assert "exec airflow standalone" in airflow_startup
    airflow_env = {item["name"]: item.get("value") for item in airflow_container["env"]}
    assert airflow_env["AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION"] == "True"
    network_policy = next(item for item in seaweed_docs if item.get("kind") == "NetworkPolicy")
    assert network_policy["spec"]["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 8333}]

    runner = (Path(__file__).resolve().parents[1] / "scripts/validation/run-airflow-integration.ps1").read_text(
        encoding="utf-8"
    )
    assert "seaweedfs-s3-config" in runner
    assert '"Read:$bucket"' in runner
    assert '"Write:$bucket"' in runner
    assert '"List:$bucket"' in runner
    assert "Remove completed baseline seed Job" in runner
    assert "'airflow', 'dags', 'pause'" in runner
    assert "'airflow', 'dags', 'unpause'" in runner
    assert "'airflow', 'dags', 'trigger'" in runner
    assert "scripts/validation/validate_airflow_dag.py" in runner
    assert "'--overrides', $probeOverrides" in runner
    assert "$s3Probe -notmatch 'SEAWEEDFS_S3_TCP_READY'" in runner
    assert "'--overrides', $healthProbeOverrides" in runner
    assert runner.count("'--override-type=strategic'") == 2
    assert "cpu = '25m'; memory = '32Mi'" in runner
    assert "cpu = '100m'; memory = '128Mi'" in runner
    assert "dag_schedule = 'manual-only'" in runner


def test_airflow_dag_uses_production_defaults_and_supports_isolated_profile(monkeypatch):
    import importlib
    import importlib.util
    import sys

    if importlib.util.find_spec("airflow") is None:
        pytest.skip("Airflow runtime is validated in the dedicated Airflow image")

    module_name = "scripts.orchestration.retraining_dag"
    environment_keys = (
        "MLOPS_AIRFLOW_INTEGRATION_TEST_MODE",
        "MLOPS_ENVIRONMENT",
        "MLOPS_KUBERNETES_NAMESPACE",
        "MLOPS_INTEGRATION_TEST_FORCE_DRIFT",
        "S3_ENDPOINT_URL",
        "S3_BUCKET",
        "MLOPS_TRAINER_IMAGE",
        "MLOPS_DEPLOY_IMAGE",
        "MLOPS_SERVICE_HEALTH_URL",
    )

    try:
        for key in environment_keys:
            monkeypatch.delenv(key, raising=False)
        module = importlib.import_module(module_name)

        monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "mlops-airflow-test")
        with pytest.raises(RuntimeError, match="requires the explicit isolated integration profile"):
            importlib.reload(module)
        monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "production")
        monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
        with pytest.raises(RuntimeError, match="requires the explicit isolated integration profile"):
            importlib.reload(module)

        for key in environment_keys:
            monkeypatch.delenv(key, raising=False)
        module = importlib.reload(module)
        production_kpo = [task for task in module.dag.tasks if task.task_id in {
            "retrain_and_quantize_model", "deploy_updated_api", "verify_production_endpoint"
        }]
        assert all(task.namespace == "production" for task in production_kpo)
        assert all(task.in_cluster is True for task in production_kpo)
        assert module.dag.schedule == timedelta(weeks=1)

        monkeypatch.setenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "true")
        monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
        monkeypatch.setenv("MLOPS_KUBERNETES_NAMESPACE", "mlops-airflow-test")
        monkeypatch.setenv("MLOPS_INTEGRATION_TEST_FORCE_DRIFT", "true")
        monkeypatch.setenv(
            "S3_ENDPOINT_URL", "http://seaweedfs.mlops-airflow-test.svc.cluster.local:8333"
        )
        monkeypatch.setenv("S3_BUCKET", "credit-scoring-airflow-integration-unit-test")
        monkeypatch.setenv("MLOPS_TRAINER_IMAGE", "credit-scoring-trainer:airflow-integration")
        monkeypatch.setenv("MLOPS_DEPLOY_IMAGE", "credit-scoring-airflow:integration")
        monkeypatch.setenv(
            "MLOPS_SERVICE_HEALTH_URL",
            "http://credit-scoring-service.mlops-airflow-test.svc.cluster.local/health",
        )
        module = importlib.reload(module)
        test_kpo = [task for task in module.dag.tasks if task.task_id in {
            "retrain_and_quantize_model", "deploy_updated_api", "verify_production_endpoint"
        }]
        assert len(test_kpo) == 3
        assert all(task.namespace == "mlops-airflow-test" for task in test_kpo)
        assert all(task.in_cluster is True for task in test_kpo)
        assert module.dag.schedule is None
        trainer = module.dag.get_task("retrain_and_quantize_model")
        assert trainer.container_security_context.read_only_root_filesystem is True
        assert not trainer.init_containers
        assert "cp -Rf /app/. /workspace/" in trainer.arguments[0]
        assert "git config --global --add safe.directory /workspace" in trainer.arguments[0]
        assert {mount.mount_path for mount in trainer.volume_mounts} >= {"/workspace", "/tmp", "/var/tmp", "/home/app"}
        assert trainer.image == "credit-scoring-trainer:airflow-integration"
        raw_trainer_env = trainer.env_vars or {}
        trainer_env = (
            raw_trainer_env
            if isinstance(raw_trainer_env, dict)
            else {item.name: item.value for item in raw_trainer_env}
        )
        assert trainer_env["PYTHONPATH"] == "/opt/python:/workspace"
        assert module.dag.get_task("deploy_updated_api").image == "credit-scoring-airflow:integration"
        assert module.dag.get_task("deploy_updated_api").env_vars[0].name == "HOME"
        for task_id in ("retrain_and_quantize_model", "deploy_updated_api", "verify_production_endpoint"):
            task_resources = module.dag.get_task(task_id).container_resources
            assert task_resources is not None
            assert task_resources.requests.get("cpu") and task_resources.requests.get("memory")
            assert task_resources.limits.get("cpu") and task_resources.limits.get("memory")
        assert "s3://${S3_BUCKET}/dvc-store" in trainer.arguments[0]
        assert "seaweedfs" not in trainer.arguments[0]
        assert "production" not in module.dag.get_task("deploy_updated_api").arguments[0]
        verifier = module.dag.get_task("verify_production_endpoint")
        assert "mlops-airflow-test.svc.cluster.local" in verifier.arguments[0]
    finally:
        for key in environment_keys:
            monkeypatch.delenv(key, raising=False)
        if module_name in sys.modules:
            importlib.reload(sys.modules[module_name])


def test_training_seed_is_a_tracked_dvc_parameter_and_baseline_override_is_explicit():
    import yaml

    project_root = Path(__file__).resolve().parents[1]
    pipeline = yaml.safe_load((project_root / "dvc.yaml").read_text(encoding="utf-8"))
    params = yaml.safe_load((project_root / "params.yaml").read_text(encoding="utf-8"))
    train_stage = pipeline["stages"]["train"]
    assert train_stage["cmd"] == "python scripts/model_training/train_dvc_stage.py --seed ${training.seed}"
    assert "scripts/model_training/train_dvc_stage.py" in train_stage["deps"]
    assert "scripts/model_training/train_nn.py" in train_stage["deps"]
    assert "training.seed" in train_stage["params"]
    assert params["training"]["seed"] == 42

    seed_job = (project_root / "deployment/airflow/integration/seed-baseline-job.yaml").read_text(
        encoding="utf-8"
    )
    assert "sed -i 's/^  seed: 42$/  seed: 10/' params.yaml" in seed_job
    assert "cp -Rf /app/. /workspace/" in seed_job
    assert "mountPath: /var/tmp" in seed_job
    assert "git config --global --add safe.directory /workspace" in seed_job


def test_airflow_integration_runtime_registers_workspace_as_git_safe_directory():
    import yaml

    project_root = Path(__file__).resolve().parents[1]
    documents = list(
        yaml.safe_load_all(
            (project_root / "deployment/airflow/integration/airflow.yaml").read_text(encoding="utf-8")
        )
    )
    deployment = next(doc for doc in documents if doc and doc.get("kind") == "Deployment")
    container = next(item for item in deployment["spec"]["template"]["spec"]["containers"] if item["name"] == "airflow")
    startup = " ".join(container.get("args", []))
    assert "git config --global --add safe.directory /opt/airflow/workspace" in startup
    assert any(
        mount["mountPath"] == "/home/airflow" and mount["name"] == "airflow-home"
        for mount in container.get("volumeMounts", [])
    )


def test_airflow_project_root_can_be_overridden_for_an_ephemeral_workspace(tmp_path, monkeypatch):
    import importlib

    monkeypatch.setenv("MLOPS_PROJECT_ROOT", str(tmp_path))
    try:
        importlib.reload(dag_tasks)
        assert dag_tasks.PROJECT_ROOT == tmp_path.resolve()
    finally:
        monkeypatch.delenv("MLOPS_PROJECT_ROOT", raising=False)
        importlib.reload(dag_tasks)
