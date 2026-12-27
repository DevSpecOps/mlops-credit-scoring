from datetime import datetime, timedelta
import os
from urllib.parse import urlparse

from airflow.sdk import DAG
from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator
from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator
from kubernetes.client import models as k8s

from scripts.orchestration.dag_tasks import (
    check_drift_callable,
    validate_and_compare_callable,
    promote_model_callable,
)


INTEGRATION_TEST_MODE = os.getenv("MLOPS_AIRFLOW_INTEGRATION_TEST_MODE", "false").strip().lower() == "true"
DAG_SCHEDULE = None if INTEGRATION_TEST_MODE else timedelta(weeks=1)
MLOPS_ENVIRONMENT = os.getenv("MLOPS_ENVIRONMENT", "production").strip().lower()
KUBERNETES_NAMESPACE = os.getenv("MLOPS_KUBERNETES_NAMESPACE", "production").strip()
API_DEPLOYMENT_NAME = os.getenv("MLOPS_API_DEPLOYMENT_NAME", "credit-scoring-api").strip()
API_CONFIGMAP_NAME = os.getenv("MLOPS_API_CONFIGMAP_NAME", "scoring-api-config").strip()
API_SERVICE_NAME = os.getenv("MLOPS_API_SERVICE_NAME", "credit-scoring-service").strip()

if INTEGRATION_TEST_MODE:
    if MLOPS_ENVIRONMENT != "local":
        raise RuntimeError("Airflow integration-test mode requires MLOPS_ENVIRONMENT=local")
    if KUBERNETES_NAMESPACE != "mlops-airflow-test":
        raise RuntimeError("Airflow integration-test mode is pinned to namespace mlops-airflow-test")
    if os.getenv("MLOPS_INTEGRATION_TEST_FORCE_DRIFT", "false").strip().lower() != "true":
        raise RuntimeError("Airflow integration-test mode requires the explicit synthetic drift trigger")
    endpoint = urlparse(os.getenv("S3_ENDPOINT_URL", ""))
    expected_endpoint_host = f"seaweedfs.{KUBERNETES_NAMESPACE}.svc.cluster.local"
    if endpoint.scheme != "http" or endpoint.hostname != expected_endpoint_host or endpoint.port != 8333:
        raise RuntimeError("Airflow integration-test mode requires its namespace-local SeaweedFS S3 endpoint")
    bucket = os.getenv("S3_BUCKET", "")
    if not bucket.startswith("credit-scoring-airflow-integration-"):
        raise RuntimeError("Airflow integration-test mode requires a run-specific integration-only S3 bucket")
    if API_DEPLOYMENT_NAME != "credit-scoring-api":
        raise RuntimeError("Airflow integration-test mode may deploy only credit-scoring-api")
    if API_CONFIGMAP_NAME != "scoring-api-config":
        raise RuntimeError("Airflow integration-test mode may update only scoring-api-config")
    if API_SERVICE_NAME != "credit-scoring-service":
        raise RuntimeError("Airflow integration-test mode may verify only credit-scoring-service")
else:
    if MLOPS_ENVIRONMENT != "production" or KUBERNETES_NAMESPACE != "production":
        raise RuntimeError(
            "A non-production Airflow environment or Kubernetes namespace requires the explicit isolated integration profile"
        )

# Production defaults preserve the existing deployment contract. The local
# integration profile overrides these values only in its dedicated namespace.
TRAINER_IMAGE = os.getenv("MLOPS_TRAINER_IMAGE") or (
    "ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-trainer:"
    "{{ var.value.trainer_image_tag }}"
)
DEPLOY_IMAGE = os.getenv("MLOPS_DEPLOY_IMAGE") or (
    "credit-scoring-airflow:integration"
    if INTEGRATION_TEST_MODE
    else "ghcr.io/devspecops/mlops-credit-scoring/credit-scoring-airflow:{{ var.value.trainer_image_tag }}"
)
SERVICE_HEALTH_URL = os.getenv(
    "MLOPS_SERVICE_HEALTH_URL",
    f"http://{API_SERVICE_NAME}.{KUBERNETES_NAMESPACE}.svc.cluster.local/health",
)

