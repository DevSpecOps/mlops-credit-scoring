import json
from unittest.mock import patch

from scripts.data.generate_drift_scenario import generate_scenario
from scripts.model_training.train_nn import train
from scripts.model_training.onnx_conversion import export_and_validate
from scripts.model_training.benchmark import run_benchmarks
from scripts.model_training.package_release import build_release_manifest
from monitoring.evidently.drift_detection import run_drift_check
from scripts.orchestration.dag_tasks import (
    validate_and_compare_callable,
    promote_model_callable
)


class DummyTI:
    def __init__(self, store: dict):
        self.store = store

    def xcom_pull(self, task_ids: str):
        return self.store.get(task_ids)


if __name__ == "__main__":
    print("=== Step 1: Drift Detection on Production Window ===")
    drift_csv = generate_scenario("covariate_drift", output_path="data/simulation/covariate_drift.csv")
    triggered = run_drift_check(current_path=drift_csv, cooldown_hours=0, inject_drift=False)
    assert triggered is True, "Expected drift trigger to fire on covariate_drift scenario"

    print("\n=== Step 2: Retrain, Export ONNX & Publish Versioned Release to S3 ===")
    new_ver = train()
    export_and_validate()
    run_benchmarks()
    manifest = build_release_manifest()
    assert manifest["model_version"] == new_ver

    xcom_store = {}
    ti = DummyTI(xcom_store)

    print("\n=== Step 3: Fetch from S3 URI, Verify SHA256 & Evaluate Candidate ===")
    with patch("scripts.orchestration.dag_tasks._ensure_dvc_assets"):
        val_res = validate_and_compare_callable()
    xcom_store["validate_candidate_model"] = val_res

    print("\n=== Step 4: Quality Gate & Atomic Champion Promotion ===")
    deploy_spec = promote_model_callable(ti=ti)
    assert deploy_spec["version"] == new_ver
    assert deploy_spec["model_sha256"] == manifest["model_sha256"]

    with open("models/registry.json", encoding="utf-8") as f:
        reg = json.load(f)
    assert reg["champion"]["version"] == new_ver
    print(f"\nClosed-loop DAG dry-run PASSED! Promoted Champion: {json.dumps(deploy_spec)}")
