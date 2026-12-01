"""Tests for URTLog UrnVault (`vault://`, `secret://`) and UriBus (`proc://`) resolution."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from uri3.config.llm_profile_builder import resolve_profile_api_key
from uri3.config.ssh_auth import resolve_ssh_password
from uri3.config.uri_yaml import resolve_uri_values
from uri3.resolvers.router import call, resolve
from uri3.resolvers.ssh_resolver import parse_ssh_uri
from uri3.resolvers.vault_resolver import parse_vault_uri, read_vault_secret


def test_parse_vault_uri_canonical_forms() -> None:
    assert parse_vault_uri("vault://uritime.urtlog/urn:tellmesh:cred:ssh-pass") == (
        "vault",
        "uritime.urtlog",
        "urn:tellmesh:cred:ssh-pass",
    )
    assert parse_vault_uri("vault://tellmesh/ssh-pass") == (
        "vault",
        "tellmesh",
        "urn:tellmesh:cred:ssh-pass",
    )
    assert parse_vault_uri("secret://tellmesh/cred/ssh-pass") == (
        "secret",
        "tellmesh",
        "urn:tellmesh:cred:ssh-pass",
    )


@pytest.mark.parametrize(
    "bad_uri",
    [
        "vault://tellmesh/ssh-pass?value=leak",
        "vault://tellmesh/ssh-pass#frag",
        "vault://user:pass@tellmesh/ssh-pass",
        "vault://tellmesh/../escape",
        "proc://tellmesh/registry/../escape",
        "proc://tellmesh/onlyone",
        "proc://user:pass@tellmesh/a/b",
        "proc://tellmesh/a/b?q=1",
    ],
)
def test_unsafe_vault_and_proc_uris_rejected(bad_uri: str) -> None:
    with pytest.raises(ValueError):
        resolve(bad_uri)


def test_vault_put_redacted_resolve_and_secret_consumers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_dir = tmp_path / "urtlog-state"
    monkeypatch.setenv("URTLOG_STATE_DIR", str(state_dir))
    monkeypatch.delenv("HYPERVISOR_SSH_PASSWORD", raising=False)
    monkeypatch.delenv("SSHPASS", raising=False)
    monkeypatch.delenv("SSH_DEPLOY_PASSWORD", raising=False)

    uri = "vault://uritime.urtlog/urn:tellmesh:cred:hypervisor-ssh-password"
    receipt = call(uri, {"action": "put", "value": "vault-secret-123"})
    assert receipt["persisted"] is True
    assert receipt["redacted"] is True
    assert "vault-secret-123" not in json.dumps(receipt)

    resolved = resolve(uri)
    assert resolved.kind == "vault"
    assert resolved.target["exists"] is True
    assert resolved.target["present"] is True
    assert resolved.target["redacted"] is True
    assert "value" not in resolved.target
    assert "vault-secret-123" not in json.dumps(resolved.target)

    assert resolve_uri_values({"pw": uri}, resolve_secrets=False) == {"pw": uri}
    assert resolve_uri_values({"pw": uri}, resolve_secrets=True) == {"pw": "vault-secret-123"}
    assert resolve_profile_api_key(uri, resolve_secrets=True) == "vault-secret-123"

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "ssh.uri.yaml").write_text(
        f"version: 1\ndefaults:\n  password: {uri}\n",
        encoding="utf-8",
    )
    ref = parse_ssh_uri("ssh://deploy@localhost:2222/opt/agents")
    assert resolve_ssh_password(ref, root=tmp_path) == "vault-secret-123"


def test_vault_fallback_without_urtlog_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_dir = tmp_path / "fallback-state"
    monkeypatch.setenv("URTLOG_STATE_DIR", str(state_dir))
    for mod in list(sys.modules):
        if mod == "urtlog" or mod.startswith("urtlog."):
            monkeypatch.delitem(sys.modules, mod, raising=False)
    monkeypatch.setitem(sys.modules, "urtlog", None)

    uri = "vault://tellmesh/openrouter-api-key"
    receipt = call(uri, {"action": "put", "value": "or-fallback-key"})
    assert receipt["urn"] == "urn:tellmesh:cred:openrouter-api-key"
    assert receipt["redacted"] is True
    meta = resolve(uri)
    assert meta.target["exists"] is True and "value" not in meta.target
    assert read_vault_secret(uri) == "or-fallback-key"


def test_proc_resolve_via_registry_and_call_via_uribus(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from urtlog.registry import RegistryEntry, UnifiedRegistry
    from urtlog.security import UrnVault
    from urtlog.store import UrtLogStore

    state_dir = tmp_path / "bus-state"
    monkeypatch.setenv("URTLOG_STATE_DIR", str(state_dir))
    monkeypatch.delenv("URTLOG_API_URL", raising=False)

    proc_uri = "proc://tellmesh/registry/services/query/list"
    with closing(UnifiedRegistry(state_dir)) as reg:
        reg.upsert(
            RegistryEntry(
                entry_id="tellmesh-svc-list",
                kind="uri",
                address=proc_uri,
                owner="tellmesh",
                system="tellmesh",
                description="List TellMesh services",
                effects=("read",),
            )
        )

    res = resolve(proc_uri)
    assert res.kind == "proc"
    assert res.target["registered"] is True
    assert res.target["available"] is False

    # Built-in UriBus handler executes and records PLAN->LOG in UrtLogStore.
    ping_res = call("proc://uribus/system/ping", {"probe": 1})
    assert ping_res["ok"] is True
    assert ping_res["result"]["pong"] is True

    conf_res = call("proc://uribus/profile/conformance", {})
    assert conf_res["ok"] is True
    assert conf_res["result"]["compliant"] is True

    dev_res = call("proc://uribus/device/discover", {"limit": 5})
    assert dev_res["ok"] is True
    assert dev_res["result"]["schema"] == "uritime.uribus.domain-discover/v1"

    metrics_res = call("proc://uribus/metrics/plan-to-log", {"window_seconds": 3600})
    assert metrics_res["ok"] is True
    assert metrics_res["result"]["schema"] == "uritime.uribus.plan-to-log-metrics/v1"
    reuse_res = call("proc://uribus/telemetry/reuse-summary", {"window_seconds": 3600})
    assert reuse_res["ok"] is True
    with closing(UrtLogStore(state_dir)) as store:
        assert store.conn.execute("SELECT count(*) FROM events").fetchone()[0] >= 2


def test_proc_call_loopback_http_and_rejects_remote_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("URTLOG_API_URL", "https://remote.example.test:8799")
    with pytest.raises(ValueError, match="loopback"):
        call("proc://uribus/system/ping", {})

    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            received.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(self.rfile.read(length)),
                }
            )
            payload = json.dumps({"ok": True, "result": {"pong": True}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        monkeypatch.setenv("URTLOG_API_URL", f"http://127.0.0.1:{srv.server_address[1]}")
        out = call("proc://uribus/telemetry/reuse-summary", {"arguments": {"window_seconds": 3600}})
        assert out["ok"] is True
        assert received[0]["path"] == "/v1/uribus/call"
        assert received[0]["body"]["uri"] == "proc://uribus/telemetry/reuse-summary"
        assert received[0]["body"]["arguments"] == {"window_seconds": 3600}
        assert received[0]["body"]["roles"] == ["assistant", "ops"]
        assert received[0]["headers"]["x-urtlog-principal"] == "tellmesh:uri3"
        assert received[0]["headers"]["x-urtlog-roles"] == "assistant,ops"
        assert received[0]["headers"]["x-urtlog-groups"] == "ops"
        assert received[0]["headers"]["x-urtlog-clearance"] == "internal"

        monkeypatch.setenv("URI3_URTLOG_ROLES", "ops,validator")
        monkeypatch.setenv("URI3_URTLOG_GROUPS", "ops,audit")
        out_custom = call("proc://uribus/system/ping", {"probe": 2})
        assert out_custom["ok"] is True
        assert received[1]["body"]["roles"] == ["ops", "validator"]
        assert received[1]["headers"]["x-urtlog-roles"] == "ops,validator"
        assert received[1]["headers"]["x-urtlog-groups"] == "ops,audit"
    finally:
        srv.shutdown()
        srv.server_close()