STORAGE_ENV = {
    "S3_BUCKET": os.getenv("S3_BUCKET", "{{ var.value.get('s3_bucket', 'credit-scoring-mlops-production-bucket') }}"),
    "AWS_DEFAULT_REGION": os.getenv("AWS_DEFAULT_REGION", "{{ var.value.get('s3_region', 'ru-central1') }}"),
    "S3_ENDPOINT_URL": os.getenv(
        "S3_ENDPOINT_URL", "{{ var.value.get('s3_endpoint_url', 'https://storage.yandexcloud.net') }}"
    ),
    "AWS_ENDPOINT_URL": os.getenv(
        "S3_ENDPOINT_URL", "{{ var.value.get('s3_endpoint_url', 'https://storage.yandexcloud.net') }}"
    ),
    "S3_STORAGE_MODE": "s3",
    "MLOPS_ENVIRONMENT": MLOPS_ENVIRONMENT,
    "MLOPS_AIRFLOW_INTEGRATION_TEST_MODE": str(INTEGRATION_TEST_MODE).lower(),
}

TRAINER_STORAGE_SETUP = ""
if INTEGRATION_TEST_MODE:
    TRAINER_STORAGE_SETUP = (
        'dvc remote modify yandex-s3 url "s3://${S3_BUCKET}/dvc-store"; '
        'dvc remote modify yandex-s3 endpointurl "${S3_ENDPOINT_URL}"; '
        'dvc remote modify yandex-s3 use_ssl false; '
    )

TRAINER_WORKSPACE_VOLUME = k8s.V1Volume(
    name="trainer-workspace",
    empty_dir=k8s.V1EmptyDirVolumeSource(size_limit="4Gi"),
)
TRAINER_TMP_VOLUME = k8s.V1Volume(
    name="trainer-tmp",
    empty_dir=k8s.V1EmptyDirVolumeSource(size_limit="1Gi"),
)
TRAINER_HOME_VOLUME = k8s.V1Volume(
    name="trainer-home",
    empty_dir=k8s.V1EmptyDirVolumeSource(size_limit="128Mi"),
)
TRAINER_VOLUME_MOUNTS = [
    k8s.V1VolumeMount(name="trainer-workspace", mount_path="/workspace"),
    k8s.V1VolumeMount(name="trainer-tmp", mount_path="/tmp"),
    k8s.V1VolumeMount(name="trainer-tmp", mount_path="/var/tmp"),
    k8s.V1VolumeMount(name="trainer-home", mount_path="/home/app"),
]
TRAINER_POD_SECURITY_CONTEXT = k8s.V1PodSecurityContext(
    run_as_non_root=True,
    run_as_user=10001,
    run_as_group=10001,
    fs_group=10001,
    seccomp_profile=k8s.V1SeccompProfile(type="RuntimeDefault"),
)
TRAINER_CONTAINER_SECURITY_CONTEXT = k8s.V1SecurityContext(
    allow_privilege_escalation=False,
    read_only_root_filesystem=True,
    run_as_non_root=True,
    run_as_user=10001,
    run_as_group=10001,
    capabilities=k8s.V1Capabilities(drop=["ALL"]),
)

