import os
import json
import time
import random
import hashlib
from contextlib import asynccontextmanager
import joblib
import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, HTTPException, Response, Header
from pydantic import BaseModel
from prometheus_client import Counter, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST

MODEL_VERSION = os.getenv("MODEL_VERSION", "v1.0.0")
MODEL_URI = os.getenv("MODEL_URI", "local://models/model_quantized.onnx")
EXPECTED_SHA256 = os.getenv("MODEL_SHA256", "")
CHAMPION_PATH = os.getenv("MODEL_PATH", "models/model_quantized.onnx")
CANDIDATE_PATH = os.getenv("CANDIDATE_MODEL_PATH", "models/model.onnx")
SCALER_PATH = os.getenv("SCALER_PATH", "models/scaler.pkl")
METRICS_PATH = os.getenv("METRICS_PATH", "models/metrics.json")
AB_TEST_SPLIT = float(os.getenv("AB_TEST_SPLIT", "0.2"))

PREDICTION_COUNTER = Counter(
    "credit_scoring_predictions_total",
    "Total credit scoring predictions",
    ["decision", "model_variant", "model_version"]
)
INFERENCE_LATENCY = Histogram(
    "credit_scoring_inference_latency_seconds",
    "Inference latency in seconds",
    ["model_variant"]
)
DEFAULT_PROB_HIST = Histogram(
    "credit_scoring_default_probability",
    "Predicted default probability distribution"
)
VALIDATION_ROC_AUC = Gauge(
    "credit_scoring_validation_roc_auc",
    "Current active model validation ROC-AUC score",
    ["model_version"]
)

sessions = {}
scaler = None
active_sha256 = ""


def compute_file_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def load_artifacts():
    global scaler, active_sha256
    champ_path = os.getenv("MODEL_PATH", CHAMPION_PATH)
    cand_path = os.getenv("CANDIDATE_MODEL_PATH", CANDIDATE_PATH)
    scl_path = os.getenv("SCALER_PATH", SCALER_PATH)
    exp_sha = os.getenv("MODEL_SHA256", EXPECTED_SHA256)

    if not os.path.exists(champ_path) or not os.path.exists(scl_path):
        raise RuntimeError(f"Primary model or scaler missing at {champ_path} / {scl_path}")

    actual_sha = compute_file_sha256(champ_path)
    if exp_sha and actual_sha != exp_sha:
        raise RuntimeError(f"SHA256 mismatch for {champ_path}: expected {exp_sha}, got {actual_sha}")

    active_sha256 = actual_sha
    sessions["champion"] = ort.InferenceSession(champ_path, providers=["CPUExecutionProvider"])
    if os.path.exists(cand_path):
        sessions["candidate"] = ort.InferenceSession(cand_path, providers=["CPUExecutionProvider"])
    scaler = joblib.load(scl_path)

    active_ver = os.getenv("MODEL_VERSION", MODEL_VERSION)
    if os.path.exists(METRICS_PATH):
        with open(METRICS_PATH, encoding="utf-8") as f:
            m = json.load(f)
        VALIDATION_ROC_AUC.labels(model_version=active_ver).set(float(m.get("roc_auc", 0.0)))


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_artifacts()
    yield
    sessions.clear()

app = FastAPI(title="Credit Scoring API (Versioned & A/B Enabled)", version="2.1.0", lifespan=lifespan)


class ScoringRequest(BaseModel):
    features: list[float]


class ScoringResponse(BaseModel):
    default_probability: float
    decision: str
    model_variant: str
    model_version: str


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "model_version": os.getenv("MODEL_VERSION", MODEL_VERSION),
        "model_uri": os.getenv("MODEL_URI", MODEL_URI),
        "model_sha256": active_sha256,
        "champion_loaded": "champion" in sessions,
        "candidate_loaded": "candidate" in sessions,
        "ab_split": AB_TEST_SPLIT
    }


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/predict", response_model=ScoringResponse)
def predict(
    request: ScoringRequest,
    response: Response,
    x_force_variant: str | None = Header(default=None)
):
    if len(request.features) != 20:
        raise HTTPException(status_code=422, detail="Exactly 20 features are required")
    if "champion" not in sessions or scaler is None:
        raise HTTPException(status_code=503, detail="Model artifacts not initialized")

    if x_force_variant in sessions:
        variant = x_force_variant
    elif "candidate" in sessions and random.random() < AB_TEST_SPLIT:
        variant = "candidate"
    else:
        variant = "champion"

    active_ver = os.getenv("MODEL_VERSION", MODEL_VERSION)
    sess = sessions[variant]
    start = time.perf_counter()
    data = scaler.transform(np.array([request.features], dtype=np.float32)).astype(np.float32)
    prob = float(sess.run(None, {sess.get_inputs()[0].name: data})[0][0][0])
    decision = "REJECT" if prob > 0.5 else "APPROVE"

    INFERENCE_LATENCY.labels(model_variant=variant).observe(time.perf_counter() - start)
    PREDICTION_COUNTER.labels(decision=decision, model_variant=variant, model_version=active_ver).inc()
    DEFAULT_PROB_HIST.observe(prob)

    response.headers["X-Model-Variant"] = variant
    response.headers["X-Model-Version"] = active_ver
    return ScoringResponse(
        default_probability=round(prob, 4),
        decision=decision,
        model_variant=variant,
        model_version=active_ver
    )
