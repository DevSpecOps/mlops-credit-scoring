"""Regression tests for the Airflow/DVC runtime integration."""

import json
from pathlib import Path

import pytest

from scripts.model_training import package_release
from scripts.orchestration import dag_tasks, publish_dvc_state


def _write_release(directory: Path, source: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for filename in ("manifest.json", "model_quantized.onnx", "model.onnx", "scaler.pkl", "metrics.json"):
        (directory / filename).write_text(f"{source}:{filename}", encoding="utf-8")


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
    assert "kubectl patch configmap scoring-api-config" in dag_source
    assert 'image="alpine/kubectl:1.35.3"' in dag_source
    assert 'cmds=["sh", "-c"]' in dag_source
    assert "kubectl rollout restart deployment/credit-scoring-api" in dag_source
    assert "kubectl set env deployment/credit-scoring-api" not in dag_source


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
