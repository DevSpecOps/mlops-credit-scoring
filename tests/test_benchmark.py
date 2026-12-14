import json
import torch
from scripts.model_training.benchmark import run_benchmarks


def test_benchmark_report_completeness_and_honest_gpu():
    run_benchmarks()
    with open("models/benchmark_report.json", encoding="utf-8") as f:
        report = json.load(f)

    assert "environment" in report
    assert "benchmark_settings" in report
    assert "quantization_quality_comparison" in report
    assert "latency_by_batch_size" in report
    assert "concurrency_load_test" in report

    if not torch.cuda.is_available():
        assert "skipped" in report["environment"]["gpu"].lower()
        assert report["environment"]["onnx_gpu_provider_available"] is False

    for bs in ("batch_1", "batch_16", "batch_64", "batch_256"):
        assert "median_ms" in report["latency_by_batch_size"][bs]["onnx_int8_cpu"]
        assert "p95_ms" in report["latency_by_batch_size"][bs]["onnx_int8_cpu"]
