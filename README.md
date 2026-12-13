# Industrial Deployment of Credit Scoring System (Full MLOps Cycle)

[![Python 3.11](https://shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyTorch](https://shields.io/badge/PyTorch-2.1-EE4C2C?style=for-the-badge&logo=pytorch&logoColor=white)](https://pytorch.org)
[![ONNX Runtime](https://shields.io/badge/ONNX_Runtime-1.19-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai)
[![FastAPI](https://shields.io/badge/FastAPI-0.104-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://tiangolo.com)
[![Docker](https://shields.io/badge/Docker-Multi--stage-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://docker.com)
[![Kubernetes](https://shields.io/badge/Kubernetes-HPA-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white)](https://kubernetes.io)
[![Terraform](https://shields.io/badge/Terraform-IaC-7B42BC?style=for-the-badge&logo=terraform&logoColor=white)](https://terraform.io)
[![Prometheus](https://shields.io/badge/Prometheus-Metrics-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)](https://prometheus.io)
[![Airflow](https://shields.io/badge/Apache_Airflow-DAG-017CEE?style=for-the-badge&logo=apacheairflow&logoColor=white)](https://apache.org)

Production-grade MLOps architecture for automated training, optimization, deployment, observability, and drift-triggered retraining of a neural network credit scoring model.

## Key Features & Engineering Highlights

* **High-Performance Model Serving:** PyTorch neural network converted to ONNX and dynamically quantized (INT8), achieving up to **19x faster CPU inference** and **~50% smaller artifact footprint** served via FastAPI.
* **Infrastructure as Code (IaC):** Modular Terraform configuration (`network`, `kubernetes`, `storage`, `monitoring`) supporting `staging` and `production` environments with S3 remote state locking.
* **Resilient Kubernetes Orchestration:** Zero-downtime `RollingUpdate` strategy, liveness/readiness health probes, ConfigMap/Secret management, Ingress routing, and CPU-based Horizontal Pod Autoscaler (`HPA`).
* **Automated CI/CD & Security:** Multi-stage GitHub Actions workflow featuring automated code linting, model validation, container builds, and **Trivy** vulnerability scanning.
* **Full-Stack Observability & Self-Healing:** Real-time `/metrics` exposition for Prometheus & Grafana, automated covariate shift detection via **Evidently AI**, and a weekly **Apache Airflow** DAG for closed-loop model retraining.

## Architecture Overview

```mermaid
flowchart LR
    subgraph CI_CD [CI/CD & Security]
        GA[GitHub Actions<br/>Lint & Trivy Scan] --> CR[Container Registry<br/>Multi-stage Images]
    end

    subgraph K8S [Kubernetes Cluster]
        CR --> API[FastAPI + ONNX RT<br/>INT8 Quantized + HPA]
    end

    subgraph OBS [Observability & Retraining]
        API -->|/metrics| PROM[Prometheus & Grafana<br/>Metrics & Alerts]
        API -->|Inference Logs| EVID[Evidently AI<br/>Data Drift Monitor]
        EVID -->|Drift > Threshold| AF[Apache Airflow DAG<br/>Auto-Retraining]
        AF -.->|Deploy New Model| API
    end

    style API fill:#1f6feb,stroke:#58a6ff,color:#fff
    style EVID fill:#8957e5,stroke:#bc8cff,color:#fff
    style AF fill:#238636,stroke:#3fb950,color:#fff
```

## Stage 1: Model Optimization & Benchmark Results

The PyTorch MLP model (`20 -> 64 -> 32 -> 1`) was exported to ONNX and optimized using dynamic INT8 quantization (`onnxruntime.quantization`).

| Runtime / Format | Batch Inference Latency (100 samples, CPU) | Artifact Size | Speedup vs PyTorch |
| :--- | :--- | :--- | :--- |
| **PyTorch (FP32)** | 0.57 ms | — | 1.0x |
| **ONNX Runtime (FP32)** | 0.03 ms | 14.29 KB | **19.0x** |
| **ONNX Runtime (INT8 Quantized)** | 0.04 ms | **7.27 KB** (-49%) | **14.25x** |

*Engineering note:* Converting to ONNX Runtime yields a 19x speedup on CPU. Dynamic INT8 quantization reduces model footprint by nearly 50%, while dequantization overhead keeps latency comparable on compact MLP layers.

## Project Structure

    mlops-credit-scoring/
    ├── .github/workflows/       # Multi-stage CI/CD with Trivy security scanning
    ├── api/                     # FastAPI inference service with Prometheus metrics
    ├── deployment/
    │   ├── docker/              # Multi-stage Dockerfiles (trainer & lightweight API)
    │   └── kubernetes/          # Deployment, Service, Ingress, ConfigMap, Secret, HPA
    ├── docs/screenshots/        # Verification screenshots across MLOps stages
    ├── infrastructure/
    │   ├── modules/             # Modular Terraform (network, kubernetes, storage, monitoring)
    │   └── environments/        # Staging & Production IaC with S3 remote state
    ├── monitoring/
    │   ├── prometheus/          # Scrape configs & alerting rules
    │   ├── grafana/             # Production dashboard JSON
    │   ├── evidently/           # Covariate drift detection script
    │   └── RUNBOOK.md           # Incident response procedures
    └── scripts/
        ├── model_training/      # PyTorch training, ONNX export, validation & benchmarks
        └── orchestration/       # Apache Airflow automated retraining DAG

## Quick Start (Local Verification)

1. **Train, Convert & Benchmark Model (Docker):**

       docker build -t credit-trainer:local -f deployment/docker/Dockerfile.trainer .
       docker run --rm -v "${PWD}/models:/app/models" credit-trainer:local

2. **Validate Terraform Infrastructure (Docker):**

       docker run --rm --entrypoint sh -v "${PWD}/infrastructure:/infra" -w /infra/environments/production hashicorp/terraform:1.7.5 -c "terraform init -backend=false && terraform validate"

3. **Build & Deploy Inference API to Kubernetes:**

       docker build -t credit-api:v2 -f deployment/docker/Dockerfile.api .
       kubectl apply -f deployment/kubernetes/
       kubectl get pods,svc,hpa

4. **Run Data Drift Detection Report:**

       docker run --rm -v "${PWD}/monitoring:/app/monitoring" credit-trainer:local python monitoring/evidently/drift_detection.py

## Verification & Execution Proofs

### 1. Model Conversion, Validation & Quantization Benchmarks (Stage 1)
![Stage 1 Benchmarks](docs/screenshots/stage1-benchmarks.png)

### 2. Terraform IaC Validation (Stage 2)
![Stage 2 Terraform](docs/screenshots/stage2-terraform.png)

### 3. Kubernetes Deployment, Inference & Prometheus Metrics (Stages 3 & 5)
![Stage 3 & 5 K8s Metrics](docs/screenshots/stage3-k8s-metrics.png)

### 4. Evidently AI Data Drift Report (Stage 6)
![Stage 6 Drift Report](docs/screenshots/stage6-drift.png)


