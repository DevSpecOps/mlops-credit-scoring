import os
import json
import shutil
from datetime import datetime, timezone
from scripts.data.generate_drift_scenario import generate_scenario
from monitoring.evidently.drift_detection import run_drift_check


def test_no_drift_scenario(tmp_path):
    csv_path = generate_scenario("no_drift", output_path=str(tmp_path / "no_drift.csv"))
    triggered = run_drift_check(current_path=csv_path, inject_drift=False)
    assert triggered is False


def test_covariate_data_drift_scenario(tmp_path):
    csv_path = generate_scenario("covariate_drift", output_path=str(tmp_path / "cov_drift.csv"))
    triggered = run_drift_check(current_path=csv_path, inject_drift=False)
    assert triggered is True
    with open("monitoring/reports/drift_metrics.json") as f:
        summary = json.load(f)
    assert summary["data_drift"]["drifted_features_share"] >= 0.2


def test_concept_drift_and_performance_decay_scenario(tmp_path):
    csv_path = generate_scenario("concept_drift", output_path=str(tmp_path / "concept_drift.csv"))
    triggered = run_drift_check(current_path=csv_path, inject_drift=False)
    assert triggered is True
    with open("monitoring/reports/drift_metrics.json") as f:
        summary = json.load(f)
    assert summary["concept_drift"]["concept_drift_detected"] is True
    assert summary["model_performance_decay"]["roc_auc_drop"] > 0.05


def test_unlabeled_window_skips_performance_metrics(tmp_path):
    csv_path = generate_scenario("unlabeled_window", output_path=str(tmp_path / "unlabeled.csv"))
    triggered = run_drift_check(current_path=csv_path, inject_drift=False)
    assert triggered is False
    with open("monitoring/reports/drift_metrics.json") as f:
        summary = json.load(f)
    assert summary["model_performance_decay"]["status"] == "skipped_insufficient_labels"


def test_small_sample_window_skips_retraining(tmp_path):
    csv_path = generate_scenario("small_sample", output_path=str(tmp_path / "small.csv"))
    triggered = run_drift_check(current_path=csv_path, min_window_size=100, inject_drift=False)
    assert triggered is False
    with open("monitoring/reports/drift_metrics.json") as f:
        summary = json.load(f)
    assert summary["status"] == "skipped_insufficient_samples"


def test_cooldown_prevents_retraining_storm(tmp_path, monkeypatch):
    repo_root = os.getcwd()
    reg_file = tmp_path / "registry.json"
    reg_file.write_text(json.dumps({"champion": {"version": "v1", "promoted_at": datetime.now(timezone.utc).isoformat()}}))
    monkeypatch.chdir(tmp_path)

    os.makedirs("data/processed", exist_ok=True)
    os.makedirs("models", exist_ok=True)
    shutil.copy2(f"{repo_root}/data/processed/reference.csv", "data/processed/reference.csv")
    shutil.copy2(f"{repo_root}/data/processed/current.csv", "data/processed/current.csv")
    shutil.copy2(f"{repo_root}/models/scaler.pkl", "models/scaler.pkl")
    shutil.copy2(f"{repo_root}/models/model_quantized.onnx", "models/model_quantized.onnx")
    shutil.copy2(f"{repo_root}/models/metrics.json", "models/metrics.json")
    shutil.copy2(reg_file, "models/registry.json")

    csv_path = generate_scenario("covariate_drift", output_path=str(tmp_path / "cov_cooldown.csv"))
    triggered = run_drift_check(current_path=csv_path, cooldown_hours=24, inject_drift=False)
    assert triggered is False
    with open("monitoring/reports/drift_metrics.json") as f:
        summary = json.load(f)
    assert summary["cooldown_active"] is True
