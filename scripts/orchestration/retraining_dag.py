from datetime import datetime, timedelta
from airflow import DAG
from airflow.operators.python import PythonOperator, ShortCircuitOperator
from airflow.providers.cncf.kubernetes.operators.kubernetes_pod import KubernetesPodOperator
from airflow.models import Variable
from scripts.orchestration.dag_tasks import (
    check_drift_callable,
    validate_and_compare_callable,
    promote_model_callable
)

REGISTRY_IMAGE = "ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-trainer:latest"

default_args = {
    "owner": "mlops-team",
    "depends_on_past": False,
    "start_date": datetime(2026, 1, 1),
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}

with DAG(
    dag_id="credit_scoring_retraining",
    default_args=default_args,
    description="Closed-loop MLOps retraining pipeline: Drift -> Train -> Validate -> Promote -> Deploy -> Verify",
    schedule_interval=timedelta(weeks=1),
    catchup=False,
    tags=["mlops", "credit-scoring", "retraining"],
) as dag:

    detect_drift = ShortCircuitOperator(
        task_id="detect_data_drift",
        python_callable=check_drift_callable,
    )

    retrain_model = KubernetesPodOperator(
        task_id="retrain_and_quantize_model",
        namespace="production",
        image=REGISTRY_IMAGE,
        cmds=["sh", "-c"],
        arguments=[
            "dvc pull -R || true && "
            "python scripts/model_training/train_nn.py && "
            "python scripts/model_training/onnx_conversion.py && "
            "python scripts/model_training/benchmark.py && "
            "dvc push || true"
        ],
        name="credit-scoring-retrain-pod",
        is_delete_operator_pod=True,
        get_logs=True,
        env_vars={
            "PYTHONPATH": "/app",
            "DVC_REMOTE_URL": Variable.get("dvc_remote_url", default_var="s3://credit-scoring-mlops-production-bucket")
        },
    )

    validate_model = PythonOperator(
        task_id="validate_candidate_model",
        python_callable=validate_and_compare_callable,
    )

    promote_model = PythonOperator(
        task_id="promote_and_register_model",
        python_callable=promote_model_callable,
    )

    deploy_api = KubernetesPodOperator(
        task_id="deploy_updated_api",
        namespace="production",
        image="bitnami/kubectl:latest",
        cmds=["sh", "-c"],
        arguments=[
            "kubectl set env deployment/credit-scoring-api MODEL_VERSION={{ ti.xcom_pull(task_ids='promote_and_register_model') }} -n production && "
            "kubectl rollout restart deployment/credit-scoring-api -n production && "
            "kubectl rollout status deployment/credit-scoring-api -n production --timeout=120s"
        ],
        name="credit-scoring-deploy-pod",
        is_delete_operator_pod=True,
        get_logs=True,
    )

    verify_endpoint = KubernetesPodOperator(
        task_id="verify_production_endpoint",
        namespace="production",
        image="curlimages/curl:8.5.0",
        cmds=["sh", "-c"],
        arguments=["curl -f http://cluster.local"],
        name="credit-scoring-verify-pod",
        is_delete_operator_pod=True,
        get_logs=True,
    )

    detect_drift >> retrain_model >> validate_model >> promote_model >> deploy_api >> verify_endpoint
