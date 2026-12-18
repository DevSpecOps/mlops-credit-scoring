# MLOps Credit Scoring — consolidated Airflow/Trainer fix pack

This pack consolidates the remaining runtime fixes identified during the review. It is designed for the current local working tree: it **backs up every replaced file**, does not touch `.dvc/config`, does not run Git, does not delete the stash, and does not run DVC against the remote.

## Included fixes

1. **Trainer image / DVC SCM:** installs Git and creates a minimal in-image Git snapshot. DVC no longer depends on mounting the developer's `.git` directory into the Trainer Pod. It uses the already-tested `requirements-trainer.txt` pins.
2. **Airflow worker runtime:** adds a dedicated custom Airflow image with the DVC/S3, ONNX Runtime and Kubernetes provider packages required by the PythonOperator/KubernetesPodOperator code. Airflow drift evaluation uses SciPy tests; Evidently stays in the monitoring runtime to avoid the legacy Pydantic<2 dependency conflict.
3. **Credentials:** Airflow Python tasks resolve S3 credentials from Airflow Variables at task runtime. Trainer Pods reference a dedicated `scoring-s3-credentials` Secret instead of placing rendered credentials in the Pod spec; the API authentication key stays in a separate `scoring-api-secrets` Secret. Production execution fails rather than silently falling back to a local mirror.
4. **Champion correctness and registry persistence:** the Champion registry is synchronised to `models/registry.json` in S3. Drift evaluation restores the active Champion's immutable release rather than using the most recent (possibly rejected) candidate. DVC pulls only the three datasets and the DVC-tracked `models/latest_manifest.json`; `models/metrics.json` is `cache: false` and is loaded from the Champion release. `max_active_runs=1` prevents overlapping promotion writes.
5. **Kubernetes permissions:** adds separate ServiceAccounts and least-privilege Roles for Airflow's KPO worker and the one Pod allowed to patch `credit-scoring-api`.
6. **API Secret safety and deployment correctness:** backs up and removes the checked-in dummy S3 Secret or API Secret manifest from the Kubernetes apply directory; real credentials are provisioned out-of-band. Kind can run with an optional Secret; production S3-backed rollout requires separately provisioned `scoring-api-secrets` and `scoring-s3-credentials` Secrets. The deploy task patches the shared ConfigMap so both the initContainer and API container receive the newly promoted release.
7. **Security gate coverage:** the installer adds a blocking Trivy scan for the Trainer image to the existing CI workflow, using the already defined GHCR image name.

## Apply safely

1. Extract this archive into the repository root, so `apply-fixpack.ps1` sits beside `.git`.
2. Run:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\apply-fixpack.ps1
```

The script stores previous versions in `.mlops-fix-backup\<timestamp>`. It also inserts a blocking Trainer-image Trivy scan into `.github/workflows/ci-cd.yml` for non-PR pushes (the Trainer image is not published on pull requests), and backs that file up before editing. It does not commit anything. Do not commit `.mlops-fix-backup`; it may contain your previous Secret manifest.

## Validation order (no remote writes)

```powershell
# 1. Review the exact changes first
git status --short
git --no-pager diff -- deployment/docker/Dockerfile.trainer deployment/docker/Dockerfile.airflow requirements-trainer.txt requirements-airflow.txt scripts/orchestration/dag_tasks.py scripts/orchestration/retraining_dag.py scripts/model_training/package_release.py deployment/kubernetes/configmap.yaml deployment/kubernetes/deployment.yaml deployment/airflow/rbac.yaml deployment/airflow/README.md .github/workflows/ci-cd.yml

# 2. Validate Python syntax
python -m compileall -q scripts/orchestration scripts/model_training tests
pytest tests/test_orchestration_runtime.py -q

# 3. Rebuild the Trainer image
docker build --progress=plain -f deployment/docker/Dockerfile.trainer -t credit-scoring-trainer:dvc-check .

# 4. Validate DVC from the image itself, WITHOUT mounting the repo and WITHOUT S3 access
docker run --rm --entrypoint sh credit-scoring-trainer:dvc-check -c 'set -e; python -m pip check; dvc dag; echo TRAINER_DVC_IMAGE_CHECK_PASSED'

# 5. Build and validate the Airflow runtime image
docker build --progress=plain -f deployment/docker/Dockerfile.airflow -t credit-scoring-airflow:3.4.1 .
docker run --rm --entrypoint python credit-scoring-airflow:3.4.1 -c "from airflow.models import DagBag; b=DagBag(dag_folder='/opt/airflow/project/scripts/orchestration', include_examples=False); print('DAGs:', list(b.dags)); print('Import errors:', b.import_errors); assert 'credit_scoring_retraining' in b.dags and not b.import_errors"

# 6. Validate Kubernetes YAML syntax (requires kubectl)
kubectl apply --dry-run=client -f deployment/kubernetes/
kubectl apply --dry-run=client -f deployment/airflow/rbac.yaml
```

The Airflow runtime pins Airflow 3.4.1 with the official-constraints provider set (Kubernetes provider 12.0.0, Standard provider 1.22.1) and Kubernetes Python client 37.0.3. Airflow 3.4.1 documents support for Kubernetes 1.35. The Airflow image intentionally does not install Evidently 0.4.x: that release requires Pydantic<2, while the Airflow 3.4.1 constraints resolve Pydantic 2. The Airflow control plane therefore uses the project-local SciPy KS/chi-square implementation in `monitoring/airflow_drift.py`; the monitoring image can continue to use the Evidently report implementation.

The DVC image check above uses only local metadata and does **not** run `dvc pull`, `dvc repro` or `dvc push`. The Dockerfiles copy only `.dvc/config`, not a developer's DVC cache or `config.local`. The production workflow also publishes `dvc.lock` to `s3://<bucket>/dvc-state/dvc.lock`; Airflow workers download that lock before `dvc pull`, so different Pods use the same DVC snapshot. A root `.dockerignore` protects credentials, Git history and caches while preserving `models/` for the API image. Dockerfile-specific ignore files exclude local `data/` and `models/` only from the Trainer/Airflow images, which generate or fetch those assets at runtime.

## External Airflow configuration still required

Airflow itself remains an external control-plane service. Terraform in this repository provisions Yandex Cloud infrastructure and Managed Kubernetes, but does not create an Airflow installation. The exact Airflow image build, Kubernetes access, Variables and API Secret setup are documented in `deployment/airflow/README.md`.

Do not enable the production DAG until the Airflow scheduler/workers use the custom image, the Kubernetes connection and RBAC are configured, the Variables exist, both `scoring-api-secrets` and `scoring-s3-credentials` exist in `production`, GHCR image access is configured, and the initial DVC remote snapshot has been seeded. The exact setup and seed command are in `deployment/airflow/README.md`. The Trainer receives only the two S3 keys through its dedicated Secret; `API_KEY` is not injected into it.
