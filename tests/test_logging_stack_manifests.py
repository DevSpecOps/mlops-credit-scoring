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
