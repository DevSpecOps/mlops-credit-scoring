import os
import time
import random
from contextlib import asynccontextmanager
import joblib
import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, HTTPException, Response, Header
from pydantic import BaseModel
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST

CHAMPION_PATH = os.getenv("MODEL_PATH", "models/model_quantized.onnx")
CANDIDATE_PATH = os.getenv("CANDIDATE_MODEL_PATH", "models/model.onnx")
SCALER_PATH = os.getenv("SCALER_PATH", "models/scaler.pkl")
AB_TEST_SPLIT = float(os.getenv("AB_TEST_SPLIT", "0.2"))

PREDICTION_COUNTER = Counter(
    "credit_scoring_predictions_total",
    "Total credit scoring predictions",
    ["decision", "model_variant"]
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

sessions = {}
scaler = None


def load_artifacts():
    global scaler
    if not os.path.exists(CHAMPION_PATH) or not os.path.exists(SCALER_PATH):
        raise RuntimeError(f"Primary model or scaler missing at {CHAMPION_PATH} / {SCALER_PATH}")
    sessions["champion"] = ort.InferenceSession(CHAMPION_PATH, providers=["CPUExecutionProvider"])
    if os.path.exists(CANDIDATE_PATH):
        sessions["candidate"] = ort.InferenceSession(CANDIDATE_PATH, providers=["CPUExecutionProvider"])
    scaler = joblib.load(SCALER_PATH)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_artifacts()
    yield
    sessions.clear()


app = FastAPI(title="Credit Scoring API (A/B Enabled)", version="2.0.0", lifespan=lifespan)


class ScoringRequest(BaseModel):
    features: list[float]


class ScoringResponse(BaseModel):
    default_probability: float
    decision: str
    model_variant: str


@app.get("/health")
def health_check():
    return {
        "status": "ok",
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

    sess = sessions[variant]
    start = time.perf_counter()
    data = scaler.transform(np.array([request.features], dtype=np.float32)).astype(np.float32)
    prob = float(sess.run(None, {sess.get_inputs()[0].name: data})[0][0][0])
    decision = "REJECT" if prob > 0.5 else "APPROVE"

    INFERENCE_LATENCY.labels(model_variant=variant).observe(time.perf_counter() - start)
    PREDICTION_COUNTER.labels(decision=decision, model_variant=variant).inc()
    DEFAULT_PROB_HIST.observe(prob)

    response.headers["X-Model-Variant"] = variant
    return ScoringResponse(
        default_probability=round(prob, 4),
        decision=decision,
        model_variant=variant
    )
