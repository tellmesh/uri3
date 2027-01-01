"""Portable graph validation must use the same schema as a full checkout."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from uri3.graph import graph_validator as validator


def graph():
    return {
        "id": "catalog",
        "nodes": [{"id": "read", "uri": "agent://local/read", "operation": "read"}],
    }


def without_checkout(monkeypatch):
    def missing():
        raise FileNotFoundError("No sibling repository")

    monkeypatch.delenv("HYPERVISOR_REPO_ROOT", raising=False)
    monkeypatch.setattr(validator, "find_repo_root", missing)


def test_projection_matches_the_canonical_file():
    from uri3.graph._workflow_schema import WORKFLOW_SCHEMA_JSON

    schema = Path(__file__).resolve().parents[1] / "schemas/workflow_graph.schema.json"
    assert WORKFLOW_SCHEMA_JSON == schema.read_text(encoding="utf-8")
    Draft202012Validator.check_schema(json.loads(WORKFLOW_SCHEMA_JSON))


def test_no_checkout_still_validates_graphs(monkeypatch):
    without_checkout(monkeypatch)
    assert validator.validate_workflow_graph(graph()) == []
    assert validator.validate_workflow_schema({"id": "invalid", "nodes": []})
    invalid = graph()
    invalid["nodes"][0]["kind"] = "unknown"
    assert validator.validate_workflow_schema(invalid)


def test_standalone_validation_still_checks_cycles(monkeypatch):
    without_checkout(monkeypatch)
    cyclic = graph()
    cyclic["nodes"][0]["depends_on"] = ["read"]
    assert any("cycle" in error for error in validator.validate_workflow_graph(cyclic))


def test_schema_in_a_discovered_checkout_remains_effective(monkeypatch, tmp_path):
    monkeypatch.delenv("HYPERVISOR_REPO_ROOT", raising=False)
    monkeypatch.setattr(validator, "find_repo_root", lambda: tmp_path)
    path = tmp_path / "schemas/workflow_graph.schema.json"
    path.parent.mkdir()
    path.write_text('{"required": ["custom_field"]}', encoding="utf-8")
    assert any("custom_field" in error for error in validator.validate_workflow_schema(graph()))


def test_explicit_root_cannot_silently_switch_to_packaged_schema(monkeypatch, tmp_path):
    root = tmp_path / "explicit"
    monkeypatch.setenv("HYPERVISOR_REPO_ROOT", str(root))
    with pytest.raises(FileNotFoundError):
        validator.validate_workflow_schema(graph())
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        validator.validate_workflow_schema(graph())
    path = root / "schemas/workflow_graph.schema.json"
    path.parent.mkdir()
    path.write_text("{", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        validator.validate_workflow_schema(graph())
    path.write_text('{"required": ["specific"]}', encoding="utf-8")
    assert any("specific" in error for error in validator.validate_workflow_schema(graph()))
