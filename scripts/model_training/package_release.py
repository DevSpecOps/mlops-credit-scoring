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


def upload_release_to_storage(release_dir: str, bucket: str, prefix: str) -> None:
    """Upload an immutable release to S3; allow a local mirror only outside production."""
    endpoint_url = os.getenv("S3_ENDPOINT_URL", "https://storage.yandexcloud.net")
    region = os.getenv("AWS_DEFAULT_REGION", "ru-central1")
    access_key = os.getenv("S3_ACCESS_KEY") or os.getenv("AWS_ACCESS_KEY_ID")
    secret_key = os.getenv("S3_SECRET_KEY") or os.getenv("AWS_SECRET_ACCESS_KEY")
    storage_mode = os.getenv("S3_STORAGE_MODE", "auto").strip().lower()
    is_production = os.getenv("MLOPS_ENVIRONMENT", "local").strip().lower() == "production"

    files = ("model.onnx", "model_quantized.onnx", "scaler.pkl", "metrics.json", "manifest.json")
    missing = [name for name in files if not os.path.isfile(os.path.join(release_dir, name))]
    if missing:
        raise FileNotFoundError(f"Release package is incomplete: {', '.join(missing)}")

    if access_key and secret_key:
        import boto3

        s3 = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
        )
        for filename in files:
            s3.upload_file(
                os.path.join(release_dir, filename),
                bucket,
                f"{prefix.rstrip('/')}/{filename}",
            )
        print(f"Uploaded release artifacts to s3://{bucket}/{prefix.rstrip('/')}")
        return

    if storage_mode == "s3" or is_production or storage_mode not in {"auto", "local", "mirror"}:
        raise RuntimeError(
            "S3 release upload is required but credentials are missing. "
            "Set S3_ACCESS_KEY/S3_SECRET_KEY (or AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY)."
        )

    mirror_dir = os.path.join("s3_local_mirror", bucket, prefix)
    os.makedirs(mirror_dir, exist_ok=True)
    for filename in files:
        shutil.copy2(os.path.join(release_dir, filename), os.path.join(mirror_dir, filename))
    print(f"Mirrored release artifacts locally: {mirror_dir}")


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
    metrics_src = "models/metrics.json"
    metrics_dst = os.path.join(release_dir, "metrics.json")
    # DVC may clean undeclared intermediate files between stages. Re-materialize
    # the declared train-stage metrics output into the immutable release package.
    shutil.copy2(metrics_src, metrics_dst)

    with open(metrics_src, encoding="utf-8") as f:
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
        "git_commit": os.getenv("GIT_COMMIT", "local-dev"),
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