TRAINER_COMMAND = (
    "set -eu; "
    # Copy the immutable image source into the writable Pod workspace in the
    # main KPO container. Provider 12 does not template nested initContainers,
    # so the image tag must come from the templated top-level `image` field.
    "cp -Rf /app/. /workspace/; "
    "test -s /workspace/dvc.yaml; test -s /workspace/.dvc/config; "
    "cd /workspace; "
    "git config --global --add safe.directory /workspace; "
    ": \"${S3_ACCESS_KEY:?scoring-s3-credentials/S3_ACCESS_KEY is required}\"; "
    ": \"${S3_SECRET_KEY:?scoring-s3-credentials/S3_SECRET_KEY is required}\"; "
    "export AWS_ACCESS_KEY_ID=\"$S3_ACCESS_KEY\"; "
    "export AWS_SECRET_ACCESS_KEY=\"$S3_SECRET_KEY\"; "
    + TRAINER_STORAGE_SETUP
    + "dvc repro --force; "
    "git add dvc.lock; "
    "if ! git diff --cached --quiet; then "
    "git -c user.name='MLOps Trainer' -c user.email='trainer-image@localhost.invalid' "
    "commit -m 'Record DVC pipeline lock'; fi; "
    "dvc push; "
    "python scripts/orchestration/publish_dvc_state.py; "
    "test -s models/latest_manifest.json"
)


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
    schedule=DAG_SCHEDULE,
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
        namespace=KUBERNETES_NAMESPACE,
        image=TRAINER_IMAGE,
        image_pull_policy="IfNotPresent",
        in_cluster=True,
        cmds=["sh", "-c"],
        arguments=[TRAINER_COMMAND],
        name="credit-scoring-retrain-pod",
        service_account_name="airflow-trainer",
        container_resources=k8s.V1ResourceRequirements(
            requests={"cpu": "1", "memory": "2Gi"},
            limits={"cpu": "3", "memory": "5Gi"},
        ),
        security_context=TRAINER_POD_SECURITY_CONTEXT,
        container_security_context=TRAINER_CONTAINER_SECURITY_CONTEXT,
        volumes=[TRAINER_WORKSPACE_VOLUME, TRAINER_TMP_VOLUME, TRAINER_HOME_VOLUME],
        volume_mounts=TRAINER_VOLUME_MOUNTS,
        do_xcom_push=False,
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
            "PYTHONPATH": "/opt/python:/workspace",
            "GIT_COMMIT": os.getenv("GIT_COMMIT", "{{ var.value.trainer_image_tag }}"),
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
        namespace=KUBERNETES_NAMESPACE,
        image=DEPLOY_IMAGE,
        image_pull_policy="IfNotPresent",
        in_cluster=True,
        cmds=["python", "-m", "scripts.orchestration.deploy_api_from_kubernetes"],
        arguments=[],
        name="credit-scoring-deploy-pod",
        service_account_name="airflow-deployer",
        container_resources=k8s.V1ResourceRequirements(
            requests={"cpu": "100m", "memory": "128Mi"},
            limits={"cpu": "500m", "memory": "512Mi"},
        ),
        security_context=k8s.V1PodSecurityContext(
            run_as_non_root=True,
            run_as_user=50000,
            run_as_group=0,
            seccomp_profile=k8s.V1SeccompProfile(type="RuntimeDefault"),
        ),
        container_security_context=k8s.V1SecurityContext(
            allow_privilege_escalation=False,
            read_only_root_filesystem=True,
            run_as_non_root=True,
            run_as_user=50000,
            run_as_group=0,
            capabilities=k8s.V1Capabilities(drop=["ALL"]),
        ),
        volumes=[k8s.V1Volume(name="deploy-tmp", empty_dir=k8s.V1EmptyDirVolumeSource(size_limit="64Mi"))],
        volume_mounts=[k8s.V1VolumeMount(name="deploy-tmp", mount_path="/tmp")],
        env_vars={
            "HOME": "/tmp",
            "MLOPS_KUBERNETES_NAMESPACE": KUBERNETES_NAMESPACE,
            "MLOPS_API_CONFIGMAP_NAME": API_CONFIGMAP_NAME,
            "MLOPS_API_DEPLOYMENT_NAME": API_DEPLOYMENT_NAME,
            "MLOPS_DEPLOY_ROLLOUT_TIMEOUT_SECONDS": "180",
            "MODEL_VERSION": "{{ ti.xcom_pull(task_ids='promote_and_register_model')['version'] }}",
            "MODEL_URI": "{{ ti.xcom_pull(task_ids='promote_and_register_model')['artifact_uri'] }}",
            "MODEL_SHA256": "{{ ti.xcom_pull(task_ids='promote_and_register_model')['model_sha256'] }}",
        },
        do_xcom_push=False,
        is_delete_operator_pod=True,
        get_logs=True,
        startup_timeout_seconds=180,
    )

    verify_endpoint = KubernetesPodOperator(
        task_id="verify_production_endpoint",
        namespace=KUBERNETES_NAMESPACE,
        image=TRAINER_IMAGE,
        image_pull_policy="IfNotPresent",
        in_cluster=True,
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
        container_resources=k8s.V1ResourceRequirements(
            requests={"cpu": "100m", "memory": "128Mi"},
            limits={"cpu": "500m", "memory": "512Mi"},
        ),
        security_context=TRAINER_POD_SECURITY_CONTEXT,
        container_security_context=TRAINER_CONTAINER_SECURITY_CONTEXT,
        volumes=[TRAINER_TMP_VOLUME, TRAINER_HOME_VOLUME],
        volume_mounts=[
            k8s.V1VolumeMount(name="trainer-tmp", mount_path="/tmp"),
            k8s.V1VolumeMount(name="trainer-home", mount_path="/home/app"),
        ],
        is_delete_operator_pod=True,
        get_logs=True,
        startup_timeout_seconds=180,
    )

    detect_drift >> retrain_model >> validate_model >> promote_model >> deploy_api >> verify_endpoint
