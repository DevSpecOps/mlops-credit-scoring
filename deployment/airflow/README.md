# Airflow runtime integration

Airflow is an external control-plane component for this repository. Terraform creates the Yandex Cloud network, storage and Managed Kubernetes cluster; it does not install an Airflow deployment. Use the custom Airflow 3.4.1 image below for the DAG processor, scheduler and workers so the PythonOperator tasks have the DVC, ONNX Runtime and S3 dependencies used by this project. Airflow feature drift uses Evidently DataDriftPreset 0.7.23; SciPy handles supervised target-shift and model-performance checks.

## Build the Airflow image

From the repository root:

```powershell
docker build --progress=plain -f deployment/docker/Dockerfile.airflow -t credit-scoring-airflow:3.4.1 .
docker run --rm --entrypoint python credit-scoring-airflow:3.4.1 -c "from airflow.sdk import DAG; from airflow.providers.standard.operators.python import PythonOperator, ShortCircuitOperator; from airflow.providers.cncf.kubernetes.operators.pod import KubernetesPodOperator; import kubernetes; print('Airflow SDK/provider imports OK; Kubernetes client:', kubernetes.__version__)"
docker run --rm --entrypoint python credit-scoring-airflow:3.4.1 -c "import pandas, evidently; from evidently import Report; from evidently.presets import DataDriftPreset; print('Pandas:', pandas.__version__, 'Evidently:', evidently.__version__)"
docker run --rm --entrypoint python credit-scoring-airflow:3.4.1 -c "from airflow.dag_processing.dagbag import DagBag; b=DagBag(dag_folder='/opt/airflow/project/scripts/orchestration', safe_mode=True); print('DAGs:', list(b.dags)); print('Import errors:', b.import_errors); assert 'credit_scoring_retraining' in b.dags and not b.import_errors"
```

Publish it to a registry accessible by the Airflow deployment and configure both scheduler and workers to use it. The image contains the DAG under `scripts/orchestration`, the project modules, only the non-secret `.dvc/config`, and a minimal Git snapshot. It intentionally does not contain credentials or DVC data objects. The legacy Evidently 0.4.11 release required Pydantic<2 and was incompatible with Airflow 3.4.1's Pydantic 2 dependency set. The Airflow runtime pins Evidently 0.7.23 and pandas 3.0.6: Evidently 0.7.23 imports a pandas private API removed in pandas 3.1 (upstream issue evidentlyai/evidently#1974), so the compatible pandas release is pinned explicitly for reproducibility. The Docker build now smoke-tests the Evidently and DataDriftPreset imports in addition to `pip check`. Evidently DataDriftPreset performs per-feature KS drift analysis and writes native HTML/JSON snapshots, while SciPy remains responsible for supervised target-shift and model-performance checks. The monitoring runtime also pins Evidently 0.7.23. The Airflow image installs Airflow core with the official release constraints first, then installs project dependencies and the separately versioned Kubernetes provider while pinning Airflow core to 3.4.1. The versions are taken from the official Airflow 3.4.1/Python 3.11 constraints: Kubernetes provider 12.0.0, Standard provider 1.22.1, and Python client 37.0.3. Airflow 3.4.1 officially supports Kubernetes 1.35.

## Kubernetes access

Create the `production` namespace first, then apply:

```powershell
kubectl apply -f deployment/airflow/rbac.yaml
```

Configure the Airflow scheduler/workers to use ServiceAccount `airflow-worker` in namespace `airflow`, and configure the Airflow Kubernetes connection `kubernetes_default` to use in-cluster credentials. If Airflow runs outside this cluster or uses a different Kubernetes identity, bind the `airflow-kpo` Role to that identity instead.

The RBAC manifest creates both `production` and `airflow` namespaces. The DAG creates task Pods in namespace `production`:

- `airflow-trainer` runs the DVC/Trainer task;
- `airflow-deployer` can patch only Deployment `credit-scoring-api` and observe rollout state;
- `airflow-verifier` only calls the internal health endpoint.

## Required Airflow Variables

Create these Variables in the Airflow metadata store. Enter the secret values through the Airflow UI or a configured Secrets Backend; do not commit them to Git. The PythonOperator tasks read these Variables inside the Airflow worker. The Trainer Kubernetes Pod does **not** receive rendered secret values from Jinja; it references the S3-only Kubernetes Secret `scoring-s3-credentials` through `env_from`. The API key remains in the separate `scoring-api-secrets` Secret and is never injected into Trainer.

| Variable | Required | Example / purpose |
|---|---:|---|
| `trainer_image_tag` | yes | Full 40-character Git SHA of the Trainer image pushed to GHCR |
| `s3_access_key` | yes | Yandex Object Storage access key |
| `s3_secret_key` | yes | Yandex Object Storage secret key |
| `s3_bucket` | yes | `credit-scoring-mlops-production-bucket` |
| `s3_region` | no | Defaults to `ru-central1` |
| `s3_endpoint_url` | no | Defaults to `https://storage.yandexcloud.net` |

