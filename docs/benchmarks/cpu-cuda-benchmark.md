# Reproducible CPU / CUDA model benchmark

Captured on 2026-12-27 with the final pre-change source commit and a clean Git working tree.

- Repository commit: `40b83e9fb69e083d2631a4aa1d8f006e2cf97b3f`
- Source worktree dirty: `false`
- Benchmark timestamp (UTC): `2026-12-27T15:18:14.904948+00:00`
- GPU: **NVIDIA GeForce RTX 3060**
- CUDA runtime: `13.0`
- PyTorch: `2.10.0+cu130`
- ONNX Runtime: `1.32.0`
- Execution note: PyTorch CPU and CUDA are measured independently; ONNX FP32 and INT8 use `CPUExecutionProvider`. This does not claim ONNX CUDA execution.
- Method: 30 warmup iterations and 200 measured calls for each batch size, with CUDA synchronization around timed GPU calls.

| Batch | PyTorch CPU median (ms) | PyTorch CPU p95 (ms) | PyTorch CUDA median (ms) | PyTorch CUDA p95 (ms) | ONNX FP32 CPU median (ms) | ONNX INT8 CPU median (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.0316 | 0.061 | 0.3912 | 1.4431 | 0.0073 | 0.0105 |
| 16 | 0.064 | 0.1156 | 0.3041 | 1.4108 | 0.0091 | 0.0121 |
| 64 | 0.0514 | 0.1355 | 0.3047 | 1.3048 | 0.0166 | 0.0267 |
| 256 | 0.0919 | 0.2369 | 0.3461 | 1.4601 | 0.0364 | 0.0624 |

## Quantization quality and size

- FP32 ROC-AUC: 0.985
- INT8 ROC-AUC: 0.9848
- Mean absolute probability difference: 0.0015
- Maximum absolute probability difference: 0.04979
- FP32 artifact size: 14.39 KB
- INT8 artifact size: 7.9 KB
- Size reduction: 45.1%

## Interpretation

The RTX 3060 is measured and CUDA availability is confirmed, but this small 20-feature MLP is faster on CPU for all measured batch sizes. The end-to-end CUDA path has overhead that dominates this workload. CPU is therefore the recommended serving profile for the tested workload; GPU availability in Terraform remains useful for future larger workloads, but is not justified for this model by the current benchmark. INT8 is retained for artifact-size reduction, not for latency improvement.

## Provenance

The JSON sidecar records SHA-256 fingerprints of the benchmark harness, model trainer, dataset generator, validation data, checkpoint, scaler and ONNX artifacts. All recorded hashes were independently compared with the checked-out repository files before accepting this report.
