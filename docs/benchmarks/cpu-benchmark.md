# Reproducible CPU-only model benchmark

Generated from `models/benchmark_report.json` by `scripts/validation/run-cpu-benchmark.ps1`.

- Repository commit: `d2579380fde19c9272f0092722a16f0edc729a3c`
- Source worktree dirty: `false`
- Benchmark timestamp (UTC): `2026-12-26T19:13:48.601932+00:00`

| Metric | Value |
|---|---|
| `report.timestamp` | 2026-12-26T19:13:48.601932+00:00 |
| `report.git_commit` | d2579380fde19c9272f0092722a16f0edc729a3c |
| `report.git_worktree_dirty` | false |
| `report.provenance.benchmark_harness` | scripts/model_training/benchmark.py |
| `report.provenance.generated_inputs.dataset_generator` | scripts/data/generate_dataset.py |
| `report.provenance.generated_inputs.dataset_seed` | 42 |
| `report.provenance.generated_inputs.dataset_shape.samples` | 2000 |
| `report.provenance.generated_inputs.dataset_shape.features` | 20 |
| `report.provenance.generated_inputs.model_checkpoint` | models/credit_nn.pth |
| `report.provenance.generated_inputs.model_checkpoint_versioned` | true |
| `report.provenance.sha256.scripts/model_training/benchmark.py` | 8ac95ae66962f6e2f8cf77d6db9a2591d8f5afe19293a59392488141c80ae1a9 |
| `report.provenance.sha256.scripts/model_training/train_nn.py` | 3bbf5f55cb7417c8985782a8b362e670fc2119613dc4ba5fdc085a1340a14d03 |
| `report.provenance.sha256.scripts/data/generate_dataset.py` | c7a493900da287eb9e4fed67412c9e4bc5b693a3c0856e55115dbec05e847f5c |
| `report.provenance.sha256.data/processed/validation.csv` | e0223a0f955565da45138ac7e4331395c768a78f1f7ee58a5e1207b060133097 |
| `report.provenance.sha256.models/credit_nn.pth` | 85d1912680da3279b73bd271a33a525e2543715e6f5d45bd4d4c0c806677a814 |
| `report.provenance.sha256.models/scaler.pkl` | 5bfc6cbb0f3ac624f9432a5da805ec8c03a5d269e8948ce536bd21ae473b3014 |
| `report.provenance.sha256.models/model.onnx` | 3194e22b90ed92717e0b721303054023165350988e3b86573d6c3cae95823fd2 |
| `report.provenance.sha256.models/model_quantized.onnx` | 69e39292815ef4caeb45e8dc895ec20ab13b034149f8f3c5b999542447a23176 |
| `report.environment.cpu` | x86_64 |
| `report.environment.gpu` | skipped (CPU-only environment) |
| `report.environment.cuda_available` | false |
| `report.environment.cuda_runtime_version` | null |
| `report.environment.python_version` | 3.11.18 |
| `report.environment.torch_version` | 2.10.0+cpu |
| `report.environment.onnxruntime_version` | 1.32.0 |
| `report.environment.onnx_gpu_provider_available` | false |
| `report.benchmark_settings.warmup` | 30 |
| `report.benchmark_settings.iterations` | 200 |
| `report.benchmark_settings.batch_sizes[0]` | 1 |
| `report.benchmark_settings.batch_sizes[1]` | 16 |
| `report.benchmark_settings.batch_sizes[2]` | 64 |
| `report.benchmark_settings.batch_sizes[3]` | 256 |
| `report.quantization_quality_comparison.mean_abs_diff` | 0.0015 |
| `report.quantization_quality_comparison.max_abs_diff` | 0.04979 |
| `report.quantization_quality_comparison.fp32.roc_auc` | 0.985 |
| `report.quantization_quality_comparison.fp32.f1` | 0.9492 |
| `report.quantization_quality_comparison.fp32.precision` | 0.9739 |
| `report.quantization_quality_comparison.fp32.recall` | 0.9256 |
| `report.quantization_quality_comparison.int8.roc_auc` | 0.9848 |
| `report.quantization_quality_comparison.int8.f1` | 0.9492 |
| `report.quantization_quality_comparison.int8.precision` | 0.9739 |
| `report.quantization_quality_comparison.int8.recall` | 0.9256 |
| `report.onnx_execution_providers.fp32[0]` | CPUExecutionProvider |
| `report.onnx_execution_providers.int8[0]` | CPUExecutionProvider |
| `report.artifact_size_kb.fp32` | 14.39 |
| `report.artifact_size_kb.int8` | 7.9 |
| `report.latency_by_batch_size.batch_1.pytorch_cpu.median_ms` | 0.0518 |
| `report.latency_by_batch_size.batch_1.pytorch_cpu.p95_ms` | 0.1324 |
| `report.latency_by_batch_size.batch_1.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_1.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.median_ms` | 0.0122 |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.p95_ms` | 0.0157 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.median_ms` | 0.0207 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.p95_ms` | 0.0269 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.median_ms` | 0.064 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.p95_ms` | 0.158 |
| `report.latency_by_batch_size.batch_16.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_16.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.median_ms` | 0.0113 |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.p95_ms` | 0.023 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.median_ms` | 0.0165 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.p95_ms` | 0.0226 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.median_ms` | 0.0724 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.p95_ms` | 0.1366 |
| `report.latency_by_batch_size.batch_64.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_64.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.median_ms` | 0.0203 |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.p95_ms` | 0.0481 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.median_ms` | 0.0309 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.p95_ms` | 0.0634 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.median_ms` | 0.1003 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.p95_ms` | 0.2666 |
| `report.latency_by_batch_size.batch_256.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_256.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.median_ms` | 0.044 |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.p95_ms` | 0.0888 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.median_ms` | 0.0582 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.p95_ms` | 0.0774 |
| `report.concurrency_load_test.threads_1.requests` | 200 |
| `report.concurrency_load_test.threads_1.batch_size` | 32 |
| `report.concurrency_load_test.threads_1.total_time_sec` | 0.0172 |
| `report.concurrency_load_test.threads_1.throughput_samples_per_sec` | 372925.1 |
| `report.concurrency_load_test.threads_4.requests` | 200 |
| `report.concurrency_load_test.threads_4.batch_size` | 32 |
| `report.concurrency_load_test.threads_4.total_time_sec` | 0.0192 |
| `report.concurrency_load_test.threads_4.throughput_samples_per_sec` | 333775.2 |
| `report.concurrency_load_test.threads_8.requests` | 200 |
| `report.concurrency_load_test.threads_8.batch_size` | 32 |
| `report.concurrency_load_test.threads_8.total_time_sec` | 0.0205 |
| `report.concurrency_load_test.threads_8.throughput_samples_per_sec` | 312251.7 |
