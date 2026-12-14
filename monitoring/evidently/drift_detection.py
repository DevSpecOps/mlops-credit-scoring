import os
import json
from datetime import datetime, timezone
import joblib
import numpy as np
import pandas as pd
import onnxruntime as ort
from sklearn.metrics import roc_auc_score, f1_score, precision_score, recall_score, brier_score_loss
from evidently.report import Report
from evidently.metric_preset import DataDriftPreset, TargetDriftPreset


def is_in_cooldown(registry_path: str = "models/registry.json", cooldown_hours: int = 24) -> bool:
    """Checks whether a model was promoted within the cooldown window to prevent retraining loops."""
    if cooldown_hours <= 0 or not os.path.exists(registry_path):
        return False
    with open(registry_path, encoding="utf-8") as f:
        reg = json.load(f)
    champ = reg.get("champion") or {}
    promoted_at = champ.get("promoted_at")
    if not promoted_at:
        return False
    promoted_dt = datetime.fromisoformat(promoted_at.replace("Z", "+00:00"))
    elapsed_hours = (datetime.now(timezone.utc) - promoted_dt).total_seconds() / 3600.0
    return elapsed_hours < cooldown_hours


def run_drift_check(
    current_path: str = "data/processed/current.csv",
    reference_path: str = "data/processed/reference.csv",
    threshold: float = 0.35,
    min_window_size: int = 100,
    min_labeled_samples: int = 50,
    cooldown_hours: int = 0,
    inject_drift: bool = False
) -> bool:
    """Evaluates Data Drift, Concept Drift, and Model Performance Decay without synthetic injection by default."""
    os.makedirs("monitoring/reports", exist_ok=True)

    if not os.path.exists(reference_path) or not os.path.exists(current_path):
        raise FileNotFoundError(f"Dataset missing: {reference_path} or {current_path}")

    reference_data = pd.read_csv(reference_path)
    current_data = pd.read_csv(current_path)

    if inject_drift:
        current_data["feature_0"] = current_data["feature_0"] + 1.8
        current_data["feature_1"] = current_data["feature_1"] + 1.8

    feature_cols = [f"feature_{i}" for i in range(20)]

    # Guardrail 1: Minimum sample size check
    if len(current_data) < min_window_size:
        summary = {
            "status": "skipped_insufficient_samples",
            "window_size": len(current_data),
            "min_window_size": min_window_size,
            "retraining_required": False
        }
        with open("monitoring/reports/drift_metrics.json", "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        print(f"Summary: {json.dumps(summary)}")
        return False

    # Contour 1: Data Drift (feature distributions only, independent of target)
    data_report = Report(metrics=[DataDriftPreset()])
    data_report.run(reference_data=reference_data[feature_cols], current_data=current_data[feature_cols])
    data_dict = data_report.as_dict()
    drift_share = float(data_dict["metrics"][0]["result"]["share_of_drifted_columns"])
    dataset_drift = bool(data_dict["metrics"][0]["result"]["dataset_drift"])

    # Contour 2 & 3: Concept Drift & Model Performance Decay (only when ground-truth labels exist)
    labeled_df = current_data.dropna(subset=["target"]) if "target" in current_data.columns else pd.DataFrame()
    has_enough_labels = len(labeled_df) >= min_labeled_samples

    concept_drift_detected = False
    perf_summary = {"status": "skipped_insufficient_labels", "labeled_samples": len(labeled_df)}
    auc_drop = 0.0

    if has_enough_labels:
        full_report = Report(metrics=[DataDriftPreset(), TargetDriftPreset()])
        full_report.run(reference_data=reference_data, current_data=labeled_df)
        full_report.save_html("monitoring/reports/drift_report.html")
        full_dict = full_report.as_dict()
        target_shift = bool(full_dict["metrics"][1]["result"].get("drift_detected", False))

        # Evaluate current Champion model on labeled production window
        scaler = joblib.load("models/scaler.pkl")
        sess = ort.InferenceSession("models/model_quantized.onnx", providers=["CPUExecutionProvider"])
        X_scaled = scaler.transform(labeled_df[feature_cols].values).astype(np.float32)
        probs = sess.run(None, {sess.get_inputs()[0].name: X_scaled})[0].flatten()
        preds = (probs >= 0.5).astype(int)
        y_true = labeled_df["target"].astype(int).values

        curr_auc = round(float(roc_auc_score(y_true, probs)), 4)
        curr_f1 = round(float(f1_score(y_true, preds)), 4)
        curr_prec = round(float(precision_score(y_true, preds, zero_division=0)), 4)
        curr_rec = round(float(recall_score(y_true, preds, zero_division=0)), 4)
        curr_brier = round(float(brier_score_loss(y_true, probs)), 4)

        with open("models/metrics.json", encoding="utf-8") as f:
            baseline = json.load(f)
        auc_drop = round(baseline["roc_auc"] - curr_auc, 4)

        # Concept drift: P(Y|X) changed (either target distribution shifted or
        # quality collapsed without covariate shift)
        concept_drift_detected = bool(target_shift or (auc_drop > 0.05))
        perf_summary = {
            "status": "evaluated",
            "labeled_samples": len(labeled_df),
            "baseline_roc_auc": baseline["roc_auc"],
            "current_roc_auc": curr_auc,
            "current_f1": curr_f1,
            "current_precision": curr_prec,
            "current_recall": curr_rec,
            "current_brier_score": curr_brier,
            "roc_auc_drop": auc_drop
        }
    else:
        data_report.save_html("monitoring/reports/drift_report.html")

    # Guardrail 2: Cooldown check
    in_cooldown = is_in_cooldown(cooldown_hours=cooldown_hours)
    raw_trigger = bool(drift_share >= threshold or concept_drift_detected or auc_drop > 0.05)
    retraining_required = bool(raw_trigger and not in_cooldown)

    summary = {
        "window_size": len(current_data),
        "cooldown_active": in_cooldown,
        "data_drift": {
            "dataset_drift_detected": dataset_drift,
            "drifted_features_share": round(drift_share, 4),
            "threshold": threshold
        },
        "concept_drift": {
            "concept_drift_detected": concept_drift_detected,
            "evaluated_on_labels": has_enough_labels
        },
        "model_performance_decay": perf_summary,
        "retraining_required": retraining_required
    }

    with open("monitoring/reports/drift_metrics.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"Summary: {json.dumps(summary)}")
    return retraining_required


if __name__ == "__main__":
    run_drift_check()
