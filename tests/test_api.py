import pytest
from fastapi.testclient import TestClient
from api.app import app, load_artifacts


@pytest.fixture(scope="module", autouse=True)
def setup_model():
    load_artifacts()


client = TestClient(app)


def test_health_endpoint():
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["champion_loaded"] is True


def test_predict_champion_and_candidate():
    payload = {"features": [0.1] * 20}
    res_champ = client.post("/predict", json=payload, headers={"X-Force-Variant": "champion"})
    assert res_champ.status_code == 200
    assert res_champ.json()["model_variant"] == "champion"
    assert res_champ.json()["decision"] in ["APPROVE", "REJECT"]

    res_cand = client.post("/predict", json=payload, headers={"X-Force-Variant": "candidate"})
    assert res_cand.status_code == 200
    assert res_cand.json()["model_variant"] == "candidate"


def test_predict_invalid_feature_length():
    res = client.post("/predict", json={"features": [0.1] * 5})
    assert res.status_code == 422


def test_prometheus_metrics_exposed():
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "credit_scoring_predictions_total" in res.text
