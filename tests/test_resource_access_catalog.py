"""Tests for TellMesh `wellmanifest.resource-access-catalog/v1` export and URTLog sync."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from uri3.doctor.resource_access import (
    BOUNDARY,
    SCHEMA_ID,
    SCHEMA_URI,
    SERVICE_ACCESS_DETAIL_REF,
    export_tellmesh_resource_access_catalog,
    sync_tellmesh_catalog_to_urtlog,
)

_CONFORMANCE_PATH = Path("/home/tom/github/wellmanifest/account-runtime/standard/resource_access_conformance.py")


def _load_account_runtime_conformance():
    if not _CONFORMANCE_PATH.is_file():
        return None
    std_dir = str(_CONFORMANCE_PATH.parent.parent)
    if std_dir not in sys.path:
        sys.path.insert(0, std_dir)
    spec = importlib.util.spec_from_file_location("resource_access_conformance", _CONFORMANCE_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _write_fixture_workspace(root: Path, monkeypatch) -> Path:
    (root / "config").mkdir(parents=True)
    (root / "deployments").mkdir(parents=True)
    (root / "contracts").mkdir(parents=True)
    (root / "registry").mkdir(parents=True)

    (root / "config" / "ssh.uri.yaml").write_text(
        "spec:\n  defaults:\n    password: vault://uritime.urtlog/urn:tellmesh:cred:ssh-pass\n",
        encoding="utf-8",
    )
    (root / "config" / "deployments.uri.yaml").write_text(
        (
            "spec:\n"
            "  defaults:\n"
            "    env:\n"
            "      RESOURCE_RUNTIME_URL: http://localhost:8000\n"
            "  deployments:\n"
            "    weather-map-agent.local:\n"
            "      env:\n"
            "        OPENROUTER_API_KEY: vault://uritime.urtlog/urn:tellmesh:cred:openrouter-key\n"
            "        LOCAL_SECRET: top-secret-plaintext-should-never-leak\n"
        ),
        encoding="utf-8",
    )
    (root / "deployments" / "agent_deployments.yaml").write_text(
        (
            "deployments:\n"
            "- id: weather-map-agent.local\n"
            "  agent_ref: agent://weather-map-agent\n"
            "  health_uri: http://localhost:8101/health/\n"
            "  card_uri: http://localhost:8101/.well-known/agent-card.json\n"
        ),
        encoding="utf-8",
    )
    (root / "contracts" / "resources.yaml").write_text(
        (
            "resources:\n"
            "- uri: resource://users/{user_id}\n"
            "  projection: users_view\n"
            "  schema: app.users.v1.UserView\n"
            "  owner_agent: user-agent\n"
        ),
        encoding="utf-8",
    )

    fake_touri = SimpleNamespace(
        load_registry=lambda _path: [
            SimpleNamespace(
                capability=SimpleNamespace(id="weather.forecast.read", kind="query", scheme="weather", operation="read")
            ),
            SimpleNamespace(
                capability=SimpleNamespace(id="docker.stack.restart", kind="actuate", scheme="docker", operation="up")
            ),
        ]
    )
    monkeypatch.setitem(sys.modules, "touri.loader", fake_touri)
    return root


def test_export_tellmesh_resource_access_catalog_conforms(tmp_path: Path, monkeypatch) -> None:
    root = _write_fixture_workspace(tmp_path, monkeypatch)
    catalog = export_tellmesh_resource_access_catalog(root, registry_path=root / "registry")

    assert catalog["$schema"] == SCHEMA_URI
    assert catalog["schema"] == SCHEMA_ID
    assert catalog["boundary"] == BOUNDARY
    serialized = json.dumps(catalog)
    assert "top-secret-plaintext-should-never-leak" not in serialized

    by_kind = {}
    for res in catalog["resources"]:
        by_kind.setdefault(res["kind"], []).append(res)

    cred_refs = by_kind["credential-ref"]
    assert {c["address"] for c in cred_refs} == {
        "vault://uritime.urtlog/urn:tellmesh:cred:ssh-pass",
        "vault://uritime.urtlog/urn:tellmesh:cred:openrouter-key",
    }
    assert all(c["invocable"] is False and c["effects"] == [] for c in cred_refs)

    services = by_kind["service"]
    assert len(services) == 1
    assert services[0]["address"] == "http://localhost:8101/health"
    assert SERVICE_ACCESS_DETAIL_REF in services[0]["detailRefs"]
    assert len(services[0]["requires"]) == 1

    ops = by_kind["operation"]
    assert [o["address"] for o in ops] == ["proc://tellmesh/capability/weather.forecast.read"]
    assert len(catalog["gaps"]) == 1
    assert catalog["gaps"][0]["requiredCapability"] == "docker.stack.restart"

    conf = _load_account_runtime_conformance()
    if conf is not None:
        contracts = conf.ResourceAccessContracts()
        conf.validate_resource_access(contracts, catalog)


def test_sync_tellmesh_catalog_to_urtlog_roundtrip(tmp_path: Path, monkeypatch) -> None:
    root = _write_fixture_workspace(tmp_path, monkeypatch)
    catalog = export_tellmesh_resource_access_catalog(root, registry_path=root / "registry")

    upserted = []

    class FakeRegistry:
        def upsert(self, entry) -> None:
            upserted.append(entry)

    class FakeUrtClient:
        def __init__(self, _state_dir: Path, *, source: str, repository: str) -> None:
            self.source = source
            self.repository = repository
            self.registry = FakeRegistry()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    fake_urtlog = SimpleNamespace(
        UrtClient=FakeUrtClient,
        RegistryEntry=lambda **kw: kw,
    )
    monkeypatch.setitem(sys.modules, "urtlog", fake_urtlog)

    disabled = sync_tellmesh_catalog_to_urtlog(catalog, state_dir="")
    assert disabled == {"synced": False, "count": 0, "reason": "disabled"}

    res = sync_tellmesh_catalog_to_urtlog(catalog, state_dir=tmp_path / "urt_state")
    assert res == {"synced": True, "count": len(catalog["resources"])}
    assert any(
        item["kind"] == "urn"
        and item["sensitivity"] == "secret"
        and item["address"] == "urn:tellmesh:cred:openrouter-key"
        for item in upserted
    )
    assert any(item["kind"] == "url" and item["address"] == "http://localhost:8101/health" for item in upserted)


def test_collect_touri_capabilities_yaml_fallback_when_touri_import_fails(tmp_path: Path, monkeypatch) -> None:
    root = _write_fixture_workspace(tmp_path, monkeypatch)
    reg = root / "registry"
    (reg / "weather_dry_run.uri.capability.yaml").write_text(
        (
            "version: 1\n"
            "capability:\n"
            "  id: workflow.weather.flow\n"
            "  scheme: workflow\n"
            "  operation: plan\n"
            "  kind: query\n"
        ),
        encoding="utf-8",
    )
    (reg / "bank_transfer.uri.capability.yaml").write_text(
        (
            "version: 1\n"
            "capability:\n"
            "  id: workflow.bank.batch_transfer\n"
            "  scheme: workflow\n"
            "  operation: run\n"
            "  kind: command\n"
        ),
        encoding="utf-8",
    )
    monkeypatch.setitem(sys.modules, "touri.loader", None)

    catalog = export_tellmesh_resource_access_catalog(root, registry_path=reg)
    ops = [res for res in catalog["resources"] if res["kind"] == "operation"]
    assert [op["address"] for op in ops] == ["proc://tellmesh/capability/workflow.weather.flow"]
    assert ops[0]["invocable"] is True
    assert ops[0]["effects"] == ["read"]
    assert len(catalog["gaps"]) == 1
    assert catalog["gaps"][0]["requiredCapability"] == "workflow.bank.batch_transfer"

    conf = _load_account_runtime_conformance()
    if conf is not None:
        contracts = conf.ResourceAccessContracts()
        conf.validate_resource_access(contracts, catalog)
