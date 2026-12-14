import json
import numpy as np
import onnx
from onnx import helper, TensorProto
import pytest
from scripts.model_training.registry_manager import (
    evaluate_onnx_on_validation,
    promote_candidate,
    rollback_champion
)


@pytest.fixture
def tmp_registry(tmp_path):
    return str(tmp_path / "registry.json")


def test_promotion_succeeds_when_candidate_better_than_champion(tmp_registry):
    champ = {
        "version": "v1.0.0",
        "artifact_uri": "s3://bucket/v1.0.0/",
        "roc_auc": 0.9500,
        "f1_score": 0.9000,
        "recall": 0.8800,
        "sha256": "aaa111"
    }
    promote_candidate(champ, reason="Initial baseline", registry_path=tmp_registry)

    cand = {
        "version": "v1.1.0",
        "artifact_uri": "s3://bucket/v1.1.0/",
        "roc_auc": 0.9800,
        "f1_score": 0.9300,
        "recall": 0.9100,
        "sha256": "bbb222"
    }
    res = promote_candidate(cand, reason="Improved model", registry_path=tmp_registry)
    assert res["promoted"] is True
    assert res["active_champion"]["version"] == "v1.1.0"

    with open(tmp_registry) as f:
        reg = json.load(f)
    assert reg["previous_champion"]["version"] == "v1.0.0"


def test_promotion_rejected_below_minimum_auc(tmp_registry):
    bad_cand = {
        "version": "v0.9.0",
        "artifact_uri": "s3://bucket/v0.9.0/",
        "roc_auc": 0.7900,
        "f1_score": 0.7500,
        "recall": 0.8500,
        "sha256": "ccc333"
    }
    res = promote_candidate(bad_cand, registry_path=tmp_registry)
    assert res["promoted"] is False
    assert "min_auc" in res["message"]
    assert res["active_champion"] is None


def test_promotion_rejected_on_regression_and_champion_preserved(tmp_registry):
    champ = {
        "version": "v1.0.0",
        "artifact_uri": "s3://bucket/v1.0.0/",
        "roc_auc": 0.9850,
        "f1_score": 0.9350,
        "recall": 0.9100,
        "sha256": "aaa111"
    }
    promote_candidate(champ, registry_path=tmp_registry)

    degraded_cand = {
        "version": "v1.1.0-bad",
        "artifact_uri": "s3://bucket/v1.1.0-bad/",
        "roc_auc": 0.9600,  # Drop of 0.025 > max_auc_drop (0.002)
        "f1_score": 0.9000,
        "recall": 0.8800,
        "sha256": "ddd444"
    }
    res = promote_candidate(degraded_cand, registry_path=tmp_registry)
    assert res["promoted"] is False
    assert "regression" in res["message"]
    assert res["active_champion"]["version"] == "v1.0.0"


def test_nan_or_invalid_shape_model_rejected(tmp_path):
    # Create an ONNX model that outputs wrong shape (N, 3) instead of (N, 1)
    X = helper.make_tensor_value_info("input", TensorProto.FLOAT, [None, 20])
    Y = helper.make_tensor_value_info("output", TensorProto.FLOAT, [None, 3])
    W = helper.make_tensor("W", TensorProto.FLOAT, [20, 3], np.full((20, 3), np.nan).flatten().tolist())
    node = helper.make_node("MatMul", ["input", "W"], ["output"])
    graph = helper.make_graph([node], "broken_model", [X], [Y], [W])
    broken_path = str(tmp_path / "broken.onnx")
    onnx.save(helper.make_model(graph, opset_imports=[helper.make_opsetid("", 14)]), broken_path)

    with pytest.raises(ValueError):
        evaluate_onnx_on_validation(broken_path, "models/scaler.pkl")


def test_rollback_restores_previous_champion(tmp_registry):
    v1 = {"version": "v1.0.0", "roc_auc": 0.96, "f1_score": 0.91, "recall": 0.89, "sha256": "111"}
    v2 = {"version": "v2.0.0", "roc_auc": 0.98, "f1_score": 0.94, "recall": 0.92, "sha256": "222"}
    promote_candidate(v1, registry_path=tmp_registry)
    promote_candidate(v2, registry_path=tmp_registry)

    restored = rollback_champion(registry_path=tmp_registry)
    assert restored["version"] == "v1.0.0"
    assert "rolled_back_at" in restored
