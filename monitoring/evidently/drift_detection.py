import os
import json
import numpy as np
import pandas as pd
from sklearn.datasets import make_classification
from evidently.report import Report
from evidently.metric_preset import DataDriftPreset

def generate_sample_datasets():
    """Generates reference (train) and drifted current datasets for demonstration."""
    X_ref, y_ref = make_classification(n_samples=1000, n_features=20, random_state=42)
    cols = [f"feature_{i}" for i in range(20)]
    ref_df = pd.DataFrame(X_ref, columns=cols)
    ref_df["target"] = y_ref

    # Simulate slight covariate shift in production data
    X_curr, y_curr = make_classification(n_samples=500, n_features=20, random_state=99)
    X_curr[:, 0] = X_curr[:, 0] + 1.5  # Inject drift into feature_0
    curr_df = pd.DataFrame(X_curr, columns=cols)
    curr_df["target"] = y_curr
    return ref_df, curr_df

def run_drift_check(threshold: float = 0.2) -> bool:
    os.makedirs("monitoring/reports", exist_ok=True)
    reference_data, current_data = generate_sample_datasets()

    report = Report(metrics=[DataDriftPreset()])
    report.run(reference_data=reference_data, current_data=current_data)

    html_path = "monitoring/reports/drift_report.html"
    json_path = "monitoring/reports/drift_metrics.json"
    report.save_html(html_path)

    result_dict = report.as_dict()
    drift_share = result_dict["metrics"][0]["result"]["drift_share"]
    dataset_drift = result_dict["metrics"][0]["result"]["dataset_drift"]

    summary = {
        "dataset_drift_detected": dataset_drift,
        "drifted_features_share": round(drift_share, 4),
        "threshold": threshold,
        "retraining_required": drift_share >= threshold
    }

    with open(json_path, "w") as f:
        json.dump(summary, f, indent=2)

    print(f"Drift report saved to {html_path}")
    print(f"Summary: {json.dumps(summary)}")
    return summary["retraining_required"]

if __name__ == "__main__":
    run_drift_check()
