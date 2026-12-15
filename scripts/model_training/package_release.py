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


def upload_release_to_storage(release_dir: str, bucket: str, prefix: str):
    """Uploads versioned release files to S3-compatible storage (Yandex Object Storage / MinIO) or local S3 mirror."""
    endpoint_url = os.getenv("S3_ENDPOINT_URL", "https://storage.yandexcloud.net")
    access_key = os.getenv("S3_ACCESS_KEY")
    secret_key = os.getenv("S3_SECRET_KEY")

    files = ("model.onnx", "model_quantized.onnx", "scaler.pkl", "metrics.json", "manifest.json")

    if access_key and secret_key:
        import boto3
        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
        for fname in files:
            local_file = os.path.join(release_dir, fname)
            if os.path.exists(local_file):
                s3.upload_file(local_file, bucket, f"{prefix.rstrip('/')}/{fname}")
        print(f"Uploaded all release artifacts to s3://{bucket}/{prefix}")
    else:
        # Local S3-compatible object store mirror for offline/CI execution without cloud keys
        mirror_dir = os.path.join("s3_local_mirror", bucket, prefix)
        os.makedirs(mirror_dir, exist_ok=True)
        for fname in files:
            local_file = os.path.join(release_dir, fname)
            if os.path.exists(local_file):
                shutil.copy2(local_file, os.path.join(mirror_dir, fname))
        print(f"Mirrored release artifacts to local object store: {mirror_dir}")


def build_release_manifest() -> dict:
    with open("models/.current_build_version", encoding="utf-8") as f:
        version = f.read().strip()

    release_dir = os.path.join("models", "releases", version)
    os.makedirs(release_dir, exist_ok=True)

    fp32_dst = os.path.join(release_dir, "model.onnx")
    int8_dst = os.path.join(release_dir, "model_quantized.onnx")
    scaler_dst = os.path.join(release_dir, "scaler.pkl")

    shutil.copy2("models/model.onnx", fp32_dst)
    shutil.copy2("models/model_quantized.onnx", int8_dst)
    shutil.copy2("models/scaler.pkl", scaler_dst)

    with open("models/metrics.json", encoding="utf-8") as f:
        metrics = json.load(f)

    bucket = os.getenv("S3_BUCKET", "credit-scoring-mlops-production-bucket")
    prefix = f"models/releases/{version}"
    artifact_uri = f"s3://{bucket}/{prefix}/"
    manifest_uri = f"{artifact_uri}manifest.json"

    manifest = {
        "model_version": version,
        "artifact_uri": artifact_uri,
        "manifest_uri": manifest_uri,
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
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    with open("models/latest_manifest.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    upload_release_to_storage(release_dir, bucket, prefix)
    return manifest


if __name__ == "__main__":
    build_release_manifest()
