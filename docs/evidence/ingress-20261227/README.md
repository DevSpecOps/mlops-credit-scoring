# Frontend and API Ingress smoke evidence — 2026-12-27

**Result: PASS.** The live `credit-scoring-ingress` was exercised through the Docker Desktop Traefik Service using a local `kubectl port-forward` and explicit HTTP `Host` headers. The existing Frontend route remains intact, and the new API host reaches the FastAPI Service directly.

| Host | Path | Expected backend | HTTP |
|---|---|---|---:|
| `scoring.local` | `/` | `credit-scoring-frontend-service` | 200 |
| `api.scoring.local` | `/health` | `credit-scoring-service` | 200 |
| `api.scoring.local` | `/metrics` | `credit-scoring-service` | 200 |
| `api.scoring.local` | `/predict` | `credit-scoring-service` | 200 |

The prediction smoke used only a synthetic 20-element all-zero feature vector. The API returned `v1.0.0`, Champion, `APPROVE`, probability `0.4481`. No production or cloud resources were changed.

The test validates Traefik host routing inside the local cluster. External DNS and Windows hosts-file resolution are not included in this evidence; local clients still need a working name-to-ingress address mapping for browser use.

See `summary.json` for machine-readable details.
