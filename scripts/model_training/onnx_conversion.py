import torch
import torch.nn as nn
import onnx
import onnxruntime as ort
import numpy as np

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

# Dummy input for tracing
dummy_input = torch.randn(1, 20)

# Export to ONNX
onnx_path = "models/model.onnx"
torch.onnx.export(
    model, dummy_input, onnx_path,
    input_names=["input"], output_names=["output"],
    dynamic_axes={"input": {0: "batch_size"}, "output": {0: "batch_size"}}
)
print("ONNX export complete.")

# Validate ONNX model
onnx_model = onnx.load(onnx_path)
onnx.checker.check_model(onnx_model)

# Compare outputs
sess = ort.InferenceSession(onnx_path)
ort_inputs = {sess.get_inputs()[0].name: dummy_input.numpy()}
ort_outs = sess.run(None, ort_inputs)
torch_out = model(dummy_input).detach().numpy()

np.testing.assert_allclose(torch_out, ort_outs[0], rtol=1e-05, atol=1e-06)
print("Validation passed: PyTorch and ONNX outputs match.")
