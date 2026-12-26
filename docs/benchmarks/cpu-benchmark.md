# Reproducible CPU-only model benchmark

Generated from `models/benchmark_report.json` by `scripts/validation/run-cpu-benchmark.ps1`.

- Repository commit: `65501766281f4a35ad08ab7a480fb5ab379a35b2`
- Source worktree dirty: `false`
- Benchmark timestamp (UTC): `2026-12-26T18:27:22.706750+00:00`

| Metric | Value |
|---|---|
| `report.timestamp` | 2026-12-26T18:27:22.706750+00:00 |
| `report.git_commit` | 65501766281f4a35ad08ab7a480fb5ab379a35b2 |
| `report.git_worktree_dirty` | false |
| `report.provenance.benchmark_harness` | scripts/model_training/benchmark.py |
| `report.provenance.sha256.scripts/model_training/benchmark.py` | 229de1aba73a80d447d42dd020edf801b1c34236c87fd2a9753b1ea7ebefe71d |
| `report.provenance.sha256.scripts/model_training/train_nn.py` | 3bbf5f55cb7417c8985782a8b362e670fc2119613dc4ba5fdc085a1340a14d03 |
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
| `report.latency_by_batch_size.batch_1.pytorch_cpu.median_ms` | 0.0506 |
| `report.latency_by_batch_size.batch_1.pytorch_cpu.p95_ms` | 0.1235 |
| `report.latency_by_batch_size.batch_1.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_1.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.median_ms` | 0.0095 |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.p95_ms` | 0.0285 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.median_ms` | 0.0141 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.p95_ms` | 0.0215 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.median_ms` | 0.0605 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.p95_ms` | 0.373 |
| `report.latency_by_batch_size.batch_16.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_16.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.median_ms` | 0.0083 |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.p95_ms` | 0.0177 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.median_ms` | 0.0187 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.p95_ms` | 0.0252 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.median_ms` | 0.0643 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.p95_ms` | 0.1122 |
| `report.latency_by_batch_size.batch_64.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_64.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.median_ms` | 0.0177 |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.p95_ms` | 0.027 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.median_ms` | 0.0246 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.p95_ms` | 0.0449 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.median_ms` | 0.0835 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.p95_ms` | 0.2983 |
| `report.latency_by_batch_size.batch_256.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_256.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.median_ms` | 0.0409 |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.p95_ms` | 0.099 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.median_ms` | 0.0612 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.p95_ms` | 0.1915 |
| `report.concurrency_load_test.threads_1.requests` | 200 |
| `report.concurrency_load_test.threads_1.batch_size` | 32 |
| `report.concurrency_load_test.threads_1.total_time_sec` | 0.016 |
| `report.concurrency_load_test.threads_1.throughput_samples_per_sec` | 400301.2 |
| `report.concurrency_load_test.threads_4.requests` | 200 |
| `report.concurrency_load_test.threads_4.batch_size` | 32 |
| `report.concurrency_load_test.threads_4.total_time_sec` | 0.0188 |
| `report.concurrency_load_test.threads_4.throughput_samples_per_sec` | 339618.4 |
| `report.concurrency_load_test.threads_8.requests` | 200 |
| `report.concurrency_load_test.threads_8.batch_size` | 32 |
| `report.concurrency_load_test.threads_8.total_time_sec` | 0.0188 |
| `report.concurrency_load_test.threads_8.throughput_samples_per_sec` | 340286.6 |
