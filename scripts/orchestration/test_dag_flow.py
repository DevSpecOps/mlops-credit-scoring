from scripts.orchestration.dag_tasks import (
    check_drift_callable,
    validate_and_compare_callable,
    promote_model_callable
)


class DummyTI:
    def __init__(self, data):
        self.data = data

    def xcom_pull(self, task_ids):
        return self.data


if __name__ == "__main__":
    print("=== Step 1: Drift Detection Task ===")
    triggered = check_drift_callable()
    assert triggered is True

    print("\n=== Step 2: Candidate Validation & Champion Comparison ===")
    val_res = validate_and_compare_callable()

    print("\n=== Step 3: Model Promotion & Registry Update ===")
    new_ver = promote_model_callable(ti=DummyTI(val_res))
    print(f"\nDAG dry-run completed successfully! Active Champion version: {new_ver}")