`trainer_image_tag` must point to an image that already exists in GHCR. Updating this Variable after a successful CI build is the release hand-off between GitHub Actions and the external Airflow instance.

Enable the DAG only after the DVC remote has been seeded with the initial data/model snapshot and its lockfile. The repository demo generator uses a fixed random seed and produces a reproducible synthetic `current.csv`; a weekly schedule alone therefore does not create new production observations or guarantee drift. For a live deployment, an upstream ingestion job must refresh `data/processed/current.csv` and publish a new DVC snapshot/lockfile before this detector runs. That external data-ingestion step is not provisioned by this repository. The Trainer command performs `dvc repro --force`, commits the generated `dvc.lock` inside its ephemeral Git context (only when changed), runs `dvc push`, and publishes the lockfile to `s3://<bucket>/dvc-state/dvc.lock`. The Airflow worker downloads that exact lockfile, registers it in its own minimal Git context, and pulls the reference/current/validation datasets plus `models/latest_manifest.json`. The latter is a DVC-tracked output. `models/metrics.json` is configured as `cache: false`, so it is deliberately not treated as a DVC-pull asset. Drift evaluation loads `model_quantized.onnx`, `scaler.pkl`, and `metrics.json` from the active Champion's immutable S3 release; this prevents a rejected Candidate from being mistaken for the deployed model.

For the first seed, build/pull the Trainer image and run it once with valid S3 credentials and the production settings (`S3_STORAGE_MODE=s3`, `MLOPS_ENVIRONMENT=production`). Example PowerShell invocation (the keys are read from the current shell environment and are not printed):

```powershell
docker run --rm `
  -e S3_BUCKET=credit-scoring-mlops-production-bucket `
  -e S3_ACCESS_KEY -e S3_SECRET_KEY `
  -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY `
  -e AWS_DEFAULT_REGION=ru-central1 `
  -e S3_ENDPOINT_URL=https://storage.yandexcloud.net `
  -e S3_STORAGE_MODE=s3 `
  -e MLOPS_ENVIRONMENT=production `
  credit-scoring-trainer:<tag>
```

Do not enable the DAG until both `dvc-state/dvc.lock` and `models/latest_manifest.json` are available through DVC/S3. The first drift check uses that seeded release as the baseline until the first Champion is registered.

The DAG limits concurrent runs to one because the Champion registry is persisted as `models/registry.json` in the same S3 bucket. This keeps state consistent when Airflow tasks run on different workers.

## API runtime secret

Provision two Kubernetes Secrets in namespace `production` before enabling the Trainer Pod or promoting an `s3://` release. Keep API authentication separate from object-storage credentials:

```powershell
kubectl create secret generic scoring-api-secrets -n production `
  --from-literal=API_KEY="$env:API_KEY" `
  --dry-run=client -o yaml | kubectl apply -f -

kubectl create secret generic scoring-s3-credentials -n production `
  --from-literal=S3_ACCESS_KEY="$env:S3_ACCESS_KEY" `
  --from-literal=S3_SECRET_KEY="$env:S3_SECRET_KEY" `
  --dry-run=client -o yaml | kubectl apply -f -
```

The API Deployment references both Secrets as optional so ephemeral Kind tests can run with local model artifacts. The Trainer KPO references only `scoring-s3-credentials` as required; it never receives `API_KEY`. In production, create both Secrets before enabling the DAG. The repository ships examples only, not live credentials. The deploy task uses the shell-enabled `alpine/kubectl:1.35.3` image (the upstream `registry.k8s.io/kubectl` image is distroless and cannot run the DAG’s `sh -c` wrapper). It patches `scoring-api-config` (not only the Deployment container environment), so both the model-fetch initContainer and API container receive the promoted release URI and digest on the next rollout.

## Operational note

The Airflow PythonOperator tasks run in the custom Airflow worker image and resolve credentials from Airflow Variables at task runtime. Configure the Airflow scheduler and worker environment with MLOPS_ENVIRONMENT=production and S3_STORAGE_MODE=s3. These settings make S3 credentials mandatory and prevent local-mirror fallback in production. The Trainer Pod receives only `S3_ACCESS_KEY` and `S3_SECRET_KEY` through the `scoring-s3-credentials` Kubernetes Secret reference (`env_from`), not as literal values rendered into its Pod spec. The API authentication key is isolated in `scoring-api-secrets` and is not injected into Trainer. The two runtime containers do not inherit one another's environment.

## GHCR image access

The Trainer image is referenced by the full commit SHA in the `trainer_image_tag` Airflow Variable. If the GHCR package is private, create an `imagePullSecret` in namespace `production` and attach it to the `airflow-trainer` and `airflow-verifier` ServiceAccounts. If the package is public, no pull Secret is required. Do not store a GitHub token in the repository.
