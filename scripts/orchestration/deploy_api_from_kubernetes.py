"""Promote an already-validated model into the API ConfigMap and wait for rollout."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Required deployment variable {name} is missing")
    return value


def _wait_for_rollout(apps_api: Any, namespace: str, deployment_name: str, timeout_seconds: int) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        deployment = apps_api.read_namespaced_deployment(deployment_name, namespace)
        generation = int(deployment.metadata.generation or 0)
        status = deployment.status
        desired = int(deployment.spec.replicas or 1)
        observed = int(status.observed_generation or 0)
        updated = int(status.updated_replicas or 0)
        available = int(status.available_replicas or 0)
        ready = int(status.ready_replicas or 0)
        unavailable = int(status.unavailable_replicas or 0)

        for condition in status.conditions or []:
            if (
                condition.type == "Progressing"
                and condition.status == "False"
                and condition.reason == "ProgressDeadlineExceeded"
            ):
                raise RuntimeError(
                    f"Deployment {deployment_name} exceeded its progress deadline: {condition.message}"
                )

        if (
            observed >= generation
            and updated >= desired
            and available >= desired
            and ready >= desired
            and unavailable == 0
        ):
            print(
                f"Deployment rollout ready: {deployment_name}; "
                f"replicas={ready}/{desired}; generation={generation}"
            )
            return
        time.sleep(3)

    raise TimeoutError(
        f"Timed out after {timeout_seconds}s waiting for deployment {deployment_name} "
        f"in namespace {namespace} to become fully updated and available"
    )


def deploy_promoted_model() -> None:
    """Use the task Pod's dedicated ServiceAccount; never shell out to kubectl."""
    namespace = _required("MLOPS_KUBERNETES_NAMESPACE")
    configmap_name = _required("MLOPS_API_CONFIGMAP_NAME")
    deployment_name = _required("MLOPS_API_DEPLOYMENT_NAME")
    version = _required("MODEL_VERSION")
    artifact_uri = _required("MODEL_URI")
    model_sha256 = _required("MODEL_SHA256")
    if len(model_sha256) != 64 or any(char not in "0123456789abcdef" for char in model_sha256.lower()):
        raise ValueError("MODEL_SHA256 must be a 64-character hexadecimal SHA-256 digest")
    timeout_seconds = int(os.getenv("MLOPS_DEPLOY_ROLLOUT_TIMEOUT_SECONDS", "180"))
    if timeout_seconds < 1 or timeout_seconds > 900:
        raise ValueError("MLOPS_DEPLOY_ROLLOUT_TIMEOUT_SECONDS must be between 1 and 900")

    from kubernetes import client, config
    from kubernetes.client.rest import ApiException

    config.load_incluster_config()
    core_api = client.CoreV1Api()
    apps_api = client.AppsV1Api()

    try:
        core_api.patch_namespaced_config_map(
            name=configmap_name,
            namespace=namespace,
            body={
                "data": {
                    "MODEL_VERSION": version,
                    "MODEL_URI": artifact_uri,
                    "MODEL_SHA256": model_sha256,
                }
            },
        )
        restart_token = datetime.now(timezone.utc).isoformat()
        apps_api.patch_namespaced_deployment(
            name=deployment_name,
            namespace=namespace,
            body={
                "spec": {
                    "template": {
                        "metadata": {
                            "annotations": {
                                "mlops.dev/restarted-at": restart_token,
                                "mlops.dev/model-version": version,
                            }
                        }
                    }
                }
            },
        )
        print(f"Updated {configmap_name} for model {version}; requested API rollout.")
        _wait_for_rollout(apps_api, namespace, deployment_name, timeout_seconds)
        print(f"API deployment now serves promoted model {version} ({model_sha256[:12]}).")
    except ApiException as exc:
        raise RuntimeError(
            f"Kubernetes API request failed with status {exc.status}: {exc.reason}"
        ) from exc


if __name__ == "__main__":
    deploy_promoted_model()
