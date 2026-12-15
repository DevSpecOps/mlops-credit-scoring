import os
import json
import hashlib
from datetime import datetime, timezone
import joblib
import numpy as np
import pandas as pd
import onnxruntime as ort
from sklearn.metrics import roc_auc_score, f1_score, precision_score, recall_score, brier_score_loss

DEFAULT_REGISTRY_PATH = "models/registry.json"


def compute_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_json(path: str, payload: dict):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp_path, path)


def evaluate_onnx_on_validation(
    model_path: str,
    scaler_path: str,
    val_csv_path: str = "data/processed/validation.csv",
    expected_sha256: str | None = None
) -> dict:
    """Independently validates ONNX artifact checksum, output shape/NaNs, and metrics on validation set."""
    if not os.path.exists(model_path) or not os.path.exists(scaler_path):
        raise FileNotFoundError(f"Artifact missing: {model_path} or {scaler_path}")

    actual_sha = compute_sha256(model_path)
    if expected_sha256 and actual_sha != expected_sha256:
        raise ValueError(f"Checksum mismatch: expected {expected_sha256}, got {actual_sha}")

    val_df = pd.read_csv(val_csv_path)
    feature_cols = [f"feature_{i}" for i in range(20)]
    scaler = joblib.load(scaler_path)
    X_val_scaled = scaler.transform(val_df[feature_cols].values).astype(np.float32)
    y_val = val_df["target"].values

    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    raw_out = sess.run(None, {sess.get_inputs()[0].name: X_val_scaled})[0]

    if raw_out.shape != (len(val_df), 1):
        raise ValueError(f"Invalid output shape {raw_out.shape}, expected {(len(val_df), 1)}")
    if np.isnan(raw_out).any() or np.isinf(raw_out).any():
        raise ValueError("Model output contains NaN or Inf values")

    probs = raw_out.flatten()
    preds = (probs >= 0.5).astype(int)

    return {
        "roc_auc": round(float(roc_auc_score(y_val, probs)), 4),
        "f1_score": round(float(f1_score(y_val, preds)), 4),
        "precision": round(float(precision_score(y_val, preds)), 4),
        "recall": round(float(recall_score(y_val, preds)), 4),
        "brier_score": round(float(brier_score_loss(y_val, probs)), 4),
        "sha256": actual_sha
    }


def should_promote(
    candidate: dict,
    champion: dict | None,
    min_auc: float = 0.85,
    min_recall: float = 0.80,
    max_auc_drop: float = 0.002,
    max_f1_drop: float = 0.025,
    max_recall_drop: float = 0.015
) -> tuple[bool, str]:
    """Enforces absolute quality thresholds and regression limits against current Champion."""
    if candidate["roc_auc"] < min_auc:
        return False, f"Rejected: ROC-AUC {candidate['roc_auc']} < min_auc {min_auc}"
    if candidate.get("recall", 1.0) < min_recall:
        return False, f"Rejected: Recall {candidate.get('recall')} < min_recall {min_recall}"

    if champion is None:
        return True, "Approved: No existing Champion (initial promotion)"

    if candidate["roc_auc"] < champion["roc_auc"] - max_auc_drop:
        return False, f"Rejected: ROC-AUC regression ({candidate['roc_auc']} < {champion['roc_auc']} - {max_auc_drop})"
    if candidate["f1_score"] < champion.get("f1_score", 0.0) - max_f1_drop:
        return False, f"Rejected: F1 regression ({candidate['f1_score']} < {champion['f1_score']} - {max_f1_drop})"
    if candidate.get("recall", 1.0) < champion.get("recall", 0.0) - max_recall_drop:
        return False, f"Rejected: Recall regression ({candidate['recall']} < {champion['recall']} - {max_recall_drop})"

    return True, "Approved: Candidate passed all absolute and regression gates"


def promote_candidate(
    candidate_entry: dict,
    reason: str = "Automated drift-triggered retraining",
    registry_path: str = DEFAULT_REGISTRY_PATH
) -> dict:
    """Atomically promotes Candidate to Champion if quality gates pass; otherwise keeps Champion unchanged."""
    if os.path.exists(registry_path):
        with open(registry_path, encoding="utf-8") as f:
            registry = json.load(f)
    else:
        registry = {"champion": None, "candidate": None, "previous_champion": None, "history": []}

    current_champion = registry.get("champion")
    approved, gate_msg = should_promote(candidate_entry, current_champion)

    if not approved:
        registry["candidate"] = {**candidate_entry, "status": "rejected", "gate_message": gate_msg}
        atomic_write_json(registry_path, registry)
        return {"promoted": False, "message": gate_msg, "active_champion": current_champion}

    promoted_record = {
        **candidate_entry,
        "promoted_at": datetime.now(timezone.utc).isoformat(),
        "promotion_reason": reason
    }
    registry["previous_champion"] = current_champion
    registry["champion"] = promoted_record
    registry["candidate"] = None
    registry.setdefault("history", []).append({
        "version": promoted_record["version"],
        "roc_auc": promoted_record["roc_auc"],
        "f1_score": promoted_record["f1_score"],
        "promoted_at": promoted_record["promoted_at"],
        "reason": reason
    })
    atomic_write_json(registry_path, registry)
    return {"promoted": True, "message": gate_msg, "active_champion": promoted_record}


def rollback_champion(registry_path: str = DEFAULT_REGISTRY_PATH) -> dict:
    """Restores previous_champion as active champion atomically."""
    if not os.path.exists(registry_path):
        raise FileNotFoundError(f"Registry not found at {registry_path}")
    with open(registry_path, encoding="utf-8") as f:
        registry = json.load(f)

    prev = registry.get("previous_champion")
    if not prev:
        raise RuntimeError("No previous_champion available for rollback")

    current = registry.get("champion")
    registry["champion"] = {**prev, "rolled_back_at": datetime.now(timezone.utc).isoformat()}
    registry["previous_champion"] = current
    atomic_write_json(registry_path, registry)
    return registry["champion"]
