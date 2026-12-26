import os
import time
import json
import platform
import hashlib
import concurrent.futures
from pathlib import Path
from datetime import datetime, timezone
import joblib
import numpy as np
import pandas as pd
import torch
import onnxruntime as ort
from onnxruntime.quantization import quantize_dynamic, QuantType
from sklearn.metrics import roc_auc_score, f1_score, precision_score, recall_score
from scripts.model_training.train_nn import CreditScoringNN


PROVENANCE_FILES = (
    "scripts/model_training/benchmark.py",
    "scripts/model_training/train_nn.py",
    "scripts/data/generate_dataset.py",
    "data/processed/validation.csv",
    "models/credit_nn.pth",
    "models/scaler.pkl",
    "models/model.onnx",
    "models/model_quantized.onnx",
)


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def measure_latency(fn, iterations: int = 200, warmup: int = 30, sync_cuda: bool = False):
    for _ in range(warmup):
        fn()
    if sync_cuda:
        torch.cuda.synchronize()
    latencies = []
    for _ in range(iterations):
        if sync_cuda:
            torch.cuda.synchronize()
        t0 = time.perf_counter()
        fn()
        if sync_cuda:
            torch.cuda.synchronize()
        latencies.append((time.perf_counter() - t0) * 1000.0)
    return {
        "median_ms": round(float(np.median(latencies)), 4),
        "p95_ms": round(float(np.percentile(latencies, 95)), 4)
    }


