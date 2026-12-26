from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from airflow.dag_processing.dagbag import DagBag
from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator
from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from airflow.sdk import DeltaTriggerTimetable


def main() -> None:
    project_root = Path(__file__).resolve().parents[2]
    dag_folder = project_root / "scripts" / "orchestration"
    bag = DagBag(
        dag_folder=str(dag_folder),
    )
    if bag.import_errors:
        details = "\n".join(f"{path}: {error}" for path, error in bag.import_errors.items())
        raise RuntimeError(f"Airflow DagBag import errors:\n{details}")

    dag = bag.dags.get("credit_scoring_retraining")
    if dag is None:
        raise RuntimeError("credit_scoring_retraining was not registered by DagBag")

    expected_tasks = {
        "detect_data_drift",
        "retrain_and_quantize_model",
        "validate_candidate_model",
        "promote_and_register_model",
        "deploy_updated_api",
        "verify_production_endpoint",
    }
    actual_tasks = set(dag.task_dict)
    if actual_tasks != expected_tasks:
        raise RuntimeError(
            f"Unexpected DAG task set. Missing={sorted(expected_tasks - actual_tasks)}; "
            f"extra={sorted(actual_tasks - expected_tasks)}"
        )

    expected_edges = {
        ("detect_data_drift", "retrain_and_quantize_model"),
        ("retrain_and_quantize_model", "validate_candidate_model"),
        ("validate_candidate_model", "promote_and_register_model"),
        ("promote_and_register_model", "deploy_updated_api"),
        ("deploy_updated_api", "verify_production_endpoint"),
    }
    actual_edges = {
        (upstream, downstream.task_id)
        for downstream in dag.tasks
        for upstream in downstream.upstream_task_ids
    }
    if actual_edges != expected_edges:
        raise RuntimeError(
            f"Unexpected DAG edges. Missing={sorted(expected_edges - actual_edges)}; "
            f"extra={sorted(actual_edges - expected_edges)}"
        )

    if dag.catchup is not False:
        raise RuntimeError("DAG catchup must be False")
    if dag.max_active_runs != 1:
        raise RuntimeError("DAG max_active_runs must equal 1")
    timetable = getattr(dag, "timetable", None)
    if not isinstance(timetable, DeltaTriggerTimetable):
        raise RuntimeError(f"DAG must use Airflow's weekly delta trigger timetable; got {type(timetable).__name__}")
    if timetable.delta != timedelta(weeks=1):
        raise RuntimeError(f"DAG must be scheduled weekly; got delta={timetable.delta!r}")

    if not isinstance(dag.get_task("detect_data_drift"), ShortCircuitOperator):
        raise RuntimeError("Drift detection must be a ShortCircuitOperator trigger")
    for task_id in ("validate_candidate_model", "promote_and_register_model"):
        if not isinstance(dag.get_task(task_id), PythonOperator):
            raise RuntimeError(f"{task_id} must be a PythonOperator")
    for task_id in ("retrain_and_quantize_model", "deploy_updated_api", "verify_production_endpoint"):
        if not isinstance(dag.get_task(task_id), KubernetesPodOperator):
            raise RuntimeError(f"{task_id} must be a KubernetesPodOperator")

    trainer = dag.get_task("retrain_and_quantize_model")
    if trainer.service_account_name != "airflow-trainer":
        raise RuntimeError("Trainer task must use airflow-trainer ServiceAccount")
    if not trainer.env_from:
        raise RuntimeError("Trainer task must receive credentials through Secret env_from")
    secret_names = {
        item.secret_ref.name for item in trainer.env_from if getattr(item, "secret_ref", None)
    }
    if "scoring-s3-credentials" not in secret_names:
        raise RuntimeError("Trainer task must reference scoring-s3-credentials Kubernetes Secret")
    if trainer.do_xcom_push is not False:
        raise RuntimeError("Trainer Pod must not push large model artifacts through XCom")
    if trainer.retries != 2 or trainer.retry_delay != timedelta(minutes=5):
        raise RuntimeError("Trainer task retry policy must be 2 retries with a 5-minute delay")
    if dag.get_task("deploy_updated_api").service_account_name != "airflow-deployer":
        raise RuntimeError("Deploy task must use airflow-deployer ServiceAccount")
    if dag.get_task("verify_production_endpoint").service_account_name != "airflow-verifier":
        raise RuntimeError("Verification task must use airflow-verifier ServiceAccount")

    print("[PASS] Airflow DagBag import_errors: 0")
    print(f"[PASS] DAG: {dag.dag_id}; tasks={len(actual_tasks)}; edges={len(actual_edges)}")
    print("[PASS] Weekly schedule; catchup=False; max_active_runs=1")
    print("[PASS] Trainer ServiceAccount and Secret reference validated")


if __name__ == "__main__":
    main()
