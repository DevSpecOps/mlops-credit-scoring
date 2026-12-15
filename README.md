# Industrial Deployment of Credit Scoring System (Full MLOps Cycle)

[![Live Demo](https://img.shields.io/badge/Hugging_Face-Live_Demo-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)](https://huggingface.co/spaces/DevSpecOps/mlops-credit-scoring)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyTorch](https://img.shields.io/badge/PyTorch-2.1-EE4C2C?style=for-the-badge&logo=pytorch&logoColor=white)](https://pytorch.org)
[![ONNX Runtime](https://img.shields.io/badge/ONNX_Runtime-1.19-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://tiangolo.com)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-1.35_HPA-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white)](https://kubernetes.io)
[![Terraform](https://img.shields.io/badge/Terraform-IaC-7B42BC?style=for-the-badge&logo=terraform&logoColor=white)](https://terraform.io)
[![Prometheus](https://img.shields.io/badge/Prometheus-Metrics-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)](https://prometheus.io)
[![Airflow](https://img.shields.io/badge/Apache_Airflow-DAG-017CEE?style=for-the-badge&logo=apacheairflow&logoColor=white)](https://apache.org)

## 1. Project Overview
End-to-end production MLOps architecture for automated training, ONNX INT8 optimization, S3/DVC versioned artifact delivery, Kubernetes orchestration, observability, A/B testing, and closed-loop drift-triggered retraining of a credit scoring neural network.

## 2. Business Problem
Financial institutions require low-latency (< 50 ms) credit default risk scoring with strict model governance:
* Prevent degraded models from reaching production via automated quality & regression gates (ROC-AUC, F1, Recall).
* Ensure zero-downtime releases and cryptographically verified (SHA256) model rollouts and rollbacks.
* Detect covariate shift, concept drift, and model performance decay early to trigger automated retraining.

## 3. Architecture Overview (Closed-Loop MLOps)

```mermaid
flowchart LR
    subgraph CI_CD [CI/CD & Security Gate]
        GA[GitHub Actions<br/>Flake8 + 19 Pytest + Promtool] --> TRIVY[Trivy Gate<br/>0 HIGH/CRITICAL CVEs]
        TRIVY --> GHCR[GHCR Registry<br/>API + Frontend + Trainer SHA]
    end
    subgraph ART [S3 / DVC Versioned Delivery]
        AF[Apache Airflow DAG<br/>Train + Package Release] -->|Upload ONNX + manifest.json| S3[Object Storage S3<br/>releases/v-id/]
        S3 -->|Fetch + Verify SHA256| INIT[K8s InitContainer<br/>model-artifact-fetcher]
    end
    subgraph K8S [Kubernetes 1.35 Cluster]
        GHCR --> FE[Frontend UI<br/>Streamlit]
        GHCR --> API[FastAPI + ONNX RT<br/>A/B Champion/Candidate + HPA]
        INIT --> API
        FE --> API
    end
    subgraph OBS [Observability & Drift Detection]
        API -->|/metrics| PROM[Prometheus & Grafana<br/>6-Section Dashboard]
        API -->|Logs| LOKI[Fluent Bit -> Loki & YC Logging]
        API -->|Windows| EVID[Evidently AI<br/>Data/Concept Drift & Decay]
        EVID -->|Trigger + Cooldown| AF
    end
```

## 4. Repository Structure
* .github/workflows/ci-cd.yml - Build-once CI/CD (API+Frontend+Trainer), Trivy gate, Kind clusters & imageID rollback
* api/app.py - FastAPI service with MODEL_VERSION, SHA256 check, A/B routing & /metrics
* frontend/app.py - Standalone Streamlit UI communicating with Backend REST API
* deployment/ - Multi-stage Dockerfiles (API, Frontend, Trainer) & Kubernetes manifests (+InitContainer, HPA, NetworkPolicy)
* infrastructure/ - Modular Terraform (network, kubernetes v1.35, storage KMS, monitoring) for staging & production
* monitoring/ - Prometheus scrape configs, 6 alerts, K8s RBAC, 6-section Grafana dashboard, Fluent Bit & Evidently AI
* scripts/ - Dataset & drift scenario generators, PyTorch/ONNX training, CPU/CUDA benchmark, S3 packager, registry & Airflow DAG
* tests/ - 19 automated Pytest tests (API, Promotion, Drift, Benchmark, Integration, Closed-Loop E2E)
## 5. Model Development & Optimization
### 5.1 Dataset
Reproducible stratified synthetic credit scoring dataset (2,000 samples, 20 features) generated via scripts/data/generate_dataset.py and tracked via dvc.yaml.
### 5.2 PyTorch Architecture & Hold-Out Metrics (models/metrics.json)
3-layer MLP (20 -> 64 -> 32 -> 1, ReLU, Dropout 0.2, Sigmoid) trained with Adam and BCELoss (seed=42):
* ROC-AUC: 0.9838 | F1-Score: 0.9264 | Precision: 0.9727 | Recall: 0.8843 | Brier Score: 0.0355
### 5.3 ONNX Conversion & 5.4 INT8 Quantization
* FP32 ONNX export validated against PyTorch (max_diff = 1.19e-07).
* Dynamic INT8 quantization validated on hold-out set: FP32 ROC-AUC 0.9838 vs INT8 ROC-AUC 0.9836 (mean_abs_diff = 0.0019), reducing size by 46% (14.39 KB -> 7.71 KB).
### 5.5 Benchmark Results (models/benchmark_report.json)
Measured with 30 warmup iterations, 200 timed runs, fixed seed=42 on data/processed/validation.csv:

| Runtime / Execution Mode | Batch 1 Median | Batch 64 Median | Artifact Size | Concurrency (8 Threads, Batch 32) |
| :--- | :---: | :---: | :---: | :---: |
| PyTorch CPU (FP32) | 0.051 ms | 0.0654 ms | - | - |
| PyTorch CUDA (GPU) | skipped (no CUDA GPU) | skipped | - | - |
| ONNX Runtime CPU (FP32) | 0.012 ms | 0.0156 ms | 14.39 KB | - |
| ONNX Runtime CPU (INT8) | 0.013 ms | 0.0166 ms | 7.71 KB (-46%) | 401,398 samples/sec |

## 6. Cloud Infrastructure (Terraform)
* Yandex Cloud Managed Kubernetes v1.35 (REGULAR channel), autoscaling CPU & GPU node pools.
* Dedicated S3 state bucket (credit-scoring-tfstate-remote), KMS-encrypted private ML bucket, least-privilege IAM roles, and K8s NetworkPolicy.

## 7. Containerization & Kubernetes
* Independent multi-stage Docker images for Frontend UI, Backend API, and DVC-enabled Trainer.
* Kubernetes InitContainer (model-artifact-fetcher) downloads release artifacts from MODEL_URI, verifies MODEL_SHA256, and mounts them into emptyDir before FastAPI starts.
* RollingUpdate (maxSurge: 1, maxUnavailable: 0), /health probes, and CPU-based HPA (2 to 10 replicas).

## 8. CI/CD & Security
* Build-once pipeline pushes immutable SHA images (API, Frontend, Trainer) to GHCR after blocking Trivy scans (0 HIGH/CRITICAL CVEs).
* Ephemeral Kind staging and production-like clusters verify rollout, smoke tests, and exact container imageID restoration on rollback.

## 9. Observability
* Prometheus scrapes /metrics (A/B counters, latency, credit_scoring_validation_roc_auc), node-exporter, and kube-state-metrics (validated with promtool).
* Unified 6-section Grafana dashboard (API Health, Infrastructure, Model Monitoring, Drift & Decay, Kubernetes, Alerts).
* Fluent Bit DaemonSet with K8s RBAC and PII scrubbing forwards logs to Loki and Yandex Cloud Logging.

## 10. Drift Detection (monitoring/evidently/drift_detection.py)
* Three independent contours: Data Drift (threshold = 0.35, inject_drift=False), Concept Drift, and Model Performance Decay (evaluated only when >= 50 labels exist).
* Protected by min_window_size = 100 and a 24-hour post-promotion cooldown.

## 11. Automated Retraining (scripts/orchestration/retraining_dag.py)
1. detect_data_drift - checks Data Drift, Concept Drift, and Performance Decay via Evidently AI.
2. retrain_and_quantize_model - runs SHA-pinned Trainer Pod, pulls/commits DVC, and uploads versioned release to S3 via package_release.py.
3. validate_candidate_model - fetches manifest & ONNX from S3 URI, verifies SHA256, and evaluates hold-out metrics.
4. promote_and_register_model - enforces should_promote gates and atomically updates models/registry.json.
5. deploy_updated_api - updates MODEL_VERSION, MODEL_URI, and MODEL_SHA256 on Deployment and restarts pods.
6. verify_production_endpoint - queries http://credit-scoring-service.production.svc.cluster.local/health and asserts active model_version and model_sha256 match.
## 12. Reproducibility Guide
```bash
# 1. Run full local Pre-Commit Gate (flake8 + 19 Pytest tests + Closed-Loop DAG dry-run)
docker run --rm -e PYTHONPATH=/app -v "${PWD}:/app" credit-trainer:local sh -c "pip install -q flake8 pytest httpx prometheus-client fastapi && flake8 api/ scripts/ tests/ monitoring/ --max-line-length=120 --ignore=E501,W503 && pytest tests/ -v && python scripts/orchestration/test_dag_flow.py"

# 2. Validate Prometheus & Alerting rules with promtool
docker run --rm --entrypoint promtool -v "${PWD}/monitoring/prometheus:/etc/prometheus" prom/prometheus:latest check config /etc/prometheus/prometheus.yml
docker run --rm --entrypoint promtool -v "${PWD}/monitoring/prometheus:/etc/prometheus" prom/prometheus:latest check rules /etc/prometheus/alerts.yml

# 3. Validate Terraform IaC (Staging & Production)
docker run --rm --entrypoint sh -v "${PWD}/infrastructure:/infra" -w /infra hashicorp/terraform:1.7.5 -c "terraform fmt -check -recursive && cd environments/production && terraform init -backend=false && terraform validate"
```

## 13. Verification & Execution Proofs
### 1. Model Conversion, Validation & Quantization Benchmarks
![Stage 1 Benchmarks](docs/screenshots/stage1-benchmarks.png)
### 2. Terraform IaC Validation (Kubernetes 1.35)
![Stage 2 Terraform](docs/screenshots/stage2-terraform.png)
### 3. Kubernetes Deployment, Inference & Prometheus Metrics
![Stage 3 & 5 K8s Metrics](docs/screenshots/stage3-k8s-metrics.png)
### 4. Evidently AI Data Drift Report
![Stage 6 Drift Report](docs/screenshots/stage6-drift.png)

### 5. Closed-Loop Retraining, S3 Verification & 19 E2E Tests
![Stage 7 Closed-Loop](docs/screenshots/stage7-closed-loop.png)

## 14. Limitations & Honest Scope Notes
* Synthetic Data: Due to banking privacy regulations, models and drift scenarios use reproducible synthetic datasets (seed=42).
* Ephemeral CI Kubernetes vs Managed Cloud: CI/CD tests full rollouts, smoke tests, and container imageID rollbacks inside ephemeral Kind clusters, whereas Yandex Cloud Managed Kubernetes is validated statically via terraform fmt/validate to avoid ongoing cloud billing.
* Local S3 Object Store Mirror & Airflow Execution Mode: When running offline/in CI without cloud S3 keys, package_release.py and dag_tasks.py use a local S3-compatible mirror (s3_local_mirror/) with identical URI structure and SHA256 verification.

## 15. Conclusion
All eight MLOps lifecycle domains - from PyTorch/ONNX optimization and Terraform 1.35 IaC to Trivy-gated CI/CD, A/B serving, 3-contour drift monitoring, S3/InitContainer versioned delivery, and atomic model promotion - are implemented, tested, and reproducible.
