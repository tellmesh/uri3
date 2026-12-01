"""URI resolver tests for uri3."""

from __future__ import annotations

import os
import warnings

import pytest

from uri3.resolvers.router import Uri3Router, call, resolve


def test_env_uri_resolution(monkeypatch):
    monkeypatch.delenv("URI3_ENV_ALLOW_PLAINTEXT", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "secret")
    result = resolve("env://OPENROUTER_API_KEY")
    assert result.kind == "env"
    assert result.target["ref"] == "env://OPENROUTER_API_KEY"
    assert result.target["exists"] is True
    assert result.target["present"] is True
    assert result.target["redacted"] is True
    assert "value" not in result.target

    monkeypatch.setenv("URI3_ENV_ALLOW_PLAINTEXT", "1")
    unredacted = resolve("env://OPENROUTER_API_KEY")
    assert unredacted.target["redacted"] is False
    assert unredacted.target["value"] == "secret"


def test_llm_uri_resolution():
    result = resolve("llm://openrouter/qwen/qwen3-coder-next")
    assert result.kind == "llm"
    assert result.target["provider"] == "openrouter"
    key_uri = result.target["api_key_uri"]
    assert key_uri.startswith("env://") and key_uri.endswith("OPENROUTER_API_KEY")


def test_pypi_uri_resolution():
    result = resolve("pypi://httpx")
    assert result.target["package"] == "httpx"


def test_python_uri_resolution():
    result = resolve("python://nl2uri.planner:rule_based_plan")
    assert result.target["module"] == "nl2uri.planner"
    assert result.target["function"] == "rule_based_plan"


def test_http_uri_resolution():
    result = resolve("https://example.com/health")
    assert result.target["transport"] == "http"


def test_a2a_uri_resolution():
    result = resolve("a2a://weather-map-agent/.well-known/agent-card.json")
    assert result.target["protocol"] == "a2a"
    assert result.target["agent"] == "weather-map-agent"


def test_mcp_uri_resolution():
    result = resolve("mcp://filesystem/tools/list")
    assert result.target["protocol"] == "mcp"


def test_resource_uri_resolution():
    result = resolve("domain://weather-map")
    assert result.kind == "domain"
    assert result.target["namespace"] == "weather-map"


def test_python_call():
    result = call("python://copy:deepcopy", {"prompt": "weather map"})
    assert result == {"prompt": "weather map"}


def test_env_call_set_persist_refused_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("URI3_ENV_ALLOW_PERSIST", raising=False)
    monkeypatch.setattr("uri3.resolvers.env_resolver._repo_root", lambda root=None: tmp_path)
    with pytest.raises(PermissionError, match="disabled by default"):
        call("env://HYPERVISOR_SSH_PASSWORD?action=set&value=deploy&persist=1")
    assert not (tmp_path / ".env").exists()


def test_env_call_set_persists_to_dotenv_when_opted_in(tmp_path, monkeypatch):
    monkeypatch.delenv("HYPERVISOR_SSH_PASSWORD", raising=False)
    monkeypatch.setenv("URI3_ENV_ALLOW_PERSIST", "1")
    env_path = tmp_path / ".env"
    monkeypatch.setattr("uri3.resolvers.env_resolver._repo_root", lambda root=None: tmp_path)
    result = call("env://HYPERVISOR_SSH_PASSWORD?action=set&value=deploy&persist=1")
    assert result["action"] == "set"
    assert result["persisted"] is True
    assert os.environ["HYPERVISOR_SSH_PASSWORD"] == "deploy"
    assert "HYPERVISOR_SSH_PASSWORD=deploy" in env_path.read_text(encoding="utf-8")
    assert (env_path.stat().st_mode & 0o777) == 0o600
    with pytest.raises(ValueError, match="repository .env"):
        call("env://HYPERVISOR_SSH_PASSWORD?action=set&value=deploy&persist=../escape")


def test_env_call_set_updates_existing_key(tmp_path, monkeypatch):
    monkeypatch.setenv("URI3_ENV_ALLOW_PERSIST", "1")
    env_path = tmp_path / ".env"
    env_path.write_text("HYPERVISOR_SSH_PASSWORD=old\nOTHER=1\n", encoding="utf-8")
    monkeypatch.setattr("uri3.resolvers.env_resolver._repo_root", lambda root=None: tmp_path)
    result = call("env://HYPERVISOR_SSH_PASSWORD?action=set&value=new&persist=.env")
    assert result["persisted"] is True
    text = env_path.read_text(encoding="utf-8")
    assert "HYPERVISOR_SSH_PASSWORD=new" in text
    assert "HYPERVISOR_SSH_PASSWORD=old" not in text
    assert "OTHER=1" in text


def test_router_resolve_returns_uri_resolution():
    result = Uri3Router().resolve("pypi://httpx")
    assert isinstance(result, type(resolve("pypi://httpx")))


def test_unsupported_scheme():
    with pytest.raises(ValueError, match="Unsupported URI scheme"):
        resolve("unknown://foo")


def test_deprecated_uri2llm_reexport():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        from hypervisor.uri2llm import resolve as legacy_resolve

        result = legacy_resolve("pypi://httpx")
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
    assert result.target["package"] == "httpx"
