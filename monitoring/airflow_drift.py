"""Dependency-light drift checks for the Airflow control-plane image.

The monitoring image may still use Evidently for richer dashboards. Airflow
uses these statistical tests directly so Evidently's legacy Pydantic<2 stack
does not conflict with the Airflow runtime's Pydantic 2 dependencies.
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency, ks_2samp
from sklearn.metrics import (
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


def is_in_cooldown(
    registry_path: str = "models/registry.json", cooldown_hours: int = 24
) -> bool:
    """Return True while the active Champion is inside its promotion cooldown."""
    if cooldown_hours <= 0 or not os.path.exists(registry_path):
        return False
    with open(registry_path, encoding="utf-8") as handle:
        registry = json.load(handle)
    promoted_at = (registry.get("champion") or {}).get("promoted_at")
    if not promoted_at:
        return False
    promoted_dt = datetime.fromisoformat(promoted_at.replace("Z", "+00:00"))
    elapsed_hours = (datetime.now(timezone.utc) - promoted_dt).total_seconds() / 3600.0
    return elapsed_hours < cooldown_hours


def _numeric_values(values: pd.Series) -> np.ndarray:
    numeric = pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)
    return numeric.dropna().to_numpy(dtype=float)


def _ks_pvalue(reference: pd.Series, current: pd.Series) -> float:
    ref = _numeric_values(reference)
    cur = _numeric_values(current)
    if ref.size < 2 or cur.size < 2:
        return 1.0
    return float(ks_2samp(ref, cur, alternative="two-sided", method="auto").pvalue)


def _target_distribution_shift(reference: pd.Series, current: pd.Series) -> bool:
    ref = reference.dropna()
    cur = current.dropna()
    if len(ref) < 2 or len(cur) < 2:
        return False

    # For binary/categorical targets, compare category proportions. For a
    # continuous target, use a two-sample Kolmogorov-Smirnov test.
    combined = pd.concat([ref, cur], ignore_index=True)
    if combined.nunique(dropna=True) <= 20:
        categories = sorted(combined.astype(str).unique().tolist())
        ref_counts = ref.astype(str).value_counts().reindex(categories, fill_value=0).to_numpy()
        cur_counts = cur.astype(str).value_counts().reindex(categories, fill_value=0).to_numpy()
        table = np.vstack([ref_counts, cur_counts])
        if table.shape[1] < 2 or np.any(table.sum(axis=0) == 0):
            return False
        try:
            _, pvalue, _, _ = chi2_contingency(table, correction=False)
            return bool(pvalue < 0.05)
        except ValueError:
            return False
    return _ks_pvalue(ref, cur) < 0.05


def _write_report(path: Path, summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = html.escape(json.dumps(summary, indent=2, ensure_ascii=False))
    path.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>Drift report</title>"
        "<style>body{font:14px system-ui;margin:2rem;max-width:70rem}pre{white-space:pre-wrap;"
        "background:#f4f4f4;padding:1rem;border-radius:8px}</style></head><body>"
        "<h1>Credit scoring drift report</h1><p>Airflow statistical fallback: two-sample KS tests "
        "for numeric features and chi-square/KS tests for target distribution.</p>"
        f"<pre>{payload}</pre></body></html>",
        encoding="utf-8",
    )


def run_drift_check(
    current_path: str = "data/processed/current.csv",
    reference_path: str = "data/processed/reference.csv",
    threshold: float = 0.35,
    min_window_size: int = 100,
    min_labeled_samples: int = 50,
    cooldown_hours: int = 0,
    inject_drift: bool = False,
) -> bool:
    """Check covariate drift and labeled-window quality decay using SciPy."""
    report_dir = Path("monitoring/reports")
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "drift_report.html"
    metrics_path = report_dir / "drift_metrics.json"

    if not Path(reference_path).is_file() or not Path(current_path).is_file():
        raise FileNotFoundError(f"Dataset missing: {reference_path} or {current_path}")

    reference_data = pd.read_csv(reference_path)
    current_data = pd.read_csv(current_path)
    feature_cols = [f"feature_{index}" for index in range(20)]
    missing_reference = [name for name in feature_cols if name not in reference_data.columns]
    missing_current = [name for name in feature_cols if name not in current_data.columns]
    if missing_reference or missing_current:
        raise ValueError(
            "Drift datasets lack required features: "
            f"reference={missing_reference}, current={missing_current}"
        )

    if inject_drift:
        current_data = current_data.copy()
        current_data["feature_0"] = current_data["feature_0"] + 1.8
        current_data["feature_1"] = current_data["feature_1"] + 1.8

    if len(current_data) < min_window_size:
        summary = {
            "status": "skipped_insufficient_samples",
            "window_size": len(current_data),
            "min_window_size": min_window_size,
            "retraining_required": False,
        }
        metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        _write_report(report_path, summary)
        print(f"Summary: {json.dumps(summary)}")
        return False

    feature_pvalues = {
        name: _ks_pvalue(reference_data[name], current_data[name]) for name in feature_cols
    }
    drifted_features = [name for name, pvalue in feature_pvalues.items() if pvalue < 0.05]
    drift_share = len(drifted_features) / len(feature_cols)
    dataset_drift = drift_share >= threshold

    labeled_df = (
        current_data.dropna(subset=["target"])
        if "target" in current_data.columns
        else pd.DataFrame()
    )
    has_enough_labels = len(labeled_df) >= min_labeled_samples
    concept_drift_detected = False
    auc_drop = 0.0
    perf_summary: dict[str, Any] = {
        "status": "skipped_insufficient_labels",
        "labeled_samples": len(labeled_df),
    }

    if has_enough_labels and "target" in reference_data.columns:
        target_shift = _target_distribution_shift(reference_data["target"], labeled_df["target"])
        scaler_path = Path("models/scaler.pkl")
        model_path = Path("models/model_quantized.onnx")
        baseline_path = Path("models/metrics.json")
        for required in (scaler_path, model_path, baseline_path):
            if not required.is_file():
                raise FileNotFoundError(
                    f"Champion release artifact required for drift evaluation is missing: {required}"
                )

        import onnxruntime as ort

        scaler = joblib.load(scaler_path)
        session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        scaled = scaler.transform(labeled_df[feature_cols].values).astype(np.float32)
        probabilities = session.run(None, {session.get_inputs()[0].name: scaled})[0].reshape(-1)
        predictions = (probabilities >= 0.5).astype(int)
        labels = labeled_df["target"].astype(int).to_numpy()

        current_auc = float(roc_auc_score(labels, probabilities))
        current_f1 = float(f1_score(labels, predictions, zero_division=0))
        current_precision = float(precision_score(labels, predictions, zero_division=0))
        current_recall = float(recall_score(labels, predictions, zero_division=0))
        current_brier = float(brier_score_loss(labels, probabilities))
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        auc_drop = float(baseline["roc_auc"] - current_auc)
        concept_drift_detected = bool(target_shift or auc_drop > 0.05)
        perf_summary = {
            "status": "evaluated",
            "labeled_samples": len(labeled_df),
            "baseline_roc_auc": float(baseline["roc_auc"]),
            "current_roc_auc": round(current_auc, 4),
            "current_f1": round(current_f1, 4),
            "current_precision": round(current_precision, 4),
            "current_recall": round(current_recall, 4),
            "current_brier_score": round(current_brier, 4),
            "roc_auc_drop": round(auc_drop, 4),
            "target_distribution_shift": target_shift,
        }
    else:
        target_shift = False

    in_cooldown = is_in_cooldown(cooldown_hours=cooldown_hours)
    raw_trigger = bool(drift_share >= threshold or concept_drift_detected or auc_drop > 0.05)
    retraining_required = bool(raw_trigger and not in_cooldown)
    summary = {
        "window_size": len(current_data),
        "cooldown_active": in_cooldown,
        "data_drift": {
            "dataset_drift_detected": dataset_drift,
            "drifted_features_share": round(drift_share, 4),
            "drifted_features": drifted_features,
            "threshold": threshold,
            "test": "two-sample Kolmogorov-Smirnov, p < 0.05",
        },
        "concept_drift": {
            "concept_drift_detected": concept_drift_detected,
            "target_distribution_shift": target_shift,
            "evaluated_on_labels": has_enough_labels,
        },
        "model_performance_decay": perf_summary,
        "retraining_required": retraining_required,
    }
    metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_report(report_path, summary)
    print(f"Summary: {json.dumps(summary)}")
    return retraining_required
