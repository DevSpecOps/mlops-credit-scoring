import os
import json
import joblib
import torch
import torch.nn as nn
import torch.optim as optim
import pandas as pd
from sklearn.datasets import make_classification
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, precision_score, recall_score, f1_score, confusion_matrix


class CreditScoringNN(nn.Module):
    def __init__(self, input_dim: int = 20):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(input_dim, 64),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(64, 32),
            nn.ReLU(),
            nn.Linear(32, 1),
            nn.Sigmoid()
        )

    def forward(self, x):
        return self.net(x)


def prepare_and_save_datasets():
    """Generates reproducible synthetic credit dataset and persists reference/current splits."""
    os.makedirs("data/processed", exist_ok=True)
    X, y = make_classification(
        n_samples=2000,
        n_features=20,
        n_informative=12,
        n_redundant=4,
        weights=[0.7, 0.3],
        random_state=42
    )
    cols = [f"feature_{i}" for i in range(20)]
    df = pd.DataFrame(X, columns=cols)
    df["target"] = y

    train_df, temp_df = train_test_split(df, test_size=0.4, random_state=42, stratify=df["target"])
    val_df, prod_df = train_test_split(temp_df, test_size=0.5, random_state=42, stratify=temp_df["target"])

    train_df.to_csv("data/processed/reference.csv", index=False)
    val_df.to_csv("data/processed/validation.csv", index=False)
    prod_df.to_csv("data/processed/current.csv", index=False)
    return train_df, val_df


def train():
    os.makedirs("models", exist_ok=True)
    train_df, val_df = prepare_and_save_datasets()

    feature_cols = [f"feature_{i}" for i in range(20)]
    X_train, y_train = train_df[feature_cols].values, train_df["target"].values
    X_val, y_val = val_df[feature_cols].values, val_df["target"].values

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_val_scaled = scaler.transform(X_val)
    joblib.dump(scaler, "models/scaler.pkl")

    X_tensor = torch.tensor(X_train_scaled, dtype=torch.float32)
    y_tensor = torch.tensor(y_train, dtype=torch.float32).unsqueeze(1)

    model = CreditScoringNN(input_dim=20)
    criterion = nn.BCELoss()
    optimizer = optim.Adam(model.parameters(), lr=0.005)

    model.train()
    for epoch in range(1, 61):
        optimizer.zero_grad()
        outputs = model(X_tensor)
        loss = criterion(outputs, y_tensor)
        loss.backward()
        optimizer.step()
        if epoch % 20 == 0:
            print(f"Epoch {epoch}/60 | Train Loss: {loss.item():.4f}")

    model.eval()
    with torch.no_grad():
        val_probs = model(torch.tensor(X_val_scaled, dtype=torch.float32)).numpy().flatten()
    val_preds = (val_probs >= 0.5).astype(int)

    metrics = {
        "dataset_note": "Reproducible synthetic credit dataset (2000 samples, 20 features)",
        "roc_auc": round(float(roc_auc_score(y_val, val_probs)), 4),
        "precision": round(float(precision_score(y_val, val_preds)), 4),
        "recall": round(float(recall_score(y_val, val_preds)), 4),
        "f1_score": round(float(f1_score(y_val, val_preds)), 4),
        "confusion_matrix": confusion_matrix(y_val, val_preds).tolist()
    }

    torch.save(model.state_dict(), "models/credit_nn.pth")
    with open("models/metrics.json", "w") as f:
        json.dump(metrics, f, indent=2)

    registry = {
        "champion": {
            "version": "v1.0.0",
            "model_path": "models/model_quantized.onnx",
            "roc_auc": metrics["roc_auc"]
        },
        "candidate": {
            "version": "v1.1.0-candidate",
            "model_path": "models/model.onnx",
            "roc_auc": metrics["roc_auc"]
        }
    }
    with open("models/registry.json", "w") as f:
        json.dump(registry, f, indent=2)

    print(f"Model saved to models/credit_nn.pth | Validation Metrics: {json.dumps(metrics)}")


if __name__ == "__main__":
    train()
