# Reproducible CPU-only model benchmark

Generated from `models/benchmark_report.json` by `scripts/validation/run-cpu-benchmark.ps1`.

- Repository commit: `7f4272e1345d444201a44f297097b6036f8b1084`
- Benchmark timestamp: `2026-12-25T11:03:05.890107+00:00`

| Metric | Value |
|---|---|
| `report.timestamp` | 12/25/2026 14:03:05 |
| `report.git_commit` | 7f4272e1345d444201a44f297097b6036f8b1084 |
| `report.git_worktree_dirty` | true |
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
| `report.latency_by_batch_size.batch_1.pytorch_cpu.median_ms` | 0.0739 |
| `report.latency_by_batch_size.batch_1.pytorch_cpu.p95_ms` | 0.2469 |
| `report.latency_by_batch_size.batch_1.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_1.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.median_ms` | 0.0101 |
| `report.latency_by_batch_size.batch_1.onnx_fp32_cpu.p95_ms` | 0.0214 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.median_ms` | 0.0218 |
| `report.latency_by_batch_size.batch_1.onnx_int8_cpu.p95_ms` | 0.0511 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.median_ms` | 0.0704 |
| `report.latency_by_batch_size.batch_16.pytorch_cpu.p95_ms` | 0.2126 |
| `report.latency_by_batch_size.batch_16.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_16.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.median_ms` | 0.0119 |
| `report.latency_by_batch_size.batch_16.onnx_fp32_cpu.p95_ms` | 0.0211 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.median_ms` | 0.0121 |
| `report.latency_by_batch_size.batch_16.onnx_int8_cpu.p95_ms` | 0.0233 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.median_ms` | 0.0691 |
| `report.latency_by_batch_size.batch_64.pytorch_cpu.p95_ms` | 0.1333 |
| `report.latency_by_batch_size.batch_64.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_64.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.median_ms` | 0.0199 |
| `report.latency_by_batch_size.batch_64.onnx_fp32_cpu.p95_ms` | 0.045 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.median_ms` | 0.0193 |
| `report.latency_by_batch_size.batch_64.onnx_int8_cpu.p95_ms` | 0.045 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.median_ms` | 0.1244 |
| `report.latency_by_batch_size.batch_256.pytorch_cpu.p95_ms` | 0.3923 |
| `report.latency_by_batch_size.batch_256.pytorch_cuda` | null |
| `report.latency_by_batch_size.batch_256.pytorch_cuda_status` | skipped (no CUDA GPU) |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.median_ms` | 0.0381 |
| `report.latency_by_batch_size.batch_256.onnx_fp32_cpu.p95_ms` | 0.0717 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.median_ms` | 0.0592 |
| `report.latency_by_batch_size.batch_256.onnx_int8_cpu.p95_ms` | 0.0989 |
| `report.concurrency_load_test.threads_1.requests` | 200 |
| `report.concurrency_load_test.threads_1.batch_size` | 32 |
| `report.concurrency_load_test.threads_1.total_time_sec` | 0.0187 |
| `report.concurrency_load_test.threads_1.throughput_samples_per_sec` | 342989.6 |
| `report.concurrency_load_test.threads_4.requests` | 200 |
| `report.concurrency_load_test.threads_4.batch_size` | 32 |
| `report.concurrency_load_test.threads_4.total_time_sec` | 0.0146 |
| `report.concurrency_load_test.threads_4.throughput_samples_per_sec` | 438700.2 |
| `report.concurrency_load_test.threads_8.requests` | 200 |
| `report.concurrency_load_test.threads_8.batch_size` | 32 |
| `report.concurrency_load_test.threads_8.total_time_sec` | 0.0316 |
| `report.concurrency_load_test.threads_8.throughput_samples_per_sec` | 202806.8 |
