import json
from monitoring.evidently.drift_detection import run_drift_check
from scripts.model_training.registry_manager import (
    evaluate_onnx_on_validation,
    promote_candidate
)


def check_drift_callable(**context) -> bool:
    """Evaluates Data Drift, Concept Drift & Performance Decay via Evidently AI."""
    retrain_needed = run_drift_check(threshold=0.35, cooldown_hours=24, inject_drift=False)
    print(f"Drift & Decay check completed. Retraining triggered: {retrain_needed}")
    return retrain_needed


def validate_and_compare_callable(**context) -> dict:
    """Reads release manifest (or XCom URI), verifies SHA256, and evaluates Candidate on validation set."""
    with open("models/latest_manifest.json", encoding="utf-8") as f:
        manifest = json.load(f)

    version = manifest["model_version"]
    release_dir = f"models/releases/{version}"
    model_path = f"{release_dir}/model_quantized.onnx"
    scaler_path = f"{release_dir}/scaler.pkl"

    eval_metrics = evaluate_onnx_on_validation(
        model_path=model_path,
        scaler_path=scaler_path,
        expected_sha256=manifest["model_sha256"]
    )

    candidate_payload = {
        "version": version,
        "artifact_uri": manifest["artifact_uri"],
        "model_path": model_path,
        "scaler_path": scaler_path,
        "sha256": eval_metrics["sha256"],
        "roc_auc": eval_metrics["roc_auc"],
        "f1_score": eval_metrics["f1_score"],
        "precision": eval_metrics["precision"],
        "recall": eval_metrics["recall"],
        "brier_score": eval_metrics["brier_score"]
    }
    print(f"Candidate validated on hold-out set: {json.dumps(candidate_payload)}")
    return candidate_payload


def promote_model_callable(**context) -> str:
    """Promotes Candidate to Champion only if quality & regression gates succeed."""
    ti = context["ti"]
    candidate_payload = ti.xcom_pull(task_ids="validate_candidate_model")
    result = promote_candidate(candidate_payload, reason="Airflow automated drift retraining")

    if not result["promoted"]:
        raise RuntimeError(f"Model promotion blocked by quality gate: {result['message']}")

    champ = result["active_champion"]
    print(f"Model promoted to Champion: {champ['version']} (ROC-AUC={champ['roc_auc']}, SHA256={champ['sha256'][:12]})")
    return champ["version"]
