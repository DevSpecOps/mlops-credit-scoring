# Credit Scoring MLOps — Incident Response Runbook

This runbook covers the local Kubernetes release and the production deployment model described by the Terraform/Kubernetes manifests. Confirm the target context and namespace before every operational command. The local Docker Desktop cluster is not the paid Yandex Cloud Managed Kubernetes environment.

## First response and evidence preservation

1. Record incident start time, environment, Git commit, image tag, model version and operator.
2. Run `kubectl config current-context` and `kubectl get namespaces`; never assume the active context.
3. Preserve Deployment YAML, pod descriptions, Kubernetes events, previous/current logs, Prometheus alert state and deployed image/model SHA-256 before restarting or rolling back.
4. Never copy customer features, predictions, credentials, Secret values or personal data into tickets or chat.

## API outage — `ScoringServiceDown` / `ScoringServiceTargetsMissing`

```powershell
kubectl get deploy,pods,svc,endpoints -n default
kubectl describe deployment credit-scoring-api -n default
kubectl get events -n default --sort-by=.lastTimestamp | Select-Object -Last 30
kubectl logs deployment/credit-scoring-api -n default --all-containers --tail=200
```

Check ready Service endpoints, readiness/liveness probe failures, image pull events, ConfigMap references, initContainer artifact download and SHA-256 verification. Confirm all expected Prometheus targets are UP. Restore a known-good immutable image/model release only after preserving evidence.

## High inference latency — `HighInferenceLatency`

```powershell
kubectl top pods -n default
kubectl get hpa credit-scoring-hpa -n default -o wide
kubectl describe hpa credit-scoring-hpa -n default
kubectl get pods -n default -l app=credit-scoring-api -o wide
```

Compare API p50/p95, request rate, replicas, CPU/memory and Champion/Candidate series. Distinguish saturation, cold start, storage/network delay and model-specific regression before changing resource limits.

## High CPU or repeated restarts — `HighPodCPUUsage` / `HighContainerRestarts`

```powershell
kubectl describe pods -n default -l app=credit-scoring-api
kubectl logs deployment/credit-scoring-api -n default --previous --all-containers --tail=200
kubectl get hpa credit-scoring-hpa -n default -o yaml
```

Inspect OOMKilled status, CPU throttling, memory pressure, probe failures, HPA events and Metrics Server availability. Do not disable probes or NetworkPolicy as a first response.

## Abnormal rejection rate — `HighRejectRateAnomaly`

```powershell
kubectl logs deployment/credit-scoring-api -n default --all-containers --since=30m --tail=500
kubectl get pods -n default -l app=credit-scoring-api -o wide
```

Compare the observed reject rate with the recent prediction volume and model-variant split. Check input distribution, the active Champion version and the latest Evidently feature-drift report. Do not change the rejection threshold merely to silence the alert.

## Model performance degradation — `ModelPerformanceDegradation` / `ValidationMetricMissing`

1. Freeze further Candidate promotion.
2. Record active Champion version and SHA-256 from `/health` and the model registry.
3. Inspect the latest native Evidently HTML/JSON feature-drift report plus labeled target/performance metrics.
4. Verify evaluation used the deployed Champion artifact, not an unpromoted Candidate.
5. Reject candidates that fail ROC-AUC/F1/precision/recall/Brier quality gates; do not force promotion to clear an alert.

## Drift-triggered retraining and failed promotion

Inspect `monitoring/reports/evidently_drift_report.html`, `evidently_drift_report.json`, `drift_report.html` and `drift_metrics.json`. Verify reference/current window sizes, all feature results, the KS significance threshold, configured 0.35 drift-share threshold, target shift, labeled sample count, model-performance decay and cooldown state.

If training fails, preserve Trainer Pod logs, DVC lock identity and release manifest. If validation/promotion fails, keep the existing Champion unchanged. A failed quality gate is a protective outcome; do not bypass it.

## Failed deployment and rollback

A Kubernetes Deployment revision rollback restores only the Pod template (for example, the container image). It does **not** restore the model registry in S3 or the `scoring-api-config` ConfigMap. The Airflow DAG promotes the Champion in the S3 registry and separately writes `MODEL_VERSION`, `MODEL_URI` and `MODEL_SHA256` into that ConfigMap. Treat model rollback and image rollback as separate, coordinated operations.

### Production model rollback

1. Pause `credit_scoring_retraining` in the Airflow UI or from an Airflow runtime shell:

   ```bash
   airflow dags pause credit_scoring_retraining
   ```

   Confirm that no run is currently promoting or deploying a Candidate. Keep the DAG paused until recovery verification is complete.

2. Preserve the current non-secret state before changing it:

   ```powershell
   kubectl get deployment credit-scoring-api -n production -o yaml > deployment-before-rollback.yaml
   kubectl get configmap scoring-api-config -n production -o yaml > scoring-api-config-before-rollback.yaml
   kubectl get pods -n production -l app=credit-scoring-api -o wide
   kubectl get events -n production --sort-by=.lastTimestamp | Select-Object -Last 30
   ```

   Do not export Secret objects or Secret values into the incident bundle.

