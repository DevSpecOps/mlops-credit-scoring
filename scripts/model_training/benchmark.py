import os
import time
import json
import concurrent.futures
import numpy as np
import torch
import onnxruntime as ort
from onnxruntime.quantization import quantize_dynamic, QuantType
from scripts.model_training.train_nn import CreditScoringNN


def measure_latency(fn, iterations: int = 200, warmup: int = 30):
    for _ in range(warmup):
        fn()
    latencies = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        fn()
        latencies.append((time.perf_counter() - t0) * 1000.0)
    return {
        "median_ms": round(float(np.median(latencies)), 4),
        "p95_ms": round(float(np.percentile(latencies, 95)), 4)
    }


def run_benchmarks():
    fp32_path = "models/model.onnx"
    int8_path = "models/model_quantized.onnx"

    quantize_dynamic(
        model_input=fp32_path,
        model_output=int8_path,
        weight_type=QuantType.QInt8
    )

    test_data = np.random.randn(64, 20).astype(np.float32)
    sess_fp32 = ort.InferenceSession(fp32_path, providers=["CPUExecutionProvider"])
    sess_int8 = ort.InferenceSession(int8_path, providers=["CPUExecutionProvider"])

    out_fp32 = sess_fp32.run(None, {"input": test_data})[0]
    out_int8 = sess_int8.run(None, {"input": test_data})[0]
    max_quant_diff = float(np.max(np.abs(out_fp32 - out_int8)))
    np.testing.assert_allclose(out_fp32, out_int8, rtol=5e-2, atol=2e-2)
    print(f"Quantization validation passed: FP32 vs INT8 match within tolerance (max_diff={max_quant_diff:.4f}).")

    torch_model = CreditScoringNN(input_dim=20)
    torch_model.load_state_dict(torch.load("models/credit_nn.pth", map_location="cpu"))
    torch_model.eval()

    device_type = "GPU (CUDA)" if torch.cuda.is_available() else "CPU"
    batch_results = {}

    for bs in (1, 16, 64, 256):
        x_np = np.random.randn(bs, 20).astype(np.float32)
        x_pt = torch.tensor(x_np)

        with torch.no_grad():
            pt_stats = measure_latency(lambda: torch_model(x_pt))
        fp32_stats = measure_latency(lambda: sess_fp32.run(None, {"input": x_np}))
        int8_stats = measure_latency(lambda: sess_int8.run(None, {"input": x_np}))

        batch_results[f"batch_{bs}"] = {
            "pytorch_fp32": pt_stats,
            "onnx_fp32": fp32_stats,
            "onnx_int8": int8_stats
        }

    x_load = np.random.randn(32, 20).astype(np.float32)
    concurrency_results = {}
    for workers in (1, 4, 8):
        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(sess_int8.run, None, {"input": x_load}) for _ in range(200)]
            for f in futures:
                f.result()
        total_sec = time.perf_counter() - t0
        rps = round((200 * 32) / total_sec, 1)
        concurrency_results[f"threads_{workers}"] = {"throughput_samples_per_sec": rps}

    fp32_kb = round(os.path.getsize(fp32_path) / 1024, 2)
    int8_kb = round(os.path.getsize(int8_path) / 1024, 2)

    report = {
        "hardware": device_type,
        "quantization_max_diff": round(max_quant_diff, 5),
        "artifact_size_kb": {"fp32": fp32_kb, "int8": int8_kb},
        "latency_by_batch_size": batch_results,
        "concurrency_load_test": concurrency_results
    }
    with open("models/benchmark_report.json", "w") as f:
        json.dump(report, f, indent=2)

    print(f"Size (FP32): {fp32_kb} KB | Size (INT8): {int8_kb} KB")
    print(f"Batch 64 Median -> PyTorch: {batch_results['batch_64']['pytorch_fp32']['median_ms']} ms | "
          f"ONNX FP32: {batch_results['batch_64']['onnx_fp32']['median_ms']} ms | "
          f"ONNX INT8: {batch_results['batch_64']['onnx_int8']['median_ms']} ms")
    print(
        f"Concurrency Throughput (8 threads): {concurrency_results['threads_8']['throughput_samples_per_sec']} samples/sec")


if __name__ == "__main__":
    run_benchmarks()
