import os
import hashlib
import shutil
from pathlib import Path
from fastapi.testclient import TestClient
import api.app as api_module
import scripts.orchestration.dag_tasks as dag_tasks
from scripts.data.generate_drift_scenario import generate_scenario
from monitoring.evidently.drift_detection import run_drift_check
from scripts.model_training.train_nn import train
from scripts.model_training.onnx_conversion import export_and_validate
from scripts.model_training.benchmark import run_benchmarks
from scripts.model_training.package_release import build_release_manifest
from scripts.model_training.registry_manager import promote_candidate, rollback_champion
from scripts.orchestration.dag_tasks import (
    fetch_release_from_storage,
    validate_and_compare_callable
)


class MockTI:
    def __init__(self, data: dict):
        self.data = data

    def xcom_pull(self, task_ids: str):
        return self.data.get(task_ids)


def simulate_k8s_init_container(artifact_uri: str, expected_sha256: str, shared_dir: str):
    """Exact replica of K8s InitContainer logic: fetches from S3 URI and verifies SHA256."""
    fetch_release_from_storage(artifact_uri, shared_dir)
    model_file = os.path.join(shared_dir, "model_quantized.onnx")
    with open(model_file, "rb") as f:
        actual_sha = hashlib.sha256(f.read()).hexdigest()
    if expected_sha256 and actual_sha != expected_sha256:
        raise RuntimeError(f"InitContainer SHA256 mismatch: {actual_sha} != {expected_sha256}")
    return model_file, os.path.join(shared_dir, "scaler.pkl"), actual_sha


def test_end_to_end_closed_loop_v1_to_v2_and_rollback(tmp_path, monkeypatch):
    # Run the complete model lifecycle in a disposable workspace. Training,
    # ONNX export and quantization write into ./models; keeping those outputs
    # out of the checkout protects the committed benchmark provenance files
    # and makes this test independent of collection order.
    # DVC synchronization is tested separately as an Airflow runtime concern.
    repository_root = Path(__file__).resolve().parents[1]
    workspace = tmp_path / "workspace"
    shutil.copytree(repository_root / "data" / "processed", workspace / "data" / "processed")
    (workspace / "models").mkdir(parents=True)
    (workspace / "scripts" / "model_training").mkdir(parents=True)
    for source_name in ("benchmark.py", "train_nn.py", "generate_dataset.py"):
        source_directory = "data" if source_name == "generate_dataset.py" else "model_training"
        source_root = repository_root / "scripts" / source_directory
        target_root = workspace / "scripts" / source_directory
        target_root.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_root / source_name, target_root / source_name)
    # The benchmark hashes its data generator as part of the reproducibility contract.
    monkeypatch.chdir(workspace)
    monkeypatch.setattr(dag_tasks, "PROJECT_ROOT", workspace)
    monkeypatch.setattr(dag_tasks, "_ensure_dvc_assets", lambda: None)
    monkeypatch.setenv("S3_STORAGE_MODE", "local")
    monkeypatch.setenv("MLOPS_ENVIRONMENT", "local")
    for credential_name in (
        "S3_ACCESS_KEY", "S3_SECRET_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"
    ):
        monkeypatch.delenv(credential_name, raising=False)

    reg_path = str(tmp_path / "registry.json")
    shared_models_dir = str(tmp_path / "shared_models")

    # 1. Baseline v1 release published to S3 and promoted as initial Champion
    v1_id = train(run_id="v1.0.0-baseline", seed=10)
    export_and_validate()
    assert Path("models/model.onnx").is_file()
    assert not Path("models/model.onnx.data").exists()
    run_benchmarks(regenerate_quantized=True)
    m1 = build_release_manifest()
    promote_candidate(
        {
            "version": v1_id,
            "artifact_uri": m1["artifact_uri"],
            "roc_auc": m1["roc_auc"],
            "f1_score": m1["f1_score"],
            "recall": m1["recall"],
            "sha256": m1["model_sha256"]
        },
        reason="Initial v1 baseline",
        registry_path=reg_path
    )

    # InitContainer fetches v1 & FastAPI serves v1
    m1_path, s1_path, sha1 = simulate_k8s_init_container(m1["artifact_uri"], m1["model_sha256"], shared_models_dir)
    monkeypatch.setenv("MODEL_VERSION", v1_id)
    monkeypatch.setenv("MODEL_URI", m1["artifact_uri"])
    monkeypatch.setenv("MODEL_SHA256", sha1)
    monkeypatch.setenv("MODEL_PATH", m1_path)
    monkeypatch.setenv("SCALER_PATH", s1_path)
    api_module.load_artifacts()
    client = TestClient(api_module.app)

    h1 = client.get("/health").json()
    assert h1["model_version"] == "v1.0.0-baseline"
    assert h1["model_sha256"] == sha1

    # 2. Covariate drift detected on production window
    drift_file = generate_scenario("covariate_drift", output_path=str(tmp_path / "drift.csv"))
    assert run_drift_check(current_path=drift_file, cooldown_hours=0, inject_drift=False) is True

    # 3. Retrain v2 candidate, package & publish to S3
    v2_id = train(run_id="v2.0.0-retrained", seed=42)
    export_and_validate()
    assert Path("models/model.onnx").is_file()
    assert not Path("models/model.onnx.data").exists()
    run_benchmarks(regenerate_quantized=True)
    m2 = build_release_manifest()
    assert m2["model_sha256"] != sha1

    # 4. Airflow Validator fetches v2 from S3 URI, checks SHA256 & promotes v2
    xcom = {"retrain_and_quantize_model": m2}
    val_payload = validate_and_compare_callable(ti=MockTI(xcom))
    xcom["validate_candidate_model"] = val_payload

    # Use temporary registry for isolated promotion test
    res = promote_candidate(val_payload, reason="Automated drift retraining", registry_path=reg_path)
    assert res["promoted"] is True
    assert res["active_champion"]["version"] == "v2.0.0-retrained"

    # 5. K8s Rollout: InitContainer fetches v2 from S3, verifies SHA256, FastAPI serves v2
    m2_path, s2_path, sha2 = simulate_k8s_init_container(m2["artifact_uri"], m2["model_sha256"], shared_models_dir)
    monkeypatch.setenv("MODEL_VERSION", v2_id)
    monkeypatch.setenv("MODEL_URI", m2["artifact_uri"])
    monkeypatch.setenv("MODEL_SHA256", sha2)
    monkeypatch.setenv("MODEL_PATH", m2_path)
    monkeypatch.setenv("SCALER_PATH", s2_path)
    api_module.load_artifacts()

    h2 = client.get("/health").json()
    assert h2["model_version"] == "v2.0.0-retrained"
    assert h2["model_sha256"] == sha2

    # 6. Rollback v2 -> v1 and verify API restores exact v1 version & SHA256
    restored_champ = rollback_champion(registry_path=reg_path)
    assert restored_champ["version"] == "v1.0.0-baseline"

    m_rb, s_rb, sha_rb = simulate_k8s_init_container(
        restored_champ["artifact_uri"], restored_champ["sha256"], shared_models_dir
    )
    monkeypatch.setenv("MODEL_VERSION", restored_champ["version"])
    monkeypatch.setenv("MODEL_URI", restored_champ["artifact_uri"])
    monkeypatch.setenv("MODEL_SHA256", sha_rb)
    monkeypatch.setenv("MODEL_PATH", m_rb)
    monkeypatch.setenv("SCALER_PATH", s_rb)
    api_module.load_artifacts()

    h_rb = client.get("/health").json()
    assert h_rb["model_version"] == "v1.0.0-baseline"
    assert h_rb["model_sha256"] == sha1
