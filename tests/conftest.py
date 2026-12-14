import os
import pytest
from scripts.data.generate_dataset import generate_datasets


@pytest.fixture(scope="session", autouse=True)
def ensure_processed_datasets():
    if not os.path.exists("data/processed/reference.csv"):
        generate_datasets()
