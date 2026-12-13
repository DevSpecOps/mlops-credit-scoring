import torch
import torch.nn as nn
import time
import os
import onnxruntime as ort
from onnxruntime.quantization import quantize_dynamic, QuantType

# Load PyTorch model


class CreditScoringNN(nn.Module):
    def __init__(self):
        super(CreditScoringNN, self).__init__()
        self.fc1 = nn.Linear(20, 64)
        self.relu = nn.ReLU()
        self.fc2 = nn.Linear(64, 32)
        self.fc3 = nn.Linear(32, 1)
        self.sigmoid = nn.Sigmoid()

    def forward(self, x):
        x = self.relu(self.fc1(x))
        x = self.relu(self.fc2(x))
        x = self.sigmoid(self.fc3(x))
        return x


model = CreditScoringNN()
model.load_state_dict(torch.load("models/credit_nn.pth"))
model.eval()

# Setup inputs
batch_size = 100
dummy_input = torch.randn(batch_size, 20)
dummy_input_np = dummy_input.numpy()

# 1. PyTorch Benchmark
start = time.perf_counter()
for _ in range(50):
    with torch.no_grad():
        _ = model(dummy_input)
pt_time = (time.perf_counter() - start) / 50

# 2. ONNX Benchmark
onnx_path = "models/model.onnx"
sess = ort.InferenceSession(onnx_path, providers=['CPUExecutionProvider'])
input_name = sess.get_inputs()[0].name

start = time.perf_counter()
for _ in range(50):
    _ = sess.run(None, {input_name: dummy_input_np})
onnx_time = (time.perf_counter() - start) / 50

# 3. Quantize ONNX
quantized_path = "models/model_quantized.onnx"
quantize_dynamic(onnx_path, quantized_path, weight_type=QuantType.QUInt8)

sess_q = ort.InferenceSession(quantized_path, providers=['CPUExecutionProvider'])
start = time.perf_counter()
for _ in range(50):
    _ = sess_q.run(None, {input_name: dummy_input_np})
onnx_quant_time = (time.perf_counter() - start) / 50

# Print metrics
size_orig = os.path.getsize(onnx_path) / 1024
size_quant = os.path.getsize(quantized_path) / 1024

print(f"PyTorch CPU: {pt_time*1000:.2f} ms")
print(f"ONNX CPU:    {onnx_time*1000:.2f} ms")
print(f"ONNX INT8:   {onnx_quant_time*1000:.2f} ms")
print(f"Size (FP32): {size_orig:.2f} KB")
print(f"Size (INT8): {size_quant:.2f} KB")
