import os
import json
import joblib
import numpy as np
import pandas as pd
import onnxruntime as ort
from sklearn.metrics import roc_auc_score, f1_score
from evidently.report import Report
from evidently.metric_preset import DataDriftPreset, TargetDriftPreset


def simulate_production_drift(current_df: pd.DataFrame) -> pd.DataFrame:
    """Applies controlled covariate and concept shift to current production window for reproducible testing."""
    drifted = current_df.copy()
    drifted["feature_0"] = drifted["feature_0"] + 1.5
    drifted["feature_1"] = drifted["feature_1"] * 1.4
    flip_mask = (drifted["feature_0"] > 1.2) & (drifted["target"] == 0)
    drifted.loc[flip_mask, "target"] = 1
    return drifted


def run_drift_check(threshold: float = 0.2, inject_drift: bool = True) -> bool:
    os.makedirs("monitoring/reports", exist_ok=True)

    ref_path = "data/processed/reference.csv"
    curr_path = "data/processed/current.csv"
    if not os.path.exists(ref_path) or not os.path.exists(curr_path):
        raise FileNotFoundError("Reference or current dataset missing. Run train_nn.py or 'dvc pull' first.")

    reference_data = pd.read_csv(ref_path)
    current_data = pd.read_csv(curr_path)
    if inject_drift:
        current_data = simulate_production_drift(current_data)

    report = Report(metrics=[DataDriftPreset(), TargetDriftPreset()])
    report.run(reference_data=reference_data, current_data=current_data)

    html_path = "monitoring/reports/drift_report.html"
    json_path = "monitoring/reports/drift_metrics.json"
    report.save_html(html_path)

    result_dict = report.as_dict()
    drift_share = result_dict["metrics"][0]["result"]["drift_share"]
    dataset_drift = result_dict["metrics"][0]["result"]["dataset_drift"]
    target_drift_detected = result_dict["metrics"][1]["result"].get("drift_detected", False)

    feature_cols = [f"feature_{i}" for i in range(20)]
    scaler = joblib.load("models/scaler.pkl")
    sess = ort.InferenceSession("models/model_quantized.onnx", providers=["CPUExecutionProvider"])

    X_curr_scaled = scaler.transform(current_data[feature_cols].values).astype(np.float32)
    probs = sess.run(None, {sess.get_inputs()[0].name: X_curr_scaled})[0].flatten()
    preds = (probs >= 0.5).astype(int)

    current_auc = round(float(roc_auc_score(current_data["target"].values, probs)), 4)
    current_f1 = round(float(f1_score(current_data["target"].values, preds)), 4)

    with open("models/metrics.json") as f:
        baseline_metrics = json.load(f)
    auc_drop = round(baseline_metrics["roc_auc"] - current_auc, 4)

    retraining_required = bool(drift_share >= threshold or target_drift_detected or auc_drop > 0.05)

    summary = {
        "data_drift": {
            "dataset_drift_detected": dataset_drift,
            "drifted_features_share": round(drift_share, 4),
            "threshold": threshold
        },
        "concept_drift": {
            "target_drift_detected": target_drift_detected
        },
        "model_performance_decay": {
            "baseline_roc_auc": baseline_metrics["roc_auc"],
            "current_roc_auc": current_auc,
            "current_f1": current_f1,
            "roc_auc_drop": auc_drop
        },
        "retraining_required": retraining_required
    }

    with open(json_path, "w") as f:
        json.dump(summary, f, indent=2)

    print(f"Drift report saved to {html_path}")
    print(f"Summary: {json.dumps(summary)}")
    return retraining_required


if __name__ == "__main__":
    run_drift_check()
