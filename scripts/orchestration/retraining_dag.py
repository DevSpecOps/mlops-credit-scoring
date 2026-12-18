from datetime import datetime, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator
from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from kubernetes.client import models as k8s

from scripts.orchestration.dag_tasks import (
    check_drift_callable,
    validate_and_compare_callable,
    promote_model_callable,
)

# KPO.image is templated by Airflow. The value must be set to the full 40-char
# Git SHA of a Trainer image already published to GHCR.
TRAINER_IMAGE = (
    "ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-trainer:"
    "{{ var.value.trainer_image_tag }}"
)
SERVICE_HEALTH_URL = "http://credit-scoring-service.production.svc.cluster.local/health"

STORAGE_ENV = {
    "S3_BUCKET": "{{ var.value.get('s3_bucket', 'credit-scoring-mlops-production-bucket') }}",
    "AWS_DEFAULT_REGION": "{{ var.value.get('s3_region', 'ru-central1') }}",
    "S3_ENDPOINT_URL": "{{ var.value.get('s3_endpoint_url', 'https://storage.yandexcloud.net') }}",
    "AWS_ENDPOINT_URL": "{{ var.value.get('s3_endpoint_url', 'https://storage.yandexcloud.net') }}",
    "S3_STORAGE_MODE": "s3",
    "MLOPS_ENVIRONMENT": "production",
}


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
    description=(
        "Closed-loop MLOps retraining: drift detection -> DVC retraining -> "
        "S3 validation -> Champion promotion -> Kubernetes rollout -> verification"
    ),
    schedule=timedelta(weeks=1),
    catchup=False,
    max_active_runs=1,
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
        image_pull_policy="IfNotPresent",
        cmds=["sh", "-c"],
        arguments=[
            "set -eu; "
            ": \"${S3_ACCESS_KEY:?scoring-s3-credentials/S3_ACCESS_KEY is required}\"; "
            ": \"${S3_SECRET_KEY:?scoring-s3-credentials/S3_SECRET_KEY is required}\"; "
            "export AWS_ACCESS_KEY_ID=\"$S3_ACCESS_KEY\"; "
            "export AWS_SECRET_ACCESS_KEY=\"$S3_SECRET_KEY\"; "
            "dvc repro --force; "
            "git add dvc.lock; "
            "if ! git diff --cached --quiet; then "
            "git -c user.name='MLOps Trainer' -c user.email='trainer-image@localhost.invalid' "
            "commit -m 'Record DVC pipeline lock'; fi; "
            "dvc push; "
            "python scripts/orchestration/publish_dvc_state.py; "
            "test -s models/latest_manifest.json; "
            "mkdir -p /airflow/xcom; "
            "cp models/latest_manifest.json /airflow/xcom/return.json",
        ],
        name="credit-scoring-retrain-pod",
        service_account_name="airflow-trainer",
        do_xcom_push=True,
        is_delete_operator_pod=True,
        get_logs=True,
        startup_timeout_seconds=300,
        env_from=[
            k8s.V1EnvFromSource(
                secret_ref=k8s.V1SecretEnvSource(
                    name="scoring-s3-credentials", optional=False
                )
            )
        ],
        env_vars={
            **STORAGE_ENV,
            "PYTHONPATH": "/app",
            "GIT_COMMIT": "{{ var.value.trainer_image_tag }}",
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
        image="alpine/kubectl:1.35.3",
        image_pull_policy="IfNotPresent",
        cmds=["sh", "-c"],
        arguments=[
            "set -eu; "
            "kubectl patch configmap scoring-api-config -n production --type merge "
            "-p \"{\\\"data\\\":{\\\"MODEL_VERSION\\\":\\\"{{ ti.xcom_pull(task_ids='promote_and_register_model')['version'] }}\\\","
            "\\\"MODEL_URI\\\":\\\"{{ ti.xcom_pull(task_ids='promote_and_register_model')['artifact_uri'] }}\\\","
            "\\\"MODEL_SHA256\\\":\\\"{{ ti.xcom_pull(task_ids='promote_and_register_model')['model_sha256'] }}\\\"}}\"; "
            "kubectl rollout restart deployment/credit-scoring-api -n production; "
            "kubectl rollout status deployment/credit-scoring-api -n production --timeout=180s",
        ],
        name="credit-scoring-deploy-pod",
        service_account_name="airflow-deployer",
        is_delete_operator_pod=True,
        get_logs=True,
        startup_timeout_seconds=180,
    )

    verify_endpoint = KubernetesPodOperator(
        task_id="verify_production_endpoint",
        namespace="production",
        image=TRAINER_IMAGE,
        image_pull_policy="IfNotPresent",
        cmds=["python", "-c"],
        arguments=[
            "import json, urllib.request; "
            f"url = '{SERVICE_HEALTH_URL}'; "
            "data = json.loads(urllib.request.urlopen(url, timeout=20).read().decode()); "
            "expected_ver = '{{ ti.xcom_pull(task_ids=\"promote_and_register_model\")[\"version\"] }}'; "
            "expected_sha = '{{ ti.xcom_pull(task_ids=\"promote_and_register_model\")[\"model_sha256\"] }}'; "
            "assert data['model_version'] == expected_ver, f'Version mismatch: {data}'; "
            "assert data['model_sha256'] == expected_sha, f'SHA256 mismatch: {data}'; "
            "print(f'Verified live API serving {expected_ver} ({expected_sha[:12]})')",
        ],
        name="credit-scoring-verify-pod",
        service_account_name="airflow-verifier",
        is_delete_operator_pod=True,
        get_logs=True,
        startup_timeout_seconds=180,
    )

    detect_drift >> retrain_model >> validate_model >> promote_model >> deploy_api >> verify_endpoint