3. In an Airflow runtime shell that has the same Airflow metadata-database configuration, Airflow Variables and production S3 access as the DAG tasks, restore the previous Champion **once** and persist the updated registry back to S3. For example, execute this from `/opt/airflow/project` in the Airflow runtime:

   ```bash
   export MLOPS_ENVIRONMENT=production
   export S3_STORAGE_MODE=s3
   python - <<'PY'
   import json
   import os
   from scripts.orchestration.dag_tasks import _sync_registry_from_storage, _persist_registry_to_storage
   from scripts.model_training.registry_manager import rollback_champion

   if os.getenv("MLOPS_ENVIRONMENT") != "production" or os.getenv("S3_STORAGE_MODE") != "s3":
       raise RuntimeError("Production S3 mode is required; local mirror fallback is prohibited.")

   registry_path = _sync_registry_from_storage()
   with registry_path.open(encoding="utf-8") as handle:
       current_registry = json.load(handle)
   if not current_registry.get("previous_champion"):
       raise RuntimeError("No previous Champion is recorded; stop and escalate.")

   restored = rollback_champion(str(registry_path))
   required = ("version", "artifact_uri", "sha256")
   missing = [key for key in required if not restored.get(key)]
   if missing:
       raise RuntimeError(f"Restored Champion record is incomplete: {missing}")
   _persist_registry_to_storage(registry_path)

   print(json.dumps({key: restored[key] for key in required}, sort_keys=True))
   PY
   ```

   Record the printed `version`, `artifact_uri` and `sha256` as the expected rollback values. The code above uses the configured production S3 registry; do not run it in a local-mirror environment or repeat it, because `rollback_champion()` swaps the current and previous Champion records.

4. Patch the production ConfigMap with those exact values. Replace the three placeholders with the values printed by the preceding command:

   ```powershell
   $PreviousVersion = '<restored-version>'
   $PreviousArtifactUri = '<restored-artifact-uri>'
   $PreviousSha256 = '<restored-sha256>'
   $Patch = @{
       data = @{
           MODEL_VERSION = $PreviousVersion
           MODEL_URI = $PreviousArtifactUri
           MODEL_SHA256 = $PreviousSha256
       }
   } | ConvertTo-Json -Compress
   kubectl patch configmap scoring-api-config -n production --type merge --patch $Patch
   if ($LASTEXITCODE -ne 0) { throw 'Failed to restore scoring-api-config.' }
   ```

5. For a **model-only** rollback, restart the API so both the initContainer and API container reload the restored ConfigMap values:

   ```powershell
   kubectl rollout restart deployment/credit-scoring-api -n production
   kubectl rollout status deployment/credit-scoring-api -n production --timeout=180s
   ```

   If the API container image is also faulty, use `kubectl rollout undo deployment/credit-scoring-api -n production` **instead of** the restart command, then wait for rollout status. The ConfigMap and S3 registry still must be restored independently as described above.

6. Verify that Ready API pods, the Service and `/health` agree with the restored Champion:

   ```powershell
   kubectl get pods -n production -l app=credit-scoring-api -o wide
   kubectl get endpoints credit-scoring-service -n production
   kubectl port-forward service/credit-scoring-service 8080:80 -n production
   ```

   Keep `kubectl port-forward` running in that terminal. In another PowerShell terminal, verify the expected values:

   ```powershell
   $Health = Invoke-RestMethod http://127.0.0.1:8080/health
   if ($Health.model_version -ne $PreviousVersion) { throw "Model version mismatch: $($Health.model_version)" }
   if ($Health.model_sha256 -ne $PreviousSha256) { throw 'Model SHA256 mismatch.' }
   if (-not $Health.champion_loaded) { throw 'Champion model is not loaded.' }
   Write-Host '[PASS] API serves the restored Champion version and SHA256.'
   ```

   Also issue a controlled `/predict` smoke test and confirm Prometheus targets and critical alerts are healthy. Only then unpause the DAG:

   ```bash
   airflow dags unpause credit_scoring_retraining
   ```

For the local Docker Desktop deployment, use its confirmed namespace and registry backend rather than assuming the production S3 configuration. A `kubectl rollout undo` by itself is never evidence that the model version, URI, checksum or Champion registry has been rolled back.
## Recovery and closure criteria

Close an incident only when API replicas are Ready, Service endpoints are populated, `/health` reports the expected version/SHA-256, `/predict` succeeds, Prometheus targets are UP, relevant critical alerts are resolved, HPA/resource metrics are available and the registry Champion matches the deployed artifact. Record timestamps, commit/image/model identifiers, root cause, mitigation and verification evidence without secrets or customer data.

Escalate persistent outage, unexpected model hash/version, suspected data leakage, repeated rollback failure or unexplained performance degradation. Never disable security policies, Trivy gates, model validation gates or NetworkPolicy as a shortcut.