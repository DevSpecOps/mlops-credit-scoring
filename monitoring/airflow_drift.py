"""Evidently feature-drift evaluation plus supervised SciPy checks for Airflow.

Evidently DataDriftPreset runs in the Airflow runtime and saves native HTML/JSON
snapshots. SciPy remains responsible for the explicit supervised target-shift
and model-performance checks used by the retraining decision.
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


def _safe_roc_auc(labels: np.ndarray, probabilities: np.ndarray) -> float | None:
    """Return ROC-AUC only when the labelled window contains both classes."""
    if np.unique(np.asarray(labels)).size < 2:
        return None
    return float(roc_auc_score(labels, probabilities))


def _write_report(path: Path, summary: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = html.escape(json.dumps(summary, indent=2, ensure_ascii=False))
    path.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>Drift report</title>"
        "<style>body{font:14px system-ui;margin:2rem;max-width:70rem}pre{white-space:pre-wrap;"
        "background:#f4f4f4;padding:1rem;border-radius:8px}</style></head><body>"
        "<h1>Credit scoring drift report</h1><p>Evidently DataDriftPreset evaluates feature distributions. "
        "SciPy KS/chi-square checks evaluate supervised target shift and model performance.</p>"
        f"<pre>{payload}</pre></body></html>",
        encoding="utf-8",
    )


def _normalize_evidently_test_status(column: str, status: str | None) -> str:
    """Accept only conclusive Evidently test outcomes; fail closed otherwise."""
    if status not in {"FAIL", "SUCCESS"}:
        raise RuntimeError(
            f"Evidently returned an unusable per-column test status for {column}: {status!r}"
        )
    return status


def _validate_evidently_drift_aggregate(
    feature_cols: list[str],
    feature_results: dict[str, dict[str, Any]],
    drift_share_result: dict[str, Any],
) -> tuple[int, float, list[str]]:
    """Cross-check Evidently's aggregate count/share against per-column outcomes."""
    if not feature_cols:
        raise RuntimeError("Cannot validate Evidently drift share without feature columns.")

    expected_columns = set(feature_cols)
    actual_columns = set(feature_results)
    if actual_columns != expected_columns:
        raise RuntimeError(
            "Evidently per-column results do not match the requested feature set: "
            f"missing={sorted(expected_columns - actual_columns)}; "
            f"extra={sorted(actual_columns - expected_columns)}"
        )

    try:
        raw_count = drift_share_result["count"]
        raw_share = drift_share_result["share"]
        if isinstance(raw_count, bool) or not isinstance(raw_count, (int, float)):
            raise TypeError("count is not a numeric value")
        if isinstance(raw_share, bool) or not isinstance(raw_share, (int, float)):
            raise TypeError("share is not a numeric value")
        count_value = float(raw_count)
        evidently_share = float(raw_share)
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(
            "Evidently DriftedColumnsCount must contain numeric count and share values."
        ) from exc

    if not count_value.is_integer() or not 0 <= count_value <= len(feature_cols):
        raise RuntimeError(
            f"Evidently returned an invalid drifted-column count: {raw_count!r}"
        )
    if not 0.0 <= evidently_share <= 1.0:
        raise RuntimeError(
            f"Evidently returned an invalid drifted-column share: {raw_share!r}"
        )

    evidently_count = int(count_value)
    drifted_features = sorted(
        name for name, result in feature_results.items() if result["drift_detected"]
    )
    if len(drifted_features) != evidently_count:
        raise RuntimeError(
            "Evidently aggregate count disagrees with per-column test outcomes: "
            f"aggregate={evidently_count}; per_column={len(drifted_features)}"
        )

    computed_share = evidently_count / len(feature_cols)
    if abs(evidently_share - computed_share) > 1e-9:
        raise RuntimeError(
            "Evidently aggregate share disagrees with its count and requested feature set: "
            f"aggregate_share={evidently_share}; expected_share={computed_share}"
        )

    return evidently_count, evidently_share, drifted_features


