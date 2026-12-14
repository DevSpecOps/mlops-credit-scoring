import os
import pandas as pd
from sklearn.datasets import make_classification
from sklearn.model_selection import train_test_split


def generate_datasets(seed: int = 42):
    """Generates reproducible synthetic credit scoring dataset and persists reference/validation/production splits."""
    os.makedirs("data/processed", exist_ok=True)
    X, y = make_classification(
        n_samples=2000,
        n_features=20,
        n_informative=12,
        n_redundant=4,
        weights=[0.7, 0.3],
        random_state=seed
    )
    cols = [f"feature_{i}" for i in range(20)]
    df = pd.DataFrame(X, columns=cols)
    df["target"] = y

    train_df, temp_df = train_test_split(df, test_size=0.4, random_state=seed, stratify=df["target"])
    val_df, prod_df = train_test_split(temp_df, test_size=0.5, random_state=seed, stratify=temp_df["target"])

    train_df.to_csv("data/processed/reference.csv", index=False)
    val_df.to_csv("data/processed/validation.csv", index=False)
    prod_df.to_csv("data/processed/current.csv", index=False)
    print("Datasets generated: data/processed/{reference.csv, validation.csv, current.csv}")


if __name__ == "__main__":
    generate_datasets()
