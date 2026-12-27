# Fresh isolated Airflow integration run — 2026-12-27

## Result

**PASS — all six TaskInstances succeeded.** This run was executed from a clean detached checkout of source commit `40b83e9fb69e083d2631a4aa1d8f006e2cf97b3f`, using the Docker Desktop Kubernetes context in namespace `mlops-airflow-test`. The DAG was manual-only and is paused after completion. No `production` namespace resources, paid cloud resources, or Yandex Cloud infrastructure were changed.

- DAG: `credit_scoring_retraining`
- DagRun: `airflow-integration-20261227182307`
- Started: `2026-12-27T18:25:22Z`
- Finished: `2026-12-27T18:26:52Z`
- Runtime: approximately 90 seconds
- Isolated S3 bucket: `credit-scoring-airflow-integration-20261227182307`
- Baseline Champion: `airflow-integration-baseline`
- Promoted Champion: `v20261227-3f87facb`
- Promoted model SHA-256: `7796852fe217987b84f8ef58dea27d08c35041b70d4146de1286370656542b8f`

## TaskInstance results

| Task | State |
|---|---|
| `detect_data_drift` | success |
| `retrain_and_quantize_model` | success |
| `validate_candidate_model` | success |
| `promote_and_register_model` | success |
| `deploy_updated_api` | success |
| `verify_production_endpoint` | success |

## Model and registry verification

The isolated synthetic drift fixture evaluated a 400-row labeled window. Evidently reported a drifted-feature share of `0.35` (7/20) against the `0.35` threshold and `retraining_required=true`. The retraining task produced candidate `v20261227-3f87facb`; the validation task reported ROC-AUC `0.9847` and F1 `0.9451`. Promotion wrote the model release and Champion registry to the test S3 bucket.

After deployment, the API `/health` endpoint returned `status=ok`, `model_version=v20261227-3f87facb`, the promoted SHA-256 above, `champion_loaded=true`, `candidate_loaded=true`, and `ab_split=0.2`. The independently read S3 Champion registry returned the same version and SHA-256. Thus the API and registry were checked against one another, not inferred from task success alone.

## Architecture boundary

The run exercised a real Airflow 3.4.1 standalone scheduler, DAG processor and API server, with LocalExecutor/SQLite, actual KubernetesPodOperator tasks, a disposable SeaweedFS S3 endpoint and a unique bucket-scoped test credential. The task Pods were deleted by the configured KubernetesPodOperator cleanup policy after completion; the JSON evidence here retains their TaskInstance results. The test namespace and its PVCs/resources are intentionally retained for diagnosis/review. The DAG is paused. This validates the isolated local integration profile; it is not evidence of a managed-cloud or production Airflow deployment.

## Files

- `summary.json` — run identity, source commit, model version and SHA-256, safety boundary.
- `task-states.json` — all six final TaskInstance states and timestamps.
- `api-health.json` — sanitized API health response; no Kubernetes CLI preamble or credentials.
- `champion-registry.json` — S3 Champion version and SHA-256.
- `baseline-manifest.json` — seeded baseline version, artifacts and hold-out metrics.
- `dag-runs.json` — DagRun success and timestamps.
- `dag-import-errors.json` — empty import-error list.