def run_benchmarks(regenerate_quantized: bool = False):
    """Benchmark current artifacts; optionally rebuild INT8 for a retraining run."""
    fp32_path = "models/model.onnx"
    int8_path = "models/model_quantized.onnx"

    # Hardware benchmark runs preserve the committed INT8 artifact. The DVC
    # retraining stage explicitly requests quantization from the newly exported FP32 model.
    if regenerate_quantized or not os.path.isfile(int8_path):
        quantize_dynamic(
            model_input=fp32_path,
            model_output=int8_path,
            weight_type=QuantType.QInt8
        )

    # Load real hold-out validation set & scaler for honest FP32 vs INT8 evaluation
    val_df = pd.read_csv("data/processed/validation.csv")
    feature_cols = [f"feature_{i}" for i in range(20)]
    scaler = joblib.load("models/scaler.pkl")
    X_val_scaled = scaler.transform(val_df[feature_cols].values).astype(np.float32)
    y_val = val_df["target"].values

    sess_fp32 = ort.InferenceSession(fp32_path, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(int8_path, providers=["CPUExecutionProvider"])

    probs_fp32 = sess_fp32.run(None, {"input": X_val_scaled})[0].flatten()
    probs_int8 = sess_int8.run(None, {"input": X_val_scaled})[0].flatten()

    max_diff = float(np.max(np.abs(probs_fp32 - probs_int8)))
    mean_diff = float(np.mean(np.abs(probs_fp32 - probs_int8)))

    auc_fp32 = round(float(roc_auc_score(y_val, probs_fp32)), 4)
    auc_int8 = round(float(roc_auc_score(y_val, probs_int8)), 4)
    f1_fp32 = round(float(f1_score(y_val, (probs_fp32 >= 0.5).astype(int))), 4)
    f1_int8 = round(float(f1_score(y_val, (probs_int8 >= 0.5).astype(int))), 4)
    prec_fp32 = round(float(precision_score(y_val, (probs_fp32 >= 0.5).astype(int))), 4)
    prec_int8 = round(float(precision_score(y_val, (probs_int8 >= 0.5).astype(int))), 4)
    rec_fp32 = round(float(recall_score(y_val, (probs_fp32 >= 0.5).astype(int))), 4)
    rec_int8 = round(float(recall_score(y_val, (probs_int8 >= 0.5).astype(int))), 4)

    assert abs(auc_fp32 - auc_int8) <= 0.015, f"INT8 ROC-AUC degradation too high: {auc_fp32} vs {auc_int8}"
    print(
        f"Quantization validation passed: FP32 AUC={auc_fp32} vs INT8 AUC={auc_int8} (mean_diff={mean_diff:.4f}, max_diff={max_diff:.4f})")

    # Measure PyTorch CPU and CUDA independently; ONNX comparisons stay on CPU.
    has_cuda = torch.cuda.is_available()
    torch_model_cpu = CreditScoringNN(input_dim=20).to(torch.device("cpu"))
    torch_model_cpu.load_state_dict(torch.load("models/credit_nn.pth", map_location="cpu"))
    torch_model_cpu.eval()
    torch_model_cuda = None
    if has_cuda:
        torch_model_cuda = CreditScoringNN(input_dim=20).to(torch.device("cuda"))
        torch_model_cuda.load_state_dict(torch.load("models/credit_nn.pth", map_location="cuda"))
        torch_model_cuda.eval()

    rng = np.random.default_rng(42)
    batch_results = {}
    for bs in (1, 16, 64, 256):
        idx = rng.choice(len(X_val_scaled), size=bs, replace=True)
        x_np = X_val_scaled[idx]
        x_pt_cpu = torch.tensor(x_np, dtype=torch.float32, device="cpu")
        with torch.no_grad():
            pytorch_cpu_stats = measure_latency(lambda: torch_model_cpu(x_pt_cpu))
        pytorch_cuda_stats = None
        if has_cuda:
            x_pt_cuda = torch.tensor(x_np, dtype=torch.float32, device="cuda")
            with torch.no_grad():
                pytorch_cuda_stats = measure_latency(
                    lambda: torch_model_cuda(x_pt_cuda), sync_cuda=True
                )
        fp32_stats = measure_latency(lambda: sess_fp32.run(None, {"input": x_np}))
        int8_stats = measure_latency(lambda: sess_int8.run(None, {"input": x_np}))
        batch_results[f"batch_{bs}"] = {
            "pytorch_cpu": pytorch_cpu_stats,
            "pytorch_cuda": pytorch_cuda_stats,
            "pytorch_cuda_status": "measured" if has_cuda else "skipped (no CUDA GPU)",
            "onnx_fp32_cpu": fp32_stats,
            "onnx_int8_cpu": int8_stats,
        }
    # Concurrency load test (batch=32, 200 requests)
    x_load = X_val_scaled[:32]
    concurrency_results = {}
    for workers in (1, 4, 8):
        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(sess_int8.run, None, {"input": x_load}) for _ in range(200)]
            for f in futures:
                f.result()
        total_sec = time.perf_counter() - t0
        concurrency_results[f"threads_{workers}"] = {
            "requests": 200,
            "batch_size": 32,
            "total_time_sec": round(total_sec, 4),
            "throughput_samples_per_sec": round((200 * 32) / total_sec, 1)
        }

    fp32_kb = round(os.path.getsize(fp32_path) / 1024, 2)
    int8_kb = round(os.path.getsize(int8_path) / 1024, 2)

    missing_provenance_files = [path for path in PROVENANCE_FILES if not Path(path).is_file()]
    if missing_provenance_files:
        raise FileNotFoundError(
            "Benchmark provenance inputs are missing: " + ", ".join(missing_provenance_files)
        )

    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.getenv("GIT_COMMIT", "local-dev"),
        "git_worktree_dirty": os.getenv("GIT_WORKTREE_DIRTY", "").strip().lower() in {"1", "true", "yes"},
        "provenance": {
            "benchmark_harness": "scripts/model_training/benchmark.py",
            "generated_inputs": {
                "dataset_generator": "scripts/data/generate_dataset.py",
                "dataset_seed": 42,
                "dataset_shape": {"samples": 2000, "features": 20},
                "model_checkpoint": "models/credit_nn.pth",
                "model_checkpoint_versioned": True,
            },
            "sha256": {path: _sha256_file(path) for path in PROVENANCE_FILES},
        },
        "environment": {
            "cpu": platform.processor() or platform.machine(),
            "gpu": torch.cuda.get_device_name(0) if has_cuda else "skipped (CPU-only environment)",
            "cuda_available": bool(has_cuda),
            "cuda_runtime_version": torch.version.cuda if has_cuda else None,
            "python_version": platform.python_version(),
            "torch_version": torch.__version__,
            "onnxruntime_version": ort.__version__,
            "onnx_gpu_provider_available": "CUDAExecutionProvider" in ort.get_available_providers()
        },
        "benchmark_settings": {"warmup": 30, "iterations": 200, "batch_sizes": [1, 16, 64, 256]},
        "quantization_quality_comparison": {
            "mean_abs_diff": round(mean_diff, 5),
            "max_abs_diff": round(max_diff, 5),
            "fp32": {"roc_auc": auc_fp32, "f1": f1_fp32, "precision": prec_fp32, "recall": rec_fp32},
            "int8": {"roc_auc": auc_int8, "f1": f1_int8, "precision": prec_int8, "recall": rec_int8}
        },
        "onnx_execution_providers": {"fp32": sess_fp32.get_providers(), "int8": sess_int8.get_providers()},
        "artifact_size_kb": {"fp32": fp32_kb, "int8": int8_kb},
        "latency_by_batch_size": batch_results,
        "concurrency_load_test": concurrency_results
    }
    with open("models/benchmark_report.json", "w") as f:
        json.dump(report, f, indent=2)

    print(f"Size (FP32): {fp32_kb} KB | Size (INT8): {int8_kb} KB")
    print(f"Batch 64 Median -> PyTorch: {batch_results['batch_64']['pytorch_cuda' if has_cuda else 'pytorch_cpu']['median_ms']} ms | "
          f"ONNX FP32: {batch_results['batch_64']['onnx_fp32_cpu']['median_ms']} ms | "
          f"ONNX INT8: {batch_results['batch_64']['onnx_int8_cpu']['median_ms']} ms")


if __name__ == "__main__":
    run_benchmarks()
