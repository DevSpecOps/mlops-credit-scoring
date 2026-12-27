"""Kubernetes service and ingress contracts for the credit-scoring app."""

from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
K8S = ROOT / "deployment" / "kubernetes"


def _load_single_yaml(name):
    documents = [item for item in yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")) if item]
    assert len(documents) == 1
    return documents[0]


def test_ingress_exposes_frontend_and_direct_api_hosts():
    ingress = _load_single_yaml("ingress.yaml")
    assert ingress["apiVersion"] == "networking.k8s.io/v1"
    assert ingress["kind"] == "Ingress"
    assert ingress["spec"]["ingressClassName"] == "traefik"

    routes = {}
    for rule in ingress["spec"]["rules"]:
        paths = rule["http"]["paths"]
        assert paths
        routes[rule["host"]] = paths[0]["backend"]["service"]

    assert routes == {
        "scoring.local": {"name": "credit-scoring-frontend-service", "port": {"number": 80}},
        "api.scoring.local": {"name": "credit-scoring-service", "port": {"number": 80}},
    }


def test_ingress_api_backend_targets_the_api_deployment():
    api_service = _load_single_yaml("service.yaml")
    app_documents = [
        item for item in yaml.safe_load_all((K8S / "deployment.yaml").read_text(encoding="utf-8")) if item
    ]
    api_deployment = next(
        item for item in app_documents
        if item.get("kind") == "Deployment" and item.get("metadata", {}).get("name") == "credit-scoring-api"
    )

    assert api_service["metadata"]["name"] == "credit-scoring-service"
    assert api_service["spec"]["selector"] == api_deployment["spec"]["selector"]["matchLabels"]
    assert api_service["spec"]["ports"] == [
        {"name": "http", "protocol": "TCP", "port": 80, "targetPort": 8000}
    ]
    api_container = next(
        item for item in api_deployment["spec"]["template"]["spec"]["containers"]
        if item["name"] == "scoring-api"
    )
    assert any(port["containerPort"] == 8000 for port in api_container["ports"])
