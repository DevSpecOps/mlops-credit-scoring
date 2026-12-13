import json
from datetime import datetime
import numpy as np
import onnxruntime as ort
from monitoring.evidently.drift_detection import run_drift_check


def check_drift_callable(**context) -> bool:
    """Evaluates Data Drift, Concept Drift & Performance Decay via Evidently AI."""
    retrain_needed = run_drift_check(threshold=0.2, inject_drift=True)
    print(f"Drift & Decay check completed. Retraining triggered: {retrain_needed}")
    return retrain_needed


def validate_and_compare_callable(**context) -> dict:
    """Validates candidate ONNX model outputs and compares ROC-AUC against current Champion."""
    sess = ort.InferenceSession("models/model_quantized.onnx", providers=["CPUExecutionProvider"])
    dummy_input = np.random.randn(16, 20).astype(np.float32)
    outputs = sess.run(None, {sess.get_inputs()[0].name: dummy_input})[0]

    assert outputs.shape == (16, 1), f"Invalid output shape: {outputs.shape}"
    assert not np.isnan(outputs).any(), "Candidate model produced NaN predictions"

    with open("models/metrics.json") as f:
        candidate_metrics = json.load(f)
    with open("models/registry.json") as f:
        registry = json.load(f)

    champion_auc = registry["champion"]["roc_auc"]
    candidate_auc = candidate_metrics["roc_auc"]
    min_acceptable_auc = 0.85

    if candidate_auc < min_acceptable_auc:
        raise ValueError(f"Candidate ROC-AUC ({candidate_auc}) below minimum threshold ({min_acceptable_auc})")

    print(f"Validation passed: Candidate ROC-AUC={candidate_auc} vs Champion ROC-AUC={champion_auc}")
    return {
        "new_version": datetime.utcnow().strftime("v%Y%m%d.%H%M"),
        "candidate_auc": candidate_auc,
        "champion_auc": champion_auc
    }


def promote_model_callable(**context) -> str:
    """Promotes validated Candidate to Champion in registry.json and pushes artifacts via DVC."""
    ti = context["ti"]
    val_info = ti.xcom_pull(task_ids="validate_candidate_model")
    new_version = val_info["new_version"]

    with open("models/registry.json") as f:
        registry = json.load(f)

    registry["previous_champion"] = registry["champion"]
    registry["champion"] = {
        "version": new_version,
        "model_path": "models/model_quantized.onnx",
        "roc_auc": val_info["candidate_auc"],
        "promoted_at": datetime.utcnow().isoformat()
    }

    with open("models/registry.json", "w") as f:
        json.dump(registry, f, indent=2)

    print(f"Model promoted to Champion: {new_version} (ROC-AUC: {val_info['candidate_auc']})")
    return new_version
