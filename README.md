# Industrial Deployment of Credit Scoring System (Full MLOps Cycle)

[![Live Demo](https://img.shields.io/badge/Hugging_Face-Live_Demo-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)](https://huggingface.co/spaces/DevSpecOps/mlops-credit-scoring)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyTorch](https://img.shields.io/badge/PyTorch-2.10.0%2Bcpu-EE4C2C?style=for-the-badge&logo=pytorch&logoColor=white)](https://pytorch.org)
[![ONNX Runtime](https://img.shields.io/badge/ONNX_Runtime-1.32.0-005CED?style=for-the-badge&logo=onnx&logoColor=white)](https://onnxruntime.ai)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://tiangolo.com)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-1.35_HPA-326CE5?style=for-the-badge&logo=kubernetes&logoColor=white)](https://kubernetes.io)
[![Terraform](https://img.shields.io/badge/Terraform-IaC-7B42BC?style=for-the-badge&logo=terraform&logoColor=white)](https://terraform.io)
[![Prometheus](https://img.shields.io/badge/Prometheus-Metrics-E6522C?style=for-the-badge&logo=prometheus&logoColor=white)](https://prometheus.io)
[![Airflow](https://img.shields.io/badge/Apache_Airflow-DAG-017CEE?style=for-the-badge&logo=apacheairflow&logoColor=white)](https://apache.org)

## 1. Project Overview
End-to-end production MLOps architecture for automated training, ONNX INT8 optimization, S3/DVC versioned artifact delivery, Kubernetes orchestration, observability, A/B testing, and closed-loop drift-triggered retraining of a credit scoring neural network.

## 2. Business Problem
Financial institutions require low-latency credit default risk scoring (target latency below 50 ms; end-to-end latency not independently validated) with strict model governance:
* Prevent degraded models from reaching production via automated quality & regression gates (ROC-AUC, F1, Recall).
* Ensure zero-downtime releases and cryptographically verified (SHA256) model rollouts and rollbacks.
* Detect covariate shift, concept drift, and model performance decay early to trigger automated retraining.

## 3. Architecture Overview (Closed-Loop MLOps)

```mermaid
flowchart LR
    subgraph CI_CD [CI/CD & Security Gate]
        GA[GitHub Actions<br/>Flake8 + 43 Pytest + Promtool] --> TRIVY[Blocking Trivy Gate<br/>Config + Image HIGH/CRITICAL Scans]
        TRIVY --> GHCR[GHCR Registry<br/>API + Frontend + Trainer + Airflow SHA]
    end
    subgraph ART [S3 / DVC Versioned Delivery]
        AF[Apache Airflow DAG<br/>Train + Package Release] -->|Upload ONNX + manifest.json| S3[Object Storage S3<br/>releases/v-id/]
        S3 -->|Fetch + Verify SHA256| INIT[K8s InitContainer<br/>model-artifact-fetcher]
    end
    subgraph K8S [Kubernetes Runtime]
        GHCR --> FE[Frontend UI<br/>Streamlit]
        GHCR --> API[FastAPI + ONNX RT<br/>A/B Champion/Candidate + HPA]
        INIT --> API
        FE --> API
    end
    subgraph OBS [Observability & Drift Detection]
        API -->|/metrics| PROM[Prometheus & Grafana<br/>6-Section Dashboard]
        API -->|Logs| LOKI[Fluent Bit -> Loki & YC Logging]
        AF -->|Reference/current CSV + labels| DRIFT[Evidently DataDriftPreset + SciPy supervised checks<br/>and labeled-window model evaluation]
        DRIFT -->|Retraining decision + cooldown| AF
    end
```

## 4. Repository Structure
* .github/workflows/ci-cd.yml - Build-once CI/CD (API+Frontend+Trainer+Airflow), Trivy gate, Kind clusters & imageID rollback
* api/app.py - FastAPI service with MODEL_VERSION, SHA256 check, A/B routing & /metrics
* frontend/app.py - Standalone Streamlit UI communicating with Backend REST API
* deployment/ - Multi-stage Dockerfiles (API, Frontend, Trainer) & Kubernetes manifests (+InitContainer, HPA, NetworkPolicy)
* infrastructure/ - Modular Terraform (network, kubernetes v1.35, storage KMS, monitoring) for staging & production
* monitoring/ - Prometheus scrape configs and alert rules, K8s RBAC, Grafana operational dashboard, reproducible evidence exporter, Fluent Bit, Evidently DataDriftPreset and supervised SciPy drift runtime
* scripts/ - Dataset & drift scenario generators, PyTorch/ONNX training, CPU-first benchmark with optional CUDA measurements, S3 packager, registry & Airflow DAG
* tests/ - the automated Pytest suite (API, Promotion, Drift, Benchmark, Integration, Closed-Loop E2E, Orchestration Runtime, Logging Security Manifests)
## 5. Model Development & Optimization
### 5.1 Dataset
Reproducible stratified synthetic credit scoring dataset (2,000 samples, 20 features) generated via scripts/data/generate_dataset.py and tracked via dvc.yaml.
### 5.2 PyTorch Architecture & Hold-Out Metrics (models/metrics.json)
3-layer MLP (20 -> 64 -> 32 -> 1, ReLU, Dropout 0.2, Sigmoid) trained with Adam and BCELoss (seed=42):
* ROC-AUC: 0.9838 | F1-Score: 0.9264 | Precision: 0.9727 | Recall: 0.8843 | Brier Score: 0.0355
* The metrics above are the training-evaluation values recorded in `models/metrics.json`. The FP32/INT8 comparison below is recomputed by `benchmark.py` from the current `data/processed/validation.csv` and recorded separately in `models/benchmark_report.json`.
### 5.3 ONNX Conversion & 5.4 INT8 Quantization
* FP32 ONNX export validated against PyTorch (max_diff = 1.19e-07).
* Dynamic INT8 quantization evaluated on `data/processed/validation.csv` in the clean-source CPU benchmark (2026-12-26): FP32 ROC-AUC 0.9850 vs INT8 ROC-AUC 0.9848 (`mean_abs_diff=0.0015`, `max_abs_diff=0.04979`). Artifact size: 14.39 KB -> 7.90 KB (-45.1%). INT8 CPU median latency was higher than FP32 for batch 1 (0.0207 ms vs 0.0122 ms) and batch 64 (0.0309 ms vs 0.0203 ms). The evidence supports a size reduction with essentially preserved ROC-AUC, not an INT8 CPU latency improvement.
### 5.5 Benchmark Results (models/benchmark_report.json)

The reproducible CPU-only benchmark remains the portable baseline and runs in the CPU Docker Test Runner. A separate CUDA-capable Docker run measured the same committed model artifacts on the NVIDIA GeForce RTX 3060. Both reports use the same seed-42 validation dataset (2,000 rows x 20 features), 30 warmup iterations and 200 timed iterations per batch size. The CUDA report was captured on 2026-12-27 from clean source commit `40b83e9fb69e083d2631a4aa1d8f006e2cf97b3f` (`git_worktree_dirty=false`), with PyTorch `2.10.0+cu130`, CUDA `13.0`, and ONNX Runtime `1.32.0`.

| Batch | PyTorch CPU median / p95 | PyTorch CUDA median / p95 | ONNX FP32 CPU median | ONNX INT8 CPU median |
|---:|---:|---:|---:|---:|
| 1 | 0.0316 / 0.0610 ms | 0.3912 / 1.4431 ms | 0.0073 ms | 0.0105 ms |
| 16 | 0.0640 / 0.1156 ms | 0.3041 / 1.4108 ms | 0.0091 ms | 0.0121 ms |
| 64 | 0.0514 / 0.1355 ms | 0.3047 / 1.3048 ms | 0.0166 ms | 0.0267 ms |
| 256 | 0.0919 / 0.2369 ms | 0.3461 / 1.4601 ms | 0.0364 ms | 0.0624 ms |

Quantization preserves validation quality (FP32 ROC-AUC `0.9850`, INT8 `0.9848`; mean absolute probability difference `0.0015`) while reducing the ONNX artifact from `14.39 KB` to `7.90 KB` (`-45.1%`). INT8 is retained for artifact-size reduction, not latency improvement.

**Resource selection:** the tested MLP is small enough that CUDA launch/synchronization overhead dominates. PyTorch CPU is faster than PyTorch CUDA at every tested batch size, and ONNX Runtime CPU is faster still. The measured production serving recommendation for this model is therefore CPU; GPU node pools remain an infrastructure option for future larger workloads, not a claimed optimization for this model. ONNX FP32 and INT8 measurements use `CPUExecutionProvider`; no ONNX CUDA execution is claimed.

The full hardware report, p95 values, concurrency data and SHA-256 provenance are in [`docs/benchmarks/cpu-cuda-benchmark.md`](docs/benchmarks/cpu-cuda-benchmark.md) and [`docs/benchmarks/cpu-cuda-benchmark.json`](docs/benchmarks/cpu-cuda-benchmark.json). The portable CPU-only report is retained in [`docs/benchmarks/cpu-benchmark.md`](docs/benchmarks/cpu-benchmark.md) and [`docs/benchmarks/cpu-benchmark.json`](docs/benchmarks/cpu-benchmark.json).

## 6. Cloud Infrastructure (Terraform)

The infrastructure delivery model is deploy-ready Infrastructure as Code; it does not require a paid Managed Kubernetes cluster or a live `terraform apply` during local validation. Staging and production Terraform configurations are modular and validated with `fmt`, `init -backend=false`, `validate`, and Trivy. No paid cloud resources were created; Docker Desktop Kubernetes is the verified runtime environment, while the Terraform code describes the separately provisionable Yandex Cloud deployment.
* Modules cover network, storage, Kubernetes and monitoring; the Kubernetes module defines Yandex Cloud Managed Kubernetes v1.35 (REGULAR channel) with autoscaling CPU and optional GPU node pools.
* Dedicated S3 state bucket (`credit-scoring-tfstate-remote`), KMS-encrypted private ML bucket, least-privilege IAM/service accounts and K8s NetworkPolicy.

## 7. Containerization & Kubernetes
* Independent, multi-stage, digest-pinned Wolfi-based production images for Frontend UI, Backend API, and DVC-enabled Trainer. All three run as non-root UID/GID 10001.
* Kubernetes InitContainer (model-artifact-fetcher) downloads release artifacts from MODEL_URI, verifies MODEL_SHA256, and mounts them into emptyDir before FastAPI starts.
* RollingUpdate (maxSurge: 1, maxUnavailable: 0), /health probes, and CPU-based HPA (2 to 10 replicas).
* Traefik Ingress exposes the Frontend at `scoring.local` and the FastAPI backend directly at `api.scoring.local` (including `/health`, `/predict`, and `/metrics`); both routes use dedicated ClusterIP Services.
* Live Traefik Host-header smoke tests returned HTTP 200 for `scoring.local/` and for `api.scoring.local/health`, `/metrics`, and synthetic `/predict`; evidence is in [`docs/evidence/ingress-20261227/`](docs/evidence/ingress-20261227/). The test used a local port-forward and does not claim that external DNS or the Windows hosts file has been configured.
* Local Kubernetes integration validation ran on Docker Desktop Kubernetes v1.36.1 in an isolated namespace: API 2 replicas, Frontend 1 replica, and Metrics Server v0.9.1.
* HPA load test: a temporary generator with 12 workers, a 250m CPU limit, and a 128Mi memory limit sent 13,092 successful prediction requests with zero HTTP or client errors. Sampled API CPU utilization reached 234%; HPA desired replicas increased from 2 to 7. All 7 replicas became Ready during post-load convergence. After traffic stopped, HPA autonomously returned to 2/2 Ready replicas, confirmed by three consecutive stable observations.

## 8. CI/CD & Security
* Build-once pipeline publishes SHA-tagged API, Frontend, and Trainer images to GHCR. Trivy Config and image vulnerability scans are blocking gates for HIGH/CRITICAL findings.
* The latest completed local scans of the API, Frontend and Trainer production images reported 0 HIGH/CRITICAL findings. The Airflow orchestration image is now built, DagBag-validated and Trivy-scanned in the CI/release gates.
* Ephemeral Kind staging and production-like clusters verify rollout, smoke tests, and exact container imageID restoration on rollback.

## 9. Observability
* Prometheus scrapes /metrics (A/B counters, latency, credit_scoring_validation_roc_auc), node-exporter, and kube-state-metrics (validated with promtool).
* Grafana dashboard with live operational panels for API latency/throughput, A/B model traffic, infrastructure, model quality, Kubernetes and alerts, plus explicitly labeled Stage 6/7 evidence snapshots. Snapshot panels do not rerun the underlying experiments when Grafana refreshes.
* Local centralized logging is deployed and verified on Docker Desktop Kubernetes: Fluent Bit `5.2.2` tails container logs, enriches Kubernetes metadata, removes common credential fields and forwards to Loki. A LogQL query filtered by the `namespace="default"` stream label and returned live API `/health` records; pod, container and node identifiers are retained as structured metadata. This is a local integration profile only: Loki uses a pinned `4.0.0-rc.7` preview image because the then-current stable `3.7.11` image failed the HIGH/CRITICAL Trivy gate; Loki storage is ephemeral `emptyDir` (1 GiB), with seven-day retention configuration. It is not production storage or a stable production image. See [`docs/observability/local-centralized-logging.md`](docs/observability/local-centralized-logging.md). The separate Yandex Cloud Logging output in the legacy cloud config is not enabled by this local overlay and was not tested.
* Loki Ruler log alert integration was exercised in a dedicated `mlops-observability-test` namespace: a synthetic `ERROR` record was ingested, queried through a provisioned Grafana Loki datasource, evaluated by LogQL, and observed as `firing` in Loki Ruler and Alertmanager API. The primary monitoring Grafana was left untouched because its existing database password did not match the Kubernetes Secret; no password reset or database wipe was attempted. The configured Alertmanager receiver is `null`, so external notifications are not claimed. The main Loki Ruler/rule configuration is present in `monitoring/logging/loki-local.yaml` but was not rolled out to the existing Loki Pod because its TSDB is an ephemeral `emptyDir` and a restart would discard current local log history. See [`docs/observability/local-centralized-logging.md`](docs/observability/local-centralized-logging.md).


### Reproducible live observability run

The evidence exporter and Grafana dashboard can be recreated from the repository manifests:

```powershell
kubectl apply -k monitoring/evidence-exporter
kubectl apply -k monitoring/grafana
```

After the local `default` namespace API deployment and Prometheus/Grafana stack are Ready, run:

```powershell
.\scripts\validation\run-live-observability.ps1
```

The live runner discovers the actual prediction endpoint from the deployed API OpenAPI document, inspects the API `/metrics` exposition, sends 120 synthetic HTTP prediction requests through `credit-scoring-service`, verifies live Prometheus inference-rate/latency/A-B series and loaded alert rules, updates the tracked dashboard JSON, and opens Grafana. It refuses to present the run as successful if requests fail, the live histogram or namespace series cannot be found, or fewer than two model series are observed. The traffic is synthetic local validation, not customer or paid-cloud production traffic.

The Stage 6 and Stage 7 panels are evidence snapshots from the latest verified drift report and isolated local E2E JUnit result. They are deliberately labeled as snapshots: a Grafana refresh does not rerun drift detection, retraining, promotion, or rollback.

## 10. Drift Detection

The runtime implementation is `monitoring/airflow_drift.py`; `monitoring/evidently/drift_detection.py` is a compatibility wrapper that re-exports the runtime functions.

* Covariate drift: per-feature two-sample Kolmogorov-Smirnov tests (`p < 0.05`) across the 20 model features; the drifted-feature share is compared with the configured 0.35 threshold.
* Labeled-window evaluation requires at least 50 labeled rows and evaluates target-distribution shift plus Champion ROC-AUC, F1, precision, recall and Brier score. Binary/categorical targets use chi-square testing; continuous targets use KS testing.
* The drift check requires at least 100 rows. Retraining is requested when the drift-share threshold is met, target/concept shift is detected, or the ROC-AUC drop exceeds 0.05. The caller controls `cooldown_hours`; the direct function default is 0 hours.

## 11. Automated Retraining (scripts/orchestration/retraining_dag.py)

The Airflow production image is built and the DAG is imported through Airflow DagBag in CI and the local Release Gate. The isolated local integration profile has now completed two real Airflow 3.4.1 scheduler-created DagRuns in namespace `mlops-airflow-test`; both completed all six TaskInstances successfully. The latest run, `airflow-integration-20261227182307`, used a fresh unique SeaweedFS S3 bucket, retrained and promoted `v20261227-3f87facb`, deployed it to the isolated API, and verified the API health version/SHA against the S3 Champion registry. Its sanitized, committed evidence is in [`docs/evidence/airflow-integration-20261227/`](docs/evidence/airflow-integration-20261227/). The earlier run `airflow-integration-20261227092702` remains available under `artifacts/test-results/airflow-integration/20261227-092702/` when retained locally. The profile uses LocalExecutor/SQLite, is manual-only (`schedule=None`), pauses the DAG after validation, and does not touch production resources. It validates the local scheduler and Kubernetes/S3 orchestration path; it is not a production Airflow topology or managed-cloud deployment.
1. detect_data_drift - executes Evidently DataDriftPreset for feature distributions and uses the companion SciPy runtime for supervised target shift, Champion performance decay and the retraining decision.
2. retrain_and_quantize_model - runs SHA-pinned Trainer Pod, pulls/commits DVC, and uploads versioned release to S3 via package_release.py.
3. validate_candidate_model - fetches manifest & ONNX from S3 URI, verifies SHA256, and evaluates hold-out metrics.
4. promote_and_register_model - enforces should_promote gates and atomically updates models/registry.json.
5. deploy_updated_api - updates MODEL_VERSION, MODEL_URI, and MODEL_SHA256 on Deployment and restarts pods.
6. verify_production_endpoint - queries http://credit-scoring-service.production.svc.cluster.local/health and asserts active model_version and model_sha256 match.
## 12. Reproducibility Guide

### One-command local reproducibility (Windows PowerShell)

Prerequisite: Docker Desktop with Linux containers enabled.

From the repository root, run:

```powershell
.\scripts\validation\run-all.ps1
```

The runner builds or reuses the project test image, creates a disposable
network-isolated Docker workspace, checks dependencies, runs Flake8,
validates YAML and model integrity, executes a reproducible drift scenario,
and runs the complete Pytest suite, including the Closed-Loop E2E test.

S3 operations use the local mirror. No external S3 credentials, paid cloud
resources, or live Kubernetes deployment are required for this validation.

JUnit XML, individual gate logs, Drift HTML/JSON and a machine-readable
summary are stored under `artifacts/test-results/<execution-id>/`.
Generated test results are excluded from Git.

This local validation complements, but does not replace, the separate
GitHub Actions security, Terraform and Kubernetes deployment gates.

```bash
# 1. Build the reproducible Docker Test Runner and run Python quality checks.
docker build --file deployment/docker/Dockerfile.test --tag credit-scoring-test:local .

# Verify Python dependency consistency.
docker run --rm credit-scoring-test:local python -m pip check

# Run Flake8.
docker run --rm credit-scoring-test:local flake8 api/ scripts/ tests/ monitoring/ --max-line-length=120 --ignore=E501,W503

# Run the complete Pytest suite.
docker run --rm credit-scoring-test:local python -m pytest tests/ -v

# Each execution writes its own JUnit XML and gate logs under artifacts/test-results; generated results are excluded from Git.

# 2. Validate Prometheus & Alerting rules with promtool
docker run --rm --entrypoint promtool -v "${PWD}/monitoring/prometheus:/etc/prometheus" prom/prometheus:v3.16.0 check config /etc/prometheus/prometheus.yml
docker run --rm --entrypoint promtool -v "${PWD}/monitoring/prometheus:/etc/prometheus" prom/prometheus:v3.16.0 check rules /etc/prometheus/alerts.yml

# 3. Validate Terraform IaC (Staging & Production)
# Reproducible Terraform CLI: pinned Docker version 1.7.5.
# Also validated locally with Terraform v1.17.3.
docker run --rm --entrypoint sh \
  -v "${PWD}/infrastructure:/infra" \
  -w /infra \
  hashicorp/terraform:1.7.5 -c '
    set -eu
    terraform fmt -check -recursive
    terraform -chdir=environments/staging init -backend=false -input=false -lockfile=readonly
    terraform -chdir=environments/staging validate
    terraform -chdir=environments/production init -backend=false -input=false -lockfile=readonly
    terraform -chdir=environments/production validate
  '
```

### Final local release/security gate (Windows PowerShell)

Prerequisites: Git, Docker Desktop using Linux containers, PowerShell 7+, and `kubectl` configured for the local `docker-desktop` context. The API and Frontend production images must already be built and deployed locally as `credit-api:v3` and `credit-frontend:v1`; the gate builds the Trainer image from its tracked Dockerfile.

No host installation of Trivy, Prometheus `promtool`, or Terraform is required. The gate uses pinned Docker tools:

- `aquasec/trivy:0.77.0` for blocking HIGH/CRITICAL configuration and image scans. The Trivy container mounts the repository read-only and mounts the Docker Engine socket only for scanning local images. Trivy is deliberately not included in the API, Frontend, or Trainer runtime images.
- `prom/prometheus:v3.16.0` for `promtool` validation of standalone Prometheus config/rules and the Kubernetes `PrometheusRule` groups.
- `hashicorp/terraform:1.7.5` for formatting and staging/production validation without `terraform apply`.

Run from the repository root:

```powershell
.\scripts\validation\run-release-gate.ps1
```

The gate runs the isolated Python reproducibility suite, security scans, Terraform validation, Prometheus checks, and local Kubernetes checks. Reports are written to `artifacts/test-results/release-gate/`. It does not commit or push changes and does not provision cloud infrastructure.

GitHub Actions independently runs the blocking Trivy Config and API/Frontend/Trainer image scans using `aquasecurity/trivy-action`, then proceeds to ephemeral Kind staging and production-like deployment checks. The GitHub Actions result is the CI verification the reviewer can inspect after the project is pushed.
## 13. Verification & Execution Proofs
### 1. Model Conversion, Validation & Quantization Benchmarks
![Stage 1 Benchmarks](docs/screenshots/stage1-benchmarks.png)
### 2. Terraform IaC Validation (Kubernetes 1.35)
![Stage 2 Terraform — evidence 1](docs/screenshots/stage2-terraform_1.png)
![Stage 2 Terraform — evidence 2](docs/screenshots/stage2-terraform_2.png)
### 3. Kubernetes Deployment, Inference & Prometheus Metrics
The following screenshots document the isolated local Kubernetes integration validation in `mlops-local-gate-20261219`. They are integration-test evidence; the final local release was subsequently rolled out in `default` and is documented separately under Stage 4.

![Stage 3 — Kubernetes workloads](docs/screenshots/stage3-1-k8s-workloads.png)
![Stage 3 — Service and HPA](docs/screenshots/stage3-2-service-hpa.png)
![Stage 3 — Model inference](docs/screenshots/stage3-3-model-inference.png)
![Stage 3 — Prometheus validation](docs/screenshots/stage3-4-prometheus-validation.png)

### Stage 4. Live Observability on the Final Local Release (2026-12-20)

The final application release was rolled out and verified in the existing `default` namespace on Docker Desktop Kubernetes v1.36.1. No paid cloud infrastructure was created or used.

- **Application deployment:** two API replicas and one Frontend replica are Ready. The API Service has two Ready EndpointSlice addresses.
- **Model integrity:** both API replicas independently verified the Champion ONNX INT8 artifact with SHA256 `69e39292815ef4caeb45e8dc895ec20ab13b034149f8f3c5b999542447a23176`. Both Champion and Candidate models report as loaded.
- **Runtime security:** API and Frontend containers run as non-root UID/GID 10001 with read-only root filesystems and restricted privilege escalation.
- **Inference verification:** 120 POST requests were sent through the Kubernetes API Service. All 120 returned HTTP 200. The responses identified 96 Champion and 24 Candidate predictions, consistent with the configured 80/20 A/B split. All responses in this synthetic test returned `APPROVE`.
- **Prometheus:** both current API replicas were discovered and reported `up=1`. Prediction and inference-latency series were collected from both replicas for both model variants. The validation ROC-AUC metric reported by each replica was 0.985.
- **Grafana:** version 13.3.2, database health `ok`, and the Prometheus datasource configured as the default datasource. The dashboard contains six core operational panels, one additional live inference-throughput panel, and seven clearly labeled Stage 6/7 evidence-snapshot panels.
- **Alerting:** all eight `credit_scoring_alerts` rules were loaded and had health `ok`. They were `inactive` during verification because no alert condition was firing.

**Test-data limitation:** the 120 inference requests used a synthetic feature vector built from the deployed `StandardScaler.mean_`, not real customer applications or a held-out evaluation dataset. The 96/24 distribution demonstrates routing and metric collection; it is not evidence of model accuracy, fairness, business effectiveness, or production capacity. The all-`APPROVE` result must be interpreted within this synthetic test only.

### Stage 6 — Drift Detection Evidence

The recorded 400-row labeled synthetic window evaluated seven of 20 features as drifted (`p < 0.05`), for a drift share of 0.35 against the configured 0.35 threshold. Champion ROC-AUC changed from 0.9850 to 0.9793 on that window, and the report set `retraining_required=true`; these are recorded evidence values, not continuously recomputed live telemetry. The 2026-12-19 report predates the current Evidently integration and remains historical. The current Evidently DataDriftPreset path and native HTML/JSON snapshot persistence are validated by `test_airflow_drift_runs_evidently_and_writes_native_snapshots`. In the live Airflow integration run, the drift branch used the explicit synthetic-drift test trigger so the full downstream orchestration could be exercised deterministically; it is not claimed as a live Evidently measurement on production data.

### Stage 7 — Closed-Loop Retraining, S3 Verification & Automated Test Coverage
The test `test_end_to_end_closed_loop_v1_to_v2_and_rollback` verifies the local v1 baseline, drift trigger, v2 candidate training/validation, release promotion, SHA-256-checked artifact fetch, API health version checks, and rollback to v1. The latest live local Airflow integration run `airflow-integration-20261227182307` completed all six real TaskInstances: `detect_data_drift`, `retrain_and_quantize_model`, `validate_candidate_model`, `promote_and_register_model`, `deploy_updated_api`, and `verify_production_endpoint`. Baseline `airflow-integration-baseline` was replaced by Champion `v20261227-3f87facb`; API health and the S3 Champion registry both reported SHA-256 `7796852fe217987b84f8ef58dea27d08c35041b70d4146de1286370656542b8f`. The sanitized run, task, API and registry evidence is committed under [`docs/evidence/airflow-integration-20261227/`](docs/evidence/airflow-integration-20261227/). This was a real local Airflow scheduler and KubernetesPodOperator execution in an isolated namespace, not a production Airflow deployment or a paid managed-cloud run.

The integrated Grafana capture combines current API telemetry with the Stage 6 and Stage 7 evidence snapshots:

![Stage 6 + Stage 7 — integrated Grafana evidence](docs/screenshots/stage6-stage7-grafana.png)

### 8. Local Kubernetes HPA Autoscaling (2026-12-20)

The following results were collected from a bounded load test in the isolated local Kubernetes namespace:

| Measurement | Observed result |
| :--- | :--- |
| Initial API replicas | 2 |
| Load generator concurrency | 12 workers |
| Load generator resource limit | 250m CPU / 128Mi memory |
| Successful prediction requests | 13,092 |
| HTTP errors / other client errors | 0 / 0 |
| Maximum sampled HPA CPU utilization | 234% of requested CPU |
| Maximum HPA desired replicas | 7 |
| Ready replicas during post-load convergence | 7/7 |
| Final state after automatic scale-in | 2/2 Ready |
| Final ready API Service endpoints | 2 |

The HPA test demonstrated autonomous scale-out and scale-in. While load was active, sampled HPA CPU utilization reached 234% and the desired replica count increased to 7. The Deployment completed convergence to 7 Ready replicas after the generator stopped. With traffic removed, the HPA returned to its minimum of 2 replicas; three consecutive observations 15 seconds apart confirmed the stable final state.

This was a local single-node integration/load test, not a production capacity benchmark.
## 14. Limitations & Honest Scope Notes

### Airflow deployment and data-source scope

Airflow is an external orchestration control plane. Its production scheduler and workers are not provisioned by the Terraform configuration in this repository. The local integration profile can start a temporary Airflow 3.4.1 standalone runtime inside the dedicated `mlops-airflow-test` namespace; this does not change the production/cloud provisioning scope. Kubernetes infrastructure and supporting resources are provisioned separately.

The scheduled retraining workflow operates on the data and DVC state made available to it. A production upstream data-ingestion service that continuously supplies fresh observations is outside the scope of this project. The demonstration workflow uses a seeded dataset; scheduled execution alone must not be interpreted as proof of continuous production data ingestion.

* Synthetic Data: Due to banking privacy regulations, models and drift scenarios use reproducible synthetic datasets (seed=42).
* Ephemeral CI Kubernetes vs Managed Cloud: CI/CD tests full rollouts, smoke tests, and container imageID rollbacks inside ephemeral Kind clusters, whereas Yandex Cloud Managed Kubernetes v1.35 is validated statically via terraform fmt/validate to avoid ongoing cloud billing. The separate local integration test ran on Docker Desktop Kubernetes v1.36.1.
* Local Metrics Server used --kubelet-insecure-tls solely for the isolated Docker Desktop test cluster. This TLS verification bypass is not a production configuration.
* Local S3 Object Store Mirror & Airflow Execution Mode: When running offline/in CI without cloud S3 keys, package_release.py and dag_tasks.py use a local S3-compatible mirror (s3_local_mirror/) with identical URI structure and SHA256 verification.

## 15. Conclusion
All eight MLOps lifecycle domains - from PyTorch/ONNX optimization and Terraform 1.35 IaC to Trivy-gated CI/CD, A/B serving, 3-contour drift monitoring, S3/InitContainer versioned delivery, and atomic model promotion - are implemented, tested, and reproducible.

## Incident Response

Operational response procedures for service outage, latency, restarts, model degradation, drift-triggered retraining and rollback are documented in [the incident response runbook](docs/runbooks/incident-response.md).
