import hashlib
import json
import re
from pathlib import Path


def test_committed_cpu_benchmark_evidence_is_real_and_complete():
    project_root = Path(__file__).resolve().parents[1]
    # Runtime benchmark reports are mutable and may be rewritten by earlier tests.
    # Validate the immutable, committed CPU evidence snapshot instead.
    report_path = project_root / "docs" / "benchmarks" / "cpu-benchmark.json"
    assert report_path.is_file()
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert re.fullmatch(r"[0-9a-f]{40}", str(report.get("git_commit", "")).lower())
    assert isinstance(report.get("git_worktree_dirty"), bool)
    assert report["git_worktree_dirty"] is False, (
        "Committed benchmark evidence must come from a clean source tree. "
        "Regenerate it from a clean commit."
    )
    provenance = report.get("provenance", {})
    hashes = provenance.get("sha256", {})
    expected_provenance_files = {
        "scripts/model_training/benchmark.py",
        "scripts/model_training/train_nn.py",
        "scripts/data/generate_dataset.py",
        "data/processed/validation.csv",
        "models/credit_nn.pth",
        "models/scaler.pkl",
        "models/model.onnx",
        "models/model_quantized.onnx",
    }
    assert expected_provenance_files <= hashes.keys()
    assert all(re.fullmatch(r"[0-9a-f]{64}", str(hashes[path])) for path in expected_provenance_files)
    generated_inputs = provenance.get("generated_inputs", {})
    assert generated_inputs.get("dataset_generator") == "scripts/data/generate_dataset.py"
    assert generated_inputs.get("dataset_seed") == 42
    assert generated_inputs.get("dataset_shape") == {"samples": 2000, "features": 20}
    assert generated_inputs.get("model_checkpoint") == "models/credit_nn.pth"
    assert generated_inputs.get("model_checkpoint_versioned") is True
    for relative_path in expected_provenance_files:
        actual_sha256 = hashlib.sha256((project_root / relative_path).read_bytes()).hexdigest()
        assert hashes[relative_path] == actual_sha256, (
            f"Benchmark input provenance mismatch for {relative_path}: "
            f"{hashes[relative_path]} != {actual_sha256}. Regenerate the benchmark evidence."
        )
    providers = report.get("onnx_execution_providers", {})
    assert "CPUExecutionProvider" in providers.get("fp32", [])
    assert "CPUExecutionProvider" in providers.get("int8", [])
    batches = report["latency_by_batch_size"]

    for batch_name in ("batch_1", "batch_16", "batch_64", "batch_256"):
        batch = batches[batch_name]
        for runtime in ("pytorch_cpu", "onnx_fp32_cpu", "onnx_int8_cpu"):
            measurement = batch[runtime]
            assert measurement["median_ms"] > 0
            assert measurement["p95_ms"] > 0

    # CUDA is supplemental: a CPU-only mentor machine must still pass.
    environment = report.get("environment", {})
    if environment.get("cuda_available") is True:
        assert environment.get("gpu") and "skipped" not in environment["gpu"].lower()
        for batch in batches.values():
            assert batch.get("pytorch_cuda_status") == "measured"
            assert batch.get("pytorch_cuda") is not None
    else:
        assert "skipped" in str(environment.get("gpu", "skipped (CPU-only environment)")).lower()


def test_committed_cpu_cuda_benchmark_evidence_is_real_and_complete():
    project_root = Path(__file__).resolve().parents[1]
    report_path = project_root / "docs" / "benchmarks" / "cpu-cuda-benchmark.json"
    assert report_path.is_file()
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert re.fullmatch(r"[0-9a-f]{40}", str(report.get("git_commit", "")).lower())
    assert report["git_commit"] == "40b83e9fb69e083d2631a4aa1d8f006e2cf97b3f"
    assert report["git_worktree_dirty"] is False
    environment = report["environment"]
    assert environment["cuda_available"] is True
    assert environment["gpu"] == "NVIDIA GeForce RTX 3060"
    assert environment["cuda_runtime_version"] == "13.0"
    assert environment["torch_version"].startswith("2.10.0+cu130")
    assert environment["onnxruntime_version"] == "1.32.0"
    assert environment["onnx_gpu_provider_available"] is False
    assert report["benchmark_settings"] == {
        "warmup": 30,
        "iterations": 200,
        "batch_sizes": [1, 16, 64, 256],
    }

    expected_files = {
        "scripts/model_training/benchmark.py",
        "scripts/model_training/train_nn.py",
        "scripts/data/generate_dataset.py",
        "data/processed/validation.csv",
        "models/credit_nn.pth",
        "models/scaler.pkl",
        "models/model.onnx",
        "models/model_quantized.onnx",
    }
    hashes = report["provenance"]["sha256"]
    assert expected_files <= hashes.keys()
    for relative_path in expected_files:
        actual = hashlib.sha256((project_root / relative_path).read_bytes()).hexdigest()
        assert hashes[relative_path] == actual, relative_path

    for batch_name in ("batch_1", "batch_16", "batch_64", "batch_256"):
        batch = report["latency_by_batch_size"][batch_name]
        assert batch["pytorch_cuda_status"] == "measured"
        for runtime in ("pytorch_cpu", "pytorch_cuda", "onnx_fp32_cpu", "onnx_int8_cpu"):
            assert batch[runtime]["median_ms"] > 0
            assert batch[runtime]["p95_ms"] > 0

    quality = report["quantization_quality_comparison"]
    assert abs(quality["fp32"]["roc_auc"] - quality["int8"]["roc_auc"]) <= 0.015
    assert report["artifact_size_kb"]["int8"] < report["artifact_size_kb"]["fp32"]
