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

TRAINER_IMAGE_TAG = Variable.get("trainer_image_tag", default_var="sha-pinned-release")
TRAINER_IMAGE = f"ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-trainer:{TRAINER_IMAGE_TAG}"
SERVICE_HEALTH_URL = "http://credit-scoring-service.production.svc.cluster.local/health"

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
    description="Closed-loop MLOps retraining pipeline: Drift -> Train -> Package S3 -> Validate -> Promote -> Deploy -> Verify",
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
        image=TRAINER_IMAGE,
        cmds=["sh", "-c"],
        arguments=[
            "set -e && "
            "dvc pull data/processed.dvc && "
            "python scripts/model_training/train_nn.py && "
            "python scripts/model_training/onnx_conversion.py && "
            "python scripts/model_training/benchmark.py && "
            "python scripts/model_training/package_release.py && "
            "dvc commit -f && dvc push && "
            "mkdir -p /airflow/xcom && cp models/latest_manifest.json /airflow/xcom/return.json"
        ],
        name="credit-scoring-retrain-pod",
        do_xcom_push=True,
        is_delete_operator_pod=True,
        get_logs=True,
        env_vars={
            "PYTHONPATH": "/app",
            "S3_BUCKET": Variable.get("s3_bucket", default_var="credit-scoring-mlops-production-bucket"),
            "S3_ACCESS_KEY": "{{ var.value.s3_access_key }}",
            "S3_SECRET_KEY": "{{ var.value.s3_secret_key }}"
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
            "set -e && "
            "kubectl set env deployment/credit-scoring-api "
            "MODEL_VERSION={{ ti.xcom_pull(task_ids='promote_and_register_model')['version'] }} "
            "MODEL_URI={{ ti.xcom_pull(task_ids='promote_and_register_model')['artifact_uri'] }} "
            "MODEL_SHA256={{ ti.xcom_pull(task_ids='promote_and_register_model')['model_sha256'] }} "
            "-n production && "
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
        image="python:3.11-slim",
        cmds=["python", "-c"],
        arguments=[
            "import urllib.request, json; "
            f"data = json.loads(urllib.request.urlopen('{SERVICE_HEALTH_URL}').read().decode()); "
            "expected_ver = '{{ ti.xcom_pull(task_ids=\"promote_and_register_model\")[\"version\"] }}'; "
            "expected_sha = '{{ ti.xcom_pull(task_ids=\"promote_and_register_model\")[\"model_sha256\"] }}'; "
            "assert data['model_version'] == expected_ver, f'Version mismatch: {data}'; "
            "assert data['model_sha256'] == expected_sha, f'SHA256 mismatch: {data}'; "
            "print(f'Verified live API serving promoted release {expected_ver} ({expected_sha[:12]})')"
        ],
        name="credit-scoring-verify-pod",
        is_delete_operator_pod=True,
        get_logs=True,
    )

    detect_drift >> retrain_model >> validate_model >> promote_model >> deploy_api >> verify_endpoint
