# Incident Response Runbook: Credit Scoring System

## 1. Alert: `ScoringServiceDown` (Severity: Critical)
* **Symptom:** Service health check fails or Prometheus target is down.
* **Diagnosis:**
  1. Check pod status: `kubectl get pods -l app=credit-scoring-api`
  2. Inspect pod logs: `kubectl logs -l app=credit-scoring-api --tail=100`
  3. Check events: `kubectl describe deployment credit-scoring-api`
* **Mitigation:**
  * If caused by a bad release, trigger immediate rollback: `kubectl rollout undo deployment/credit-scoring-api`
  * Verify recovery via `/health` endpoint.

## 2. Alert: `HighInferenceLatency` (Severity: Warning)
* **Symptom:** p95 inference latency exceeds 100ms.
* **Diagnosis:**
  1. Check HPA scaling status: `kubectl get hpa credit-scoring-hpa`
  2. Verify CPU throttling on nodes: `kubectl top pods`
* **Mitigation:**
  * Scale replicas manually if HPA is capped: `kubectl scale deployment credit-scoring-api --replicas=5`

## 3. Alert: `HighRejectRateAnomaly` (Severity: Warning)
* **Symptom:** Rejection rate spikes above 85%.
* **Diagnosis:**
  1. Run Evidently AI drift report: `python monitoring/evidently/drift_detection.py`
  2. Check upstream feature preprocessing service for missing/NaN values.
* **Mitigation:**
  * Trigger Airflow retraining DAG (`credit_scoring_retraining`) if significant data drift is confirmed.
