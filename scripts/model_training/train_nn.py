import os
import json
import uuid
import joblib
import pandas as pd
import torch
import torch.nn as nn
import torch.optim as optim
from datetime import datetime, timezone
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, precision_score, recall_score, f1_score, brier_score_loss, confusion_matrix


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


def train(run_id: str | None = None, seed: int = 42):
    torch.manual_seed(seed)
    ref_path = "data/processed/reference.csv"
    val_path = "data/processed/validation.csv"
    if not os.path.exists(ref_path) or not os.path.exists(val_path):
        raise FileNotFoundError(
            "Training datasets missing. Run 'dvc pull' or 'python scripts/data/generate_dataset.py' first.")

    train_df = pd.read_csv(ref_path)
    val_df = pd.read_csv(val_path)

    feature_cols = [f"feature_{i}" for i in range(20)]
    X_train, y_train = train_df[feature_cols].values, train_df["target"].values
    X_val, y_val = val_df[feature_cols].values, val_df["target"].values

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_val_scaled = scaler.transform(X_val)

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

    version = run_id or os.getenv(
        "MODEL_VERSION") or f"v{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:8]}"
    release_dir = os.path.join("models", "releases", version)
    os.makedirs(release_dir, exist_ok=True)
    os.makedirs("models", exist_ok=True)

    metrics = {
        "model_version": version,
        "dataset_note": "Reproducible synthetic credit dataset (2000 samples, 20 features)",
        "roc_auc": round(float(roc_auc_score(y_val, val_probs)), 4),
        "precision": round(float(precision_score(y_val, val_preds)), 4),
        "recall": round(float(recall_score(y_val, val_preds)), 4),
        "f1_score": round(float(f1_score(y_val, val_preds)), 4),
        "brier_score": round(float(brier_score_loss(y_val, val_probs)), 4),
        "confusion_matrix": confusion_matrix(y_val, val_preds).tolist()
    }

    # Save versioned artifacts and latest staging links
    torch.save(model.state_dict(), os.path.join(release_dir, "credit_nn.pth"))
    torch.save(model.state_dict(), "models/credit_nn.pth")

    joblib.dump(scaler, os.path.join(release_dir, "scaler.pkl"))
    joblib.dump(scaler, "models/scaler.pkl")

    with open(os.path.join(release_dir, "metrics.json"), "w") as f:
        json.dump(metrics, f, indent=2)
    with open("models/metrics.json", "w") as f:
        json.dump(metrics, f, indent=2)

    with open("models/.current_build_version", "w") as f:
        f.write(version)

    print(f"Candidate trained (version={version}) | Validation Metrics: {json.dumps(metrics)}")
    return version


if __name__ == "__main__":
    train()
