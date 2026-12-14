import os
import pytest
from scripts.data.generate_dataset import generate_datasets
from scripts.model_training.train_nn import train
from scripts.model_training.onnx_conversion import export_and_validate


@pytest.fixture(scope="session", autouse=True)
def ensure_processed_datasets_and_base_weights():
    if not os.path.exists("data/processed/reference.csv"):
        generate_datasets()
    if not os.path.exists("models/credit_nn.pth"):
        train()
        export_and_validate()