def _run_evidently_data_drift_report(
    reference_data: pd.DataFrame,
    current_data: pd.DataFrame,
    feature_cols: list[str],
    drift_share_threshold: float,
    report_dir: Path,
) -> dict[str, Any]:
    """Run Evidently DataDriftPreset and persist native Snapshot artifacts."""
    try:
        import evidently
        from evidently import Report
        from evidently.presets import DataDriftPreset
    except ImportError as exc:
        raise RuntimeError(
            "Evidently AI is required by the Airflow drift stage. "
            "Install the pinned requirements-airflow.txt dependencies."
        ) from exc

    report_dir.mkdir(parents=True, exist_ok=True)
    html_path = report_dir / "evidently_drift_report.html"
    json_path = report_dir / "evidently_drift_report.json"
    feature_reference = reference_data.loc[:, feature_cols].copy()
    feature_current = current_data.loc[:, feature_cols].copy()
    report = Report(
        metrics=[
            DataDriftPreset(
                columns=list(feature_cols),
                method="ks",
                threshold=0.05,
                drift_share=drift_share_threshold,
                include_tests=True,
            )
        ],
        metadata={"project": "credit-scoring", "stage": "airflow-drift-detection"},
        include_tests=True,
    )
    snapshot = report.run(
        current_data=feature_current,
        reference_data=feature_reference,
        name="credit_scoring_feature_drift",
    )
    # In Evidently 0.7, persistence belongs to the returned Snapshot, not Report.
    snapshot.save_html(str(html_path))
    snapshot.save_json(str(json_path))
    payload = snapshot.dict()
    if not html_path.is_file() or html_path.stat().st_size == 0:
        raise RuntimeError("Evidently did not create its native HTML report.")
    if not json_path.is_file() or json_path.stat().st_size == 0:
        raise RuntimeError("Evidently did not create its native JSON report.")

    drift_share_result = None
    feature_results: dict[str, dict[str, Any]] = {}
    # Use Evidently's own per-column test status rather than guessing whether
    # a score is a p-value or distance statistic from its display name.
    tests_by_column: dict[str, str] = {}
    for test_result in snapshot.tests_results:
        test_metric = getattr(test_result, "metric_config", None)
        test_params = getattr(test_metric, "params", {}) if test_metric is not None else {}
        column = test_params.get("column") if isinstance(test_params, dict) else None
        if column:
            raw_status = getattr(test_result.status, "value", test_result.status)
            tests_by_column[str(column)] = str(raw_status).upper().split(".")[-1]

    for metric in payload.get("metrics", []):
        metric_name = str(metric.get("metric_name", ""))
        config = metric.get("config", {}) or {}
        value = metric.get("value")
        if "DriftedColumnsCount" in metric_name and isinstance(value, dict):
            drift_share_result = value
        elif "ValueDrift" in metric_name:
            column = config.get("column")
            if not column:
                continue
            score = float(value)
            status = tests_by_column.get(str(column))
            status = _normalize_evidently_test_status(str(column), status)
            feature_results[str(column)] = {
                "score": score,
                "threshold": float(config.get("threshold", 0.05)),
                "drift_detected": status == "FAIL",
                "method": "ks",
                "evidently_test_status": status,
            }

    missing_feature_results = sorted(set(feature_cols) - set(feature_results))
    if missing_feature_results:
        raise RuntimeError(
            "Evidently did not return ValueDrift results for all expected features: "
            f"{missing_feature_results}"
        )
    if not isinstance(drift_share_result, dict) or "share" not in drift_share_result:
        raise RuntimeError("Evidently did not return its DriftedColumnsCount aggregate result.")

    evidently_count, evidently_share, drifted_features = _validate_evidently_drift_aggregate(
        feature_cols=feature_cols,
        feature_results=feature_results,
        drift_share_result=drift_share_result,
    )
    dataset_drift_detected = evidently_share >= drift_share_threshold
    return {
        "engine": "Evidently DataDriftPreset",
        "version": str(evidently.__version__),
        "method": "ks",
        "feature_count": len(feature_cols),
        "feature_columns": list(feature_cols),
        "per_feature_threshold": 0.05,
        "dataset_drift_share_threshold": drift_share_threshold,
        "drifted_features_count": evidently_count,
        "drifted_features_share": evidently_share,
        "drifted_features": drifted_features,
        "dataset_drift_detected": dataset_drift_detected,
        "feature_results": feature_results,
        "html_report": str(html_path),
        "json_report": str(json_path),
        "metric_result_count": len(payload.get("metrics", [])),
        "tests_present": bool(snapshot.tests_results),
    }


