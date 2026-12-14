import os
import json
import shutil
import hashlib
from datetime import datetime, timezone


def compute_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def build_release_manifest():
    with open("models/.current_build_version") as f:
        version = f.read().strip()

    release_dir = os.path.join("models", "releases", version)
    os.makedirs(release_dir, exist_ok=True)

    fp32_dst = os.path.join(release_dir, "model.onnx")
    int8_dst = os.path.join(release_dir, "model_quantized.onnx")
    scaler_dst = os.path.join(release_dir, "scaler.pkl")

    shutil.copy2("models/model.onnx", fp32_dst)
    shutil.copy2("models/model_quantized.onnx", int8_dst)
    shutil.copy2("models/scaler.pkl", scaler_dst)

    with open("models/metrics.json") as f:
        metrics = json.load(f)

    bucket = os.getenv("S3_BUCKET", "credit-scoring-mlops-production-bucket")
    artifact_uri = f"s3://{bucket}/models/releases/{version}/"

    manifest = {
        "model_version": version,
        "artifact_uri": artifact_uri,
        "model_sha256": compute_sha256(int8_dst),
        "fp32_model_sha256": compute_sha256(fp32_dst),
        "scaler_sha256": compute_sha256(scaler_dst),
        "dataset_version": compute_sha256("data/processed/reference.csv")[:12],
        "roc_auc": metrics["roc_auc"],
        "f1_score": metrics["f1_score"],
        "recall": metrics["recall"],
        "precision": metrics["precision"],
        "brier_score": metrics["brier_score"],
        "feature_count": 20,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.getenv("GIT_COMMIT", "local-dev")
    }

    manifest_path = os.path.join(release_dir, "manifest.json")
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
    with open("models/latest_manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)

    print(f"Release manifest created at {manifest_path}: {json.dumps(manifest)}")
    return manifest


if __name__ == "__main__":
    build_release_manifest()
