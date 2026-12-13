from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
import onnxruntime as ort
import joblib
import numpy as np
import time
import os

app = FastAPI(title="Credit Scoring API", version="1.1.0")
MODEL_PATH = os.getenv("MODEL_PATH", "models/model_quantized.onnx")
SCALER_PATH = os.getenv("SCALER_PATH", "models/scaler.pkl")

PREDICTION_COUNTER = Counter("credit_scoring_predictions_total", "Total predictions", ["decision"])
INFERENCE_LATENCY = Histogram("credit_scoring_inference_latency_seconds", "Inference latency")
DEFAULT_PROB_HIST = Histogram("credit_scoring_default_probability", "Default probabilities")

sess, scaler = None, None


@app.on_event("startup")
def load_artifacts():
    global sess, scaler
    sess = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])
    scaler = joblib.load(SCALER_PATH)


class ScoringRequest(BaseModel):
    features: list[float] = Field(..., min_length=20, max_length=20)


class ScoringResponse(BaseModel):
    default_probability: float
    decision: str


@app.get("/health")
def health_check():
    return {"status": "ok", "model_loaded": sess is not None}


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/predict", response_model=ScoringResponse)
def predict(request: ScoringRequest):
    if sess is None or scaler is None:
        raise HTTPException(status_code=503, detail="Model not initialized")
    start = time.perf_counter()
    data = scaler.transform(np.array([request.features], dtype=np.float32)).astype(np.float32)
    prob = float(sess.run(None, {sess.get_inputs()[0].name: data})[0][0][0])
    decision = "REJECT" if prob > 0.5 else "APPROVE"
    INFERENCE_LATENCY.observe(time.perf_counter() - start)
    PREDICTION_COUNTER.labels(decision=decision).inc()
    DEFAULT_PROB_HIST.observe(prob)
    return ScoringResponse(default_probability=round(prob, 4), decision=decision)
