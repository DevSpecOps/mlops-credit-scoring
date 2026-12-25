# CPU / CUDA Benchmark Evidence

- Captured: 12/25/2026 16:14:34
- Repository HEAD: `7f4272e1345d444201a44f297097b6036f8b1084`
- Working tree dirty at measurement: `True`
- GPU: **NVIDIA GeForce RTX 3060**
- PyTorch: `2.10.0+cu130`
- CUDA runtime: `13.0`
- ONNX Runtime: `1.32.0`
- Quantized model SHA-256: `69e39292815ef4caeb45e8dc895ec20ab13b034149f8f3c5b999542447a23176`
- GPU measurements are PyTorch CUDA. ONNX FP32 and INT8 measurements use ONNX Runtime CPUExecutionProvider.

| Batch | PyTorch CPU median (ms) | PyTorch CPU p95 (ms) | PyTorch CUDA median (ms) | PyTorch CUDA p95 (ms) | ONNX FP32 CPU median (ms) | ONNX INT8 CPU median (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0.0292 | 0.069 | 0.2537 | 0.5597 | 0.0071 | 0.0102 |
| 16 | 0.062 | 0.2118 | 0.2162 | 0.455 | 0.0077 | 0.0119 |
| 64 | 0.067 | 0.2184 | 0.3221 | 0.5562 | 0.013 | 0.0244 |
| 256 | 0.087 | 0.3448 | 0.2533 | 0.4038 | 0.0311 | 0.0592 |

## Quantization quality and size

- FP32 ROC-AUC: 0.985
- INT8 ROC-AUC: 0.9848
- Mean absolute probability difference: 0.0015
- Maximum absolute probability difference: 0.04979
- FP32 artifact size: 14.39 KB
- INT8 artifact size: 7.9 KB

No ONNX CUDA execution is claimed by this report.
