# Loki / Grafana log-alert integration evidence — 2026-12-27

**Result: PASS for the isolated Loki Ruler → Alertmanager API → Grafana query path.** The final reproducible runner completed at `2026-12-27T18:58:36.0925303Z` UTC from source commit `40b83e9fb69e083d2631a4aa1d8f006e2cf97b3f` from the feature worktree. The worktree contained the current uncommitted task changes; this is recorded in `summary.json` rather than claiming a clean checkout.

The test used a dedicated `mlops-observability-test` namespace on Docker Desktop Kubernetes. It created a temporary Loki Ruler, Grafana 13.3.2 and ConfigMap-backed rule, with an ephemeral random Grafana admin Secret. No credentials were committed or printed.

A synthetic `ERROR` event (`OBSERVABILITY-VALIDATION-017ead744877`) was ingested. The rule `CreditScoringApplicationErrors` reached `firing`; the in-cluster Alertmanager API returned the active alert with `severity=warning`, `source=loki` and `component=credit-scoring-api`. Grafana's provisioned `loki-alert-validation` datasource queried the same synthetic log event. A separate earlier run with marker `OBSERVABILITY-VALIDATION-e350a57f103e` recorded the full `inactive` → `pending` → `firing` transition.

The isolated Grafana loaded two datasources: `loki-local` (the existing local Loki service) and `loki-alert-validation` (the isolated test Ruler endpoint). This proves Grafana provisioning and the Grafana-to-Loki query path in the isolated validation stack; it does not repair or change the primary Grafana instance.

The existing primary Grafana instance has a credential mismatch: its API rejected the configured Secret value with `401 password-auth.invalid`. No password reset, Secret mutation or database wipe was performed. The main Loki pod was not restarted because its TSDB/chunks reside in ephemeral `emptyDir` storage. Its new Ruler configuration passed server-side dry-run and regression tests, but was not rolled out to the live main Loki instance.

The installed Alertmanager uses a `null` receiver. Therefore this evidence proves alert evaluation and alert visibility through the Alertmanager API, **not** external email/chat/on-call notification delivery.

See `summary.json` for machine-readable outcomes and `docs/observability/local-centralized-logging.md` for the safety and rollout boundary.