def run_drift_check(
    current_path: str = "data/processed/current.csv",
    reference_path: str = "data/processed/reference.csv",
    threshold: float = 0.35,
    min_window_size: int = 100,
    min_labeled_samples: int = 50,
    cooldown_hours: int = 0,
    inject_drift: bool = False,
) -> bool:
    """Evaluate feature drift with Evidently and supervised decay with SciPy."""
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

    evidently_evidence = _run_evidently_data_drift_report(
        reference_data=reference_data,
        current_data=current_data,
        feature_cols=feature_cols,
        drift_share_threshold=threshold,
        report_dir=report_dir,
    )
    scipy_feature_pvalues = {
        name: _ks_pvalue(reference_data[name], current_data[name]) for name in feature_cols
    }
    scipy_drifted_features = [
        name for name, pvalue in scipy_feature_pvalues.items() if pvalue < 0.05
    ]
    scipy_drift_share = len(scipy_drifted_features) / len(feature_cols)
    drifted_features = evidently_evidence["drifted_features"]
    drift_share = evidently_evidence["drifted_features_share"]
    dataset_drift = evidently_evidence["dataset_drift_detected"]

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

        current_auc = _safe_roc_auc(labels, probabilities)
        current_f1 = float(f1_score(labels, predictions, zero_division=0))
        current_precision = float(precision_score(labels, predictions, zero_division=0))
        current_recall = float(recall_score(labels, predictions, zero_division=0))
        current_brier = float(brier_score_loss(labels, probabilities))
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        auc_is_evaluable = current_auc is not None
        auc_drop = float(baseline["roc_auc"] - current_auc) if auc_is_evaluable else 0.0
        concept_drift_detected = bool(target_shift or (auc_is_evaluable and auc_drop > 0.05))
        perf_summary = {
            "status": "evaluated" if auc_is_evaluable else "insufficient_target_classes",
            "labeled_samples": len(labeled_df),
            "baseline_roc_auc": float(baseline["roc_auc"]),
            "current_roc_auc": round(current_auc, 4) if auc_is_evaluable else None,
            "roc_auc_status": "evaluated" if auc_is_evaluable else "skipped_single_class_window",
            "current_f1": round(current_f1, 4),
            "current_precision": round(current_precision, 4),
            "current_recall": round(current_recall, 4),
            "current_brier_score": round(current_brier, 4),
            "roc_auc_drop": round(auc_drop, 4) if auc_is_evaluable else None,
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
            "engine": "Evidently DataDriftPreset",
            "dataset_drift_detected": dataset_drift,
            "drifted_features_share": round(drift_share, 4),
            "drifted_features": drifted_features,
            "threshold": threshold,
            "test": "Evidently DataDriftPreset with KS per-column tests; p < 0.05",
            "scipy_cross_check": {
                "drifted_features_share": round(scipy_drift_share, 4),
                "drifted_features": scipy_drifted_features,
                "method": "SciPy two-sample Kolmogorov-Smirnov, p < 0.05",
            },
        },
        "concept_drift": {
            "concept_drift_detected": concept_drift_detected,
            "target_distribution_shift": target_shift,
            "evaluated_on_labels": has_enough_labels,
        },
        "model_performance_decay": perf_summary,
        "evidently": evidently_evidence,
        "retraining_required": retraining_required,
    }
    metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    _write_report(report_path, summary)
    print(f"Summary: {json.dumps(summary)}")
    return retraining_required
