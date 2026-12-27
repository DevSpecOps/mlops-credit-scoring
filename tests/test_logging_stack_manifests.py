from pathlib import Path

import yaml


MANIFEST = Path(__file__).resolve().parents[1] / "monitoring" / "logging" / "loki-local.yaml"


def test_local_logging_stack_is_complete_and_local_only():
    resources = [item for item in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")) if item]
    by_kind_name = {(item["kind"], item["metadata"]["name"]): item for item in resources}

    expected = {
        ("ConfigMap", "loki-local-config"),
        ("Deployment", "loki"),
        ("Service", "loki"),
        ("ConfigMap", "fluent-bit-local-config"),
        ("ServiceAccount", "fluent-bit-local"),
        ("ClusterRole", "fluent-bit-local-reader"),
        ("ClusterRoleBinding", "fluent-bit-local-reader"),
        ("DaemonSet", "fluent-bit-local"),
        ("ConfigMap", "loki-grafana-datasource"),
    }
    assert expected <= by_kind_name.keys()

    loki = by_kind_name[("Deployment", "loki")]["spec"]["template"]["spec"]
    loki_container = loki["containers"][0]
    assert loki_container["image"] == "grafana/loki@sha256:d86fe4318194800144edcce3347523be31be32b611b2218a9569f4185c47585f"
    assert loki_container["securityContext"]["readOnlyRootFilesystem"] is True
    assert loki_container["securityContext"]["allowPrivilegeEscalation"] is False
    assert loki_container["resources"]["limits"]["memory"] == "768Mi"
    assert any(v.get("emptyDir", {}).get("sizeLimit") == "1Gi" for v in loki["volumes"])
    assert loki["automountServiceAccountToken"] is False

    fluent = by_kind_name[("DaemonSet", "fluent-bit-local")]["spec"]["template"]["spec"]
    fluent_container = fluent["containers"][0]
    assert fluent_container["image"] == "cr.fluentbit.io/fluent/fluent-bit@sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa"
    assert fluent_container["securityContext"]["readOnlyRootFilesystem"] is True
    assert fluent_container["securityContext"]["allowPrivilegeEscalation"] is False
    assert fluent_container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    varlog = next(v for v in fluent_container["volumeMounts"] if v["name"] == "varlog")
    assert varlog["readOnly"] is True

    config = by_kind_name[("ConfigMap", "fluent-bit-local-config")]["data"]["fluent-bit.conf"]
    assert "Host        loki.monitoring.svc.cluster.local" in config
    assert "Name        loki" in config
    assert "Name        yc-logging" not in config
    assert "namespace=$kubernetes['namespace_name']" in config
    assert "Structured_Metadata pod=$kubernetes['pod_name']" in config
    for secret_field in ("Authorization", "S3_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "access_token"):
        assert f"Remove        {secret_field}" in config

    datasource = by_kind_name[("ConfigMap", "loki-grafana-datasource")]
    assert datasource["metadata"]["labels"]["grafana_datasource"] == "1"
    assert "http://loki.monitoring.svc.cluster.local:3100" in datasource["data"]["loki-datasource.yaml"]


def test_local_loki_ruler_and_log_alert_are_wired_to_alertmanager():
    resources = [item for item in yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8")) if item]
    by_kind_name = {(item["kind"], item["metadata"]["name"]): item for item in resources}

    rules_config = by_kind_name[("ConfigMap", "loki-local-rules")]
    rule_documents = [item for item in yaml.safe_load_all(rules_config["data"]["application-log-alerts.yaml"]) if item]
    assert len(rule_documents) == 1
    groups = rule_documents[0]["groups"]
    assert groups and groups[0]["interval"] == "30s"
    rule = groups[0]["rules"][0]
    assert rule["alert"] == "CreditScoringApplicationLogErrors"
    assert "job=\"credit-scoring-k8s\"" in rule["expr"]
    assert "error|exception|traceback" in rule["expr"]
    assert "[5m]" in rule["expr"]
    assert rule["for"] == "2m"
    assert rule["labels"]["source"] == "loki"

    loki_config = yaml.safe_load(by_kind_name[("ConfigMap", "loki-local-config")]["data"]["local-config.yaml"])
    assert loki_config["ruler_storage"]["backend"] == "local"
    assert loki_config["ruler_storage"]["local"]["directory"] == "/etc/loki/rules"
    assert loki_config["ruler"]["enable_api"] is True
    assert loki_config["ruler"]["enable_alertmanager_v2"] is True
    assert loki_config["ruler"]["alertmanager_url"].endswith(".monitoring.svc.cluster.local:9093")

    loki_pod = by_kind_name[("Deployment", "loki")]["spec"]["template"]["spec"]
    assert any(
        mount["name"] == "rules" and mount["mountPath"] == "/etc/loki/rules" and mount["readOnly"] is True
        for mount in loki_pod["containers"][0]["volumeMounts"]
    )
    rule_volume = next(volume for volume in loki_pod["volumes"] if volume["name"] == "rules")
    assert rule_volume["configMap"]["name"] == "loki-local-rules"
    assert rule_volume["configMap"]["items"][0]["path"] == "fake/application-log-alerts.yaml"


def test_isolated_observability_validation_stack_provisions_grafana_and_loki_ruler():
    manifest = MANIFEST.parent / "observability-validation.yaml"
    resources = [item for item in yaml.safe_load_all(manifest.read_text(encoding="utf-8")) if item]
    by_kind_name = {(item["kind"], item["metadata"]["name"]): item for item in resources}

    assert ("Namespace", "mlops-observability-test") in by_kind_name
    assert ("Secret", "grafana-loki-validation-admin") not in by_kind_name
    loki_config = yaml.safe_load(
        by_kind_name[("ConfigMap", "loki-ruler-validation-config")]["data"]["local-config.yaml"]
    )
    assert loki_config["ruler_storage"]["backend"] == "local"
    assert loki_config["ruler"]["enable_api"] is True
    assert loki_config["ruler"]["enable_alertmanager_v2"] is True
    rule_data = by_kind_name[("ConfigMap", "loki-ruler-validation-rules")]["data"]["application-log-alerts.yaml"]
    rule = yaml.safe_load(rule_data)["groups"][0]["rules"][0]
    assert rule["alert"] == "CreditScoringApplicationErrors"
    assert rule["for"] == "15s"

    datasource_config = yaml.safe_load(
        by_kind_name[("ConfigMap", "grafana-loki-validation-datasources")]["data"]["datasources.yaml"]
    )
    sources = {item["uid"]: item for item in datasource_config["datasources"]}
    assert set(sources) == {"loki-local", "loki-alert-validation"}
    assert sources["loki-local"]["url"] == "http://loki.monitoring.svc.cluster.local:3100"

    for name in ("loki-ruler-validation", "grafana-loki-validation"):
        deployment = by_kind_name[("Deployment", name)]["spec"]["template"]["spec"]
        container = deployment["containers"][0]
        assert container["securityContext"]["runAsNonRoot"] is True
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        assert container["securityContext"]["allowPrivilegeEscalation"] is False
        assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
