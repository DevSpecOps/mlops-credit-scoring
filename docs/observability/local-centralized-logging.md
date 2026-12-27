# Local centralized logging deployment profile

## Scope and safety boundary

`monitoring/logging/loki-local.yaml` deploys a single-node Fluent Bit -> Loki log pipeline into the existing `monitoring` namespace. It is intentionally limited to the local `docker-desktop` Kubernetes cluster. It does not create Yandex Cloud resources and the local Fluent Bit configuration has one output only: Loki inside the cluster. The older `fluent-bit-config.yaml` cloud-oriented example remains a separate configuration; this local deployment profile does not activate its Yandex Cloud Logging output.

This is a local development and integration configuration, not a production logging architecture:

- Loki uses a single replica, local filesystem TSDB, an `emptyDir` capped at 1 GiB and a seven-day retention setting. The data volume is ephemeral and is lost when its Pod is recreated.
- The Loki image is pinned by digest to `4.0.0-rc.7`, a release candidate. It is used only because the stable `3.7.11` image had five HIGH findings in the local Trivy database on 2026-12-26. The RC image had zero HIGH/CRITICAL findings in that same scan. Do not copy this preview image into a production deployment; switch to a stable, newly released Loki image only after its digest and vulnerability scan are verified.
- Fluent Bit `5.2.2` is pinned by digest. Its local image scan reported zero HIGH/CRITICAL findings on 2026-12-26.
- Fluent Bit runs non-root, drops Linux capabilities, uses a read-only root filesystem and mounts host container logs read-only. Its RBAC is limited to listing/watching Pods, Namespaces and Nodes for metadata enrichment.
- Common credential fields are removed before logs are sent to Loki. This is field-based scrubbing, not a guarantee that arbitrary application log text cannot contain sensitive data; application logging must continue to avoid writing secrets or personal data.

Loki filesystem storage is appropriate for this isolated single-node validation only. A production deployment requires stable releases, persistent/replicated object storage, authentication/authorization, TLS, capacity/retention planning and a security review.

## Deploy and validate

Use the intended local context and namespace:

```powershell
kubectl config use-context docker-desktop
kubectl get namespace monitoring
kubectl apply -f monitoring/logging/loki-local.yaml
kubectl rollout status deployment/loki -n monitoring --timeout=180s
kubectl rollout status daemonset/fluent-bit-local -n monitoring --timeout=180s
kubectl get deployment,daemonset,pods,svc -n monitoring -l app.kubernetes.io/component=logging -o wide
```

Loki readiness:

```powershell
kubectl port-forward -n monitoring svc/loki 13100:3100
```

In another terminal:

```powershell
Invoke-RestMethod http://127.0.0.1:13100/ready
Invoke-RestMethod http://127.0.0.1:13100/loki/api/v1/labels
```

Generate harmless API traffic and check the API's own response:

```powershell
kubectl port-forward -n default svc/credit-scoring-service 18080:80
# In another terminal:
Invoke-RestMethod http://127.0.0.1:18080/health
```

Run a LogQL query. The URL encoding avoids shell quoting problems:

```powershell
$query = '{job="credit-scoring-k8s",environment="local"} |= "GET /health"'
$encoded = [uri]::EscapeDataString($query)
Invoke-RestMethod "http://127.0.0.1:13100/loki/api/v1/query_range?query=$encoded&limit=100&direction=backward"
```

The Loki stream carries the `namespace` label, so queries can be scoped by namespace. Pod, container and node identifiers are attached as Loki structured metadata (separate from the JSON log line and stream labels), not as high-cardinality stream labels.

Useful diagnostics:

```powershell
kubectl logs -n monitoring deployment/loki --tail=80
kubectl logs -n monitoring daemonset/fluent-bit-local --tail=120
kubectl auth can-i list pods --as=system:serviceaccount:monitoring:fluent-bit-local
```

## Grafana datasource integration status

