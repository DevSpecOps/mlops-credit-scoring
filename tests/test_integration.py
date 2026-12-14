import os
from fastapi.testclient import TestClient
import api.app as api_module


def test_api_loads_specific_model_version_and_reports_in_health_and_predict(monkeypatch):
    monkeypatch.setenv("MODEL_VERSION", "v20261214-test-release")
    monkeypatch.setenv("MODEL_PATH", "models/model_quantized.onnx")
    monkeypatch.setenv("SCALER_PATH", "models/scaler.pkl")

    api_module.load_artifacts()
    client = TestClient(api_module.app)

    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert health["model_version"] == "v20261214-test-release"
    assert len(health["model_sha256"]) == 64

    pred = client.post("/predict", json={"features": [0.2] * 20}, headers={"X-Force-Variant": "champion"})
    assert pred.status_code == 200
    assert pred.json()["model_version"] == "v20261214-test-release"
    assert pred.headers["X-Model-Version"] == "v20261214-test-release"


def test_airflow_dag_definition_integrity():
    dag_file = "scripts/orchestration/retraining_dag.py"
    assert os.path.exists(dag_file)
    with open(dag_file, encoding="utf-8") as f:
        code = f.read()

    for task_id in (
        "detect_data_drift",
        "retrain_and_quantize_model",
        "validate_candidate_model",
        "promote_and_register_model",
        "deploy_updated_api",
        "verify_production_endpoint"
    ):
        assert task_id in code
    assert "detect_drift >> retrain_model >> validate_model >> promote_model >> deploy_api >> verify_endpoint" in code
