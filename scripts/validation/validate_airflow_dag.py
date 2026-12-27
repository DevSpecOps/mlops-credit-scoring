from __future__ import annotations

from datetime import timedelta
import os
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

    integration_test_mode = os.getenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "false").strip().lower() == "true"
    if dag.catchup is not False:
        raise RuntimeError("DAG catchup must be False")
    if dag.max_active_runs != 1:
        raise RuntimeError("DAG max_active_runs must equal 1")
    timetable = getattr(dag, "timetable", None)
    if integration_test_mode:
        if dag.schedule is not None:
            raise RuntimeError("Integration-test profile must disable automatic scheduling and allow only manual runs")
    else:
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

    expected_namespace = os.getenv("MLOPS_KUBERNETES_NAMESPACE", "production")
    for task_id in ("retrain_and_quantize_model", "deploy_updated_api", "verify_production_endpoint"):
        task = dag.get_task(task_id)
        if task.namespace != expected_namespace:
            raise RuntimeError(
                f"{task_id} namespace mismatch: expected {expected_namespace!r}, got {task.namespace!r}"
            )
        if task.in_cluster is not True:
            raise RuntimeError(f"{task_id} must use explicit in-cluster Kubernetes credentials")

    if integration_test_mode:
        if os.getenv("MLOPS_ENVIRONMENT", "production").strip().lower() != "local":
            raise RuntimeError("Integration-test profile must use MLOPS_ENVIRONMENT=local")
        if expected_namespace != "mlops-airflow-test":
            raise RuntimeError("Integration-test profile is pinned to namespace mlops-airflow-test")
        if "dvc remote modify yandex-s3" not in dag.get_task("retrain_and_quantize_model").arguments[0]:
            raise RuntimeError("Integration-test Trainer must configure its dedicated DVC/S3 endpoint")
    elif (
        expected_namespace != "production"
        or os.getenv("MLOPS_ENVIRONMENT", "production").strip().lower() != "production"
    ):
        raise RuntimeError("A non-production environment/namespace requires the explicit integration-test profile")

    deployer = dag.get_task("deploy_updated_api")
    expected_deployer_image = os.getenv(
        "MLOPS_DEPLOY_IMAGE",
        "credit-scoring-airflow:integration"
        if integration_test_mode
        else "ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-airflow:{{ var.value.trainer_image_tag }}",
    )
    if deployer.image != expected_deployer_image:
        raise RuntimeError(
            f"API deploy Pod image mismatch: expected {expected_deployer_image!r}, got {deployer.image!r}"
        )
    if deployer.container_security_context is None or deployer.container_security_context.read_only_root_filesystem is not True:
        raise RuntimeError("API deploy task container must use a read-only root filesystem")

    trainer = dag.get_task("retrain_and_quantize_model")
    verifier = dag.get_task("verify_production_endpoint")
    for task in (trainer, deployer, verifier):
        resources = task.container_resources
        if resources is None:
            raise RuntimeError(f"{task.task_id} must declare container requests and limits for namespace ResourceQuota")
        for section_name in ("requests", "limits"):
            section = getattr(resources, section_name, None) or {}
            if not section.get("cpu") or not section.get("memory"):
                raise RuntimeError(
                    f"{task.task_id} must declare CPU and memory {section_name} for namespace ResourceQuota"
                )
    raw_trainer_env = trainer.env_vars or {}
    trainer_env = (
        raw_trainer_env
        if isinstance(raw_trainer_env, dict)
        else {item.name: item.value for item in raw_trainer_env}
    )
    if trainer_env.get("PYTHONPATH") != "/opt/python:/workspace":
        raise RuntimeError("Trainer task PYTHONPATH must preserve installed /opt/python dependencies and /workspace source")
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
    if trainer.init_containers:
        raise RuntimeError("Trainer Pod must not use initContainers with an unrendered templated image")
    trainer_command = " ".join(trainer.arguments or [])
    if "cp -Rf /app/. /workspace/" not in trainer_command:
        raise RuntimeError("Trainer main container must prepare its isolated writable workspace")
    if "git config --global --add safe.directory /workspace" not in trainer_command:
        raise RuntimeError("Trainer workspace must be registered as a Git safe.directory before DVC staging")
    trainer_mounts = {mount.mount_path for mount in trainer.volume_mounts or []}
    if not {"/workspace", "/tmp", "/var/tmp", "/home/app"}.issubset(trainer_mounts):
        raise RuntimeError("Trainer Pod must mount isolated workspace, temp, and home volumes")
    trainer_security = trainer.container_security_context
    if trainer_security is None or trainer_security.read_only_root_filesystem is not True:
        raise RuntimeError("Trainer container must use a read-only root filesystem")
    deploy_security = dag.get_task("deploy_updated_api").container_security_context
    if deploy_security is None or deploy_security.read_only_root_filesystem is not True:
        raise RuntimeError("API deploy task container must use a read-only root filesystem")
    if trainer.retries != 2 or trainer.retry_delay != timedelta(minutes=5):
        raise RuntimeError("Trainer task retry policy must be 2 retries with a 5-minute delay")
    if dag.get_task("deploy_updated_api").service_account_name != "airflow-deployer":
        raise RuntimeError("Deploy task must use airflow-deployer ServiceAccount")
    if dag.get_task("verify_production_endpoint").service_account_name != "airflow-verifier":
        raise RuntimeError("Verification task must use airflow-verifier ServiceAccount")

    print("[PASS] Airflow DagBag import_errors: 0")
    print(f"[PASS] DAG: {dag.dag_id}; tasks={len(actual_tasks)}; edges={len(actual_edges)}")
    print(
        "[PASS] Manual-only integration schedule; catchup=False; max_active_runs=1"
        if integration_test_mode
        else "[PASS] Weekly production schedule; catchup=False; max_active_runs=1"
    )
    print("[PASS] Trainer ServiceAccount and Secret reference validated")
    print(f"[PASS] API deploy task image={deployer.image!r}; read-only root filesystem")
    print(f"[PASS] KubernetesPodOperator tasks use namespace={expected_namespace!r} and in-cluster credentials")
    print(f"[PASS] Airflow profile: {'isolated integration' if integration_test_mode else 'production defaults'}")


if __name__ == "__main__":
    main()