The manifest creates a `loki-grafana-datasource` ConfigMap with the label expected by the installed Grafana datasource sidecar (`grafana_datasource: "1"`). The sidecar wrote the datasource YAML into the existing Grafana provisioning directory, but the primary Grafana API returned `401 Unauthorized` because its live database password does not match the value in the Kubernetes Secret. The Grafana API logs confirmed `password-auth.invalid`. No password reset, Secret mutation or Grafana database wipe was performed. Therefore the Loki datasource is provisioned on disk, but visibility/query through the **existing primary Grafana instance remains unverified**. Reconcile its admin credential using the normal owner-approved process before claiming the primary UI integration complete.

A separate disposable Grafana 13.3.2 Deployment was therefore created in `mlops-observability-test` with a newly generated, namespace-scoped Secret. That isolated Grafana loaded two datasources successfully (`loki-local` for the existing Loki service and `loki-alert-validation` for the test Ruler endpoint). A LogQL range query through the Grafana datasource proxy returned a synthetic ERROR record. This proves Grafana provisioning and the Grafana-to-Loki query path in the isolated validation stack; it does not repair or change the primary Grafana instance.

## Loki Ruler log alert integration

The main `loki-local.yaml` manifest now includes a ConfigMap-backed local Ruler rule named `CreditScoringApplicationLogErrors`. It watches the local Fluent Bit stream for ERROR/Exception/Traceback records, counts more than five matches over five minutes, and requires the condition to persist for two minutes before firing. The Ruler is configured to send firing alerts to the in-cluster Alertmanager API v2 endpoint. The rule uses a read-only mount under `/etc/loki/rules` and local `ruler_storage`; no credentials or externally facing ports are introduced.

The full live rule path was tested in the isolated validation namespace (2026-12-27):

1. A synthetic test-only `ERROR` log record was pushed to the isolated Loki Ruler instance and successfully queried with LogQL.
2. The Ruler loaded `CreditScoringApplicationErrors` from its ConfigMap and its state moved from `inactive` to `pending` to `firing` while fresh test records were supplied.
3. The in-cluster Alertmanager `/api/v2/alerts` endpoint returned the active alert with labels `severity=warning`, `source=loki`, and `component=credit-scoring-api`.
4. Grafana queried the synthetic ERROR event through its provisioned `loki-alert-validation` datasource.

The Alertmanager currently has a `null` receiver route. The alert was verified as firing and visible via the Alertmanager API, but external e-mail, Slack, PagerDuty or other notification delivery is **not configured or claimed**.

**Important rollout boundary:** the main `monitoring/loki-local.yaml` Ruler configuration passed Kubernetes server-side dry-run and is covered by manifest regression tests, but it was deliberately not applied to/restarted on the existing main Loki Pod during this validation. Main Loki stores its current TSDB/chunks in an ephemeral `emptyDir`; restarting it would discard the currently available local log history. The Ruler configuration is ready in the repository, and the equivalent isolated Loki/Grafana/Alertmanager path was exercised end-to-end. Apply the main-stack change only during an approved window after preserving any local logs that must be retained. The separate validation namespace is retained for review; it does not modify the main `monitoring` or `production` namespaces.

## Evidence captured on 2026-12-26 and 2026-12-27

- `deployment/loki`: `1/1 Ready`; `/ready` returned HTTP 200.
- `daemonset/fluent-bit-local`: `1/1 Ready`; Kubernetes API metadata connectivity succeeded; Loki output plugin configured.
- Loki LogQL query `{job="credit-scoring-k8s",environment="local"} |= "GET /health"` returned live FastAPI health records from both `default` and the isolated `mlops-local-gate-20261219` namespace. After adding namespace labels and structured pod/container/node metadata, `{job="credit-scoring-k8s",environment="local",namespace="default"} |= "GET /health"` returned 8 matching records across two API pod streams. A broader 10-minute query returned 100 records across four streams.
- Fluent Bit log output showed the initial Loki connection retry during startup and subsequent successful chunk flushes. No continuing output errors were observed in the later verification window.
- The local Trivy scan on 2026-12-26 reported zero HIGH/CRITICAL findings for the exact pinned Loki RC and Fluent Bit image digests. The stable Loki `3.7.11` image was rejected because Trivy reported five HIGH findings; no ignore rules were added.
- On 2026-12-27, the isolated Loki Ruler, Grafana 13.3.2 and live Alertmanager API integration passed the synthetic ERROR-log firing test described above. The main Loki pod was not restarted, and no existing Grafana credentials were reset.
