import numpy as np
import torch
import onnxruntime as ort
from scripts.model_training.train_nn import CreditScoringNN


def export_and_validate():
    model = CreditScoringNN(input_dim=20)
    model.load_state_dict(torch.load("models/credit_nn.pth", map_location="cpu"))
    model.eval()

    dummy_input = torch.randn(1, 20, dtype=torch.float32)
    onnx_path = "models/model.onnx"

    torch.onnx.export(
        model,
        dummy_input,
        onnx_path,
        export_params=True,
        opset_version=14,
        do_constant_folding=True,
        input_names=["input"],
        output_names=["output"],
        dynamic_axes={"input": {0: "batch_size"}, "output": {0: "batch_size"}}
    )
    print(f"ONNX FP32 export complete: {onnx_path}")

    test_batch = torch.randn(32, 20, dtype=torch.float32)
    with torch.no_grad():
        torch_out = model(test_batch).numpy()

    sess = ort.InferenceSession(onnx_path, providers=["CPUExecutionProvider"])
    onnx_out = sess.run(None, {"input": test_batch.numpy()})[0]

    max_diff = float(np.max(np.abs(torch_out - onnx_out)))
    np.testing.assert_allclose(torch_out, onnx_out, rtol=1e-3, atol=1e-5)
    print(f"Validation passed: PyTorch and ONNX FP32 outputs match (max_diff={max_diff:.2e}).")


if __name__ == "__main__":
    export_and_validate()
