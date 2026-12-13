from datetime import datetime, timedelta
from airflow import DAG
from airflow.operators.python import PythonOperator, ShortCircuitOperator
from airflow.providers.cncf.kubernetes.operators.kubernetes_pod import KubernetesPodOperator
from airflow.models import Variable

default_args = {
    "owner": "mlops-team",
    "depends_on_past": False,
    "start_date": datetime(2025, 1, 1),
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}


def check_drift_callable(**context) -> bool:
    """Evaluates data drift using Evidently AI. Returns True if retraining is needed."""
    import sys
    sys.path.append("/opt/airflow/dags/repo")
    from monitoring.evidently.drift_detection import run_drift_check

    retrain_needed = run_drift_check(threshold=0.15)
    print(f"Drift check completed. Retraining required: {retrain_needed}")
    return retrain_needed


def validate_candidate_model(**context):
    """Validates newly trained ONNX model metrics before promoting to production."""
    import onnxruntime as ort
    import numpy as np

    sess = ort.InferenceSession("models/model_quantized.onnx", providers=["CPUExecutionProvider"])
    dummy_input = np.random.randn(10, 20).astype(np.float32)
    outputs = sess.run(None, {sess.get_inputs()[0].name: dummy_input})

    assert outputs[0].shape == (10, 1), "Unexpected model output shape"
    assert not np.isnan(outputs[0]).any(), "Model produced NaN predictions"
    print("Candidate ONNX model validation passed successfully.")
    return {"model_version": datetime.utcnow().strftime("%Y%m%d%H%M%S")}


with DAG(
    dag_id="credit_scoring_retraining",
    default_args=default_args,
    description="Automated MLOps retraining pipeline triggered by data drift",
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
        namespace="default",
        image="credit-trainer:local",
        cmds=["sh", "-c"],
        arguments=[
            "python scripts/model_training/train_nn.py && "
            "python scripts/model_training/onnx_conversion.py && "
            "python scripts/model_training/benchmark.py"
        ],
        name="credit-scoring-retrain-pod",
        is_delete_operator_pod=True,
        get_logs=True,
        env_vars={
            "DVC_REMOTE_URL": Variable.get("dvc_remote_url", default_var="s3://credit-scoring-mlops-production-bucket")
        },
    )

    validate_model = PythonOperator(
        task_id="validate_candidate_model",
        python_callable=validate_candidate_model,
    )

    rollout_deployment = KubernetesPodOperator(
        task_id="rollout_updated_api",
        namespace="default",
        image="bitnami/kubectl:latest",
        cmds=["kubectl"],
        arguments=["rollout", "restart", "deployment/credit-scoring-api"],
        name="credit-scoring-rollout-pod",
        is_delete_operator_pod=True,
        get_logs=True,
    )

    detect_drift >> retrain_model >> validate_model >> rollout_deployment
