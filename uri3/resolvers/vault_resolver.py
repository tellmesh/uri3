"""URTLog UrnVault (`vault://`, `secret://`) and UriBus (`proc://`) resolvers.

Public resolution returns redacted metadata only; secret material is read
exclusively through `read_vault_secret()` at explicit secret-consuming
boundaries (`resolve_secrets=True`).
"""
from __future__ import annotations

import base64
from contextlib import ExitStack, closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from uri3.config.repo_root import config_repo_root as _repo_root

_VALID_SEGMENT = re.compile(r"\A[A-Za-z0-9._:-]+\Z")
_VALID_AUTHORITY = re.compile(r"\A[a-z0-9][a-z0-9.-]*\Z")
_SHA256_HEX = re.compile(r"\A[0-9a-f]{64}\Z")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CONTROL_KEYS = frozenset({"actor", "roles", "groups", "clearance", "tenant", "idempotency_key"})
_DEFAULT_URTLOG_ROLES = ("assistant", "ops")
_DEFAULT_URTLOG_GROUPS = ("ops",)
_DEFAULT_URTLOG_CLEARANCE = "internal"


def _parse_csv_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    parsed = tuple(item.strip() for item in raw.split(",") if item.strip())
    return parsed or default


def _default_urtlog_clearance() -> str:
    return os.environ.get("URI3_URTLOG_CLEARANCE", "").strip() or _DEFAULT_URTLOG_CLEARANCE


def resolve_urtlog_state_dir(root: Path | None = None) -> Path | None:
    """Return the active URTLog state directory if configured or present locally."""
    env_dir = os.environ.get("URTLOG_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    candidate = _repo_root(root) / ".urtlog"
    return candidate if candidate.is_dir() else None


def _reject_unsafe_chars(uri: str, label: str) -> None:
    if (
        not isinstance(uri, str)
        or not uri
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in uri)
        or any(ch in uri for ch in ("?", "#", "\\"))
    ):
        raise ValueError(f"{label} URI must not contain whitespace, query, fragment, or backslash")


def parse_vault_uri(uri: str) -> tuple[str, str, str]:
    """Parse `vault://` or `secret://` into `(scheme, authority, urn)` fail-closed."""
    _reject_unsafe_chars(uri, "vault")
    parsed = urlsplit(uri)
    scheme = parsed.scheme.lower()
    if scheme not in {"vault", "secret"}:
        raise ValueError(f"Unsupported vault URI scheme: {parsed.scheme}")
    if "@" in parsed.netloc or not _VALID_AUTHORITY.fullmatch(parsed.netloc):
        raise ValueError(f"Unsafe or missing vault authority: {uri}")
    rel = parsed.path.lstrip("/")
    if not rel or "//" in rel or rel.endswith("/"):
        raise ValueError(f"Vault URI requires a clean resource path: {uri}")
    if rel.startswith("urn:"):
        parts = rel[4:].split(":")
        if len(parts) < 2 or any(not p or p in {".", ".."} or not _VALID_SEGMENT.fullmatch(p) for p in parts):
            raise ValueError(f"Unsafe vault URN: {uri}")
        return scheme, parsed.netloc, rel
    if rel.startswith("ni:///"):
        if any(seg in {"", ".", ".."} for seg in rel[6:].split("/")):
            raise ValueError(f"Unsafe vault ni:// URN: {uri}")
        return scheme, parsed.netloc, rel
    segs = rel.split("/")
    if any(not s or s in {".", ".."} or not _VALID_SEGMENT.fullmatch(s) for s in segs):
        raise ValueError(f"Unsafe vault path segment: {uri}")
    tail = segs[1:] if segs[0] == "cred" and len(segs) > 1 else segs
    return scheme, parsed.netloc, f"urn:{parsed.netloc}:cred:{':'.join(tail)}"


def parse_proc_uri(uri: str) -> tuple[str, str]:
    """Parse `proc://<service>/<process>/<action>` into `(uri, op_path)` fail-closed."""
    _reject_unsafe_chars(uri, "proc")
    parsed = urlsplit(uri)
    if parsed.scheme.lower() != "proc":
        raise ValueError(f"Unsupported proc URI scheme: {parsed.scheme}")
    if "@" in parsed.netloc or not _VALID_AUTHORITY.fullmatch(parsed.netloc):
        raise ValueError(f"Unsafe or missing proc service: {uri}")
    rel = parsed.path.lstrip("/")
    if not rel or "//" in rel or rel.endswith("/"):
        raise ValueError(f"proc:// URI requires process/action path: {uri}")
    segs = rel.split("/")
    if len(segs) < 2 or any(not s or s in {".", ".."} or not _VALID_SEGMENT.fullmatch(s) for s in segs):
        raise ValueError(f"Unsafe proc:// path segment: {uri}")
    return uri, "op/proc/" + "/".join([parsed.netloc.lower(), *(s.lower() for s in segs)])


def _meta_path(vault_root: Path, urn: str) -> Path:
    key = hashlib.sha256(urn.encode("utf-8")).hexdigest()
    return vault_root / "meta" / f"{key}.json"


def _assert_regular_no_symlink(path: Path, stop_at: Path) -> None:
    cur = path
    while True:
        if cur.is_symlink():
            raise ValueError(f"Symlink rejected in vault path: {cur}")
        if cur == stop_at or cur == cur.parent:
            break
        cur = cur.parent


def _read_meta(vault_root: Path, urn: str) -> dict[str, Any] | None:
    meta_file = _meta_path(vault_root, urn)
    if not meta_file.exists():
        return None
    _assert_regular_no_symlink(meta_file, vault_root)
    if not meta_file.is_file():
        return None
    return json.loads(meta_file.read_text(encoding="utf-8"))


def resolve_vault(uri: str, *, root: Path | None = None) -> dict[str, Any]:
    """Resolve `vault://` or `secret://` to redacted metadata only (never secret bytes)."""
    scheme, authority, urn = parse_vault_uri(uri)
    state_dir = resolve_urtlog_state_dir(root)
    meta = _read_meta(state_dir / "vault", urn) if state_dir is not None else None
    exists = meta is not None
    return {
        "scheme": scheme,
        "ref": uri,
        "urn": urn,
        "authority": authority,
        "exists": exists,
        "present": exists,
        "sensitivity": meta.get("sensitivity", "secret") if meta else "secret",
        "digest": meta.get("digest") if meta else None,
        "redacted": True,
    }


def read_vault_secret(uri: str, *, principal: str = "tellmesh:uri3", root: Path | None = None) -> str | None:
    """Internal secret boundary reading `UrnVault` plaintext bytes for `resolve_secrets=True`."""
    _, _, urn = parse_vault_uri(uri)
    state_dir = resolve_urtlog_state_dir(root)
    if state_dir is None:
        return None
    vault_root = state_dir / "vault"
    if not vault_root.is_dir():
        return None
    try:
        from urtlog.security import AccessContext, UrnVault
    except ImportError:
        UrnVault = None  # type: ignore[assignment]
        AccessContext = None  # type: ignore[assignment]

    if UrnVault is not None and AccessContext is not None:
        vault = UrnVault(vault_root)
        try:
            raw, _ = vault.get(urn, AccessContext(principal=principal, max_sensitivity="secret"))
        except KeyError:
            return None
        return raw.decode("utf-8")

    meta = _read_meta(vault_root, urn)
    if meta is None:
        return None
    sha = str(meta.get("sha256") or "")
    if not _SHA256_HEX.fullmatch(sha):
        raise ValueError("Invalid vault metadata sha256")
    blob_path = vault_root / "blobs" / sha
    _assert_regular_no_symlink(blob_path, vault_root)
    raw = blob_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Vault blob digest mismatch")
    return raw.decode("utf-8")


def _chmod_private(path: Path, mode: int) -> None:
    if path.exists() and not path.is_symlink():
        os.chmod(path, mode)


def put_vault_secret(
    uri: str,
    value: str,
    *,
    principal: str = "tellmesh:uri3",
    root: Path | None = None,
) -> dict[str, Any]:
    """Store secret bytes in `UrnVault` (and register the URN in `UnifiedRegistry` when available)."""
    if not isinstance(value, str) or value == "":
        raise ValueError("vault put requires non-empty string value")
    scheme, _, urn = parse_vault_uri(uri)
    state_dir = resolve_urtlog_state_dir(root) or (_repo_root(root) / ".urtlog")
    vault_root = state_dir / "vault"
    for directory in (state_dir, vault_root, vault_root / "blobs", vault_root / "meta"):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        _chmod_private(directory, 0o700)

    try:
        from urtlog.registry import UnifiedRegistry
        from urtlog.security import UrnVault
    except ImportError:
        UrnVault = None  # type: ignore[assignment]
        UnifiedRegistry = None  # type: ignore[assignment]

    raw = value.encode("utf-8")
    hex_digest = hashlib.sha256(raw).hexdigest()
    if UrnVault is not None:
        vault = UrnVault(vault_root)
        ref = vault.put(urn, value, sensitivity="secret", owner_principal=principal, media_type="text/plain")
        digest = ref.digest
        if UnifiedRegistry is not None:
            with closing(UnifiedRegistry(state_dir)) as reg:
                reg.register_urn(
                    urn,
                    owner=principal,
                    system="vault",
                    description=f"Vault credential ref {urn}",
                    sensitivity="secret",
                    revision=digest or "vault",
                )
    else:
        digest = "ni:///sha-256;" + base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")
        blob_path = vault_root / "blobs" / hex_digest
        if not blob_path.exists():
            blob_path.write_bytes(raw)
        meta = {
            "urn": urn,
            "res_path": "res/" + "/".join(urn[4:].split(":")) if urn.startswith("urn:") else "res/ni",
            "digest": digest,
            "sha256": hex_digest,
            "size_bytes": len(raw),
            "media_type": "text/plain",
            "sensitivity": "secret",
            "owner_principal": principal,
            "commissioned_by": principal,
            "recipients": [],
            "allowed_principals": [],
            "allowed_roles": [],
            "allowed_groups": [],
        }
        _meta_path(vault_root, urn).write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    _chmod_private(vault_root / "blobs" / hex_digest, 0o600)
    _chmod_private(_meta_path(vault_root, urn), 0o600)
    return {
        "scheme": scheme,
        "action": "put",
        "ref": uri,
        "urn": urn,
        "digest": digest,
        "persisted": True,
        "redacted": True,
    }


def call_vault(uri: str, payload: dict[str, Any] | None = None, *, root: Path | None = None) -> dict[str, Any]:
    """Execute explicit `put` writes on `vault://` / `secret://` (never exposes plaintext)."""
    data = payload or {}
    if data.get("action") != "put":
        raise ValueError("vault:// call requires payload action='put' (use resolve for metadata lookup)")
    value = data.get("value")
    if not isinstance(value, str) or value == "":
        raise ValueError("vault:// put requires non-empty string 'value' in payload")
    principal = str(data.get("principal") or "tellmesh:uri3")
    return put_vault_secret(uri, value, principal=principal, root=root)


def resolve_proc(uri: str, *, principal: str = "tellmesh:uri3", root: Path | None = None) -> dict[str, Any]:
    """Resolve `proc://` operation metadata against `urtlog.UnifiedRegistry` (fail-closed)."""
    norm_uri, op_path = parse_proc_uri(uri)
    state_dir = resolve_urtlog_state_dir(root)
    entry: dict[str, Any] | None = None
    builtin_route = False
    if state_dir is not None:
        if (state_dir / "registry.sqlite3").is_file():
            try:
                from urtlog.registry import UnifiedRegistry
                from urtlog.security import AccessContext

                ctx = AccessContext(
                    principal=principal,
                    roles=frozenset(_parse_csv_env("URI3_URTLOG_ROLES", _DEFAULT_URTLOG_ROLES)),
                    groups=frozenset(_parse_csv_env("URI3_URTLOG_GROUPS", _DEFAULT_URTLOG_GROUPS)),
                    max_sensitivity=_default_urtlog_clearance(),
                )
                with closing(UnifiedRegistry(state_dir)) as reg:
                    rows = reg.search(ctx, kind="uri", prefix=op_path, limit=8)
                    entry = next((row for row in rows if row.get("address") == norm_uri), None)
            except ImportError:
                entry = None
        if norm_uri.startswith("proc://uribus/"):
            try:
                from urtlog.uribus_domain_routes import DOMAIN_URIBUS_HANDLERS, REQUIRED_CORE_ROUTES
                from urtlog.uribus_task_bridge import FACADE_URIBUS_HANDLERS

                known_routes = set(REQUIRED_CORE_ROUTES) | set(DOMAIN_URIBUS_HANDLERS) | set(FACADE_URIBUS_HANDLERS)
                builtin_route = norm_uri in known_routes
            except ImportError:
                builtin_route = False
    return {
        "scheme": "proc",
        "uri": norm_uri,
        "op_path": op_path,
        "registered": entry is not None,
        "builtin_route": builtin_route,
        "available": False,
        "entry": entry,
    }


def call_proc(uri: str, payload: dict[str, Any] | None = None, *, root: Path | None = None) -> Any:
    """Dispatch `proc://` through literal-loopback `URTLOG_API_URL` or local `urtlog.UriBus`."""
    norm_uri, _ = parse_proc_uri(uri)
    raw = dict(payload or {})
    arguments = dict(raw["arguments"]) if isinstance(raw.get("arguments"), dict) else {
        k: v for k, v in raw.items() if k not in _CONTROL_KEYS
    }
    actor = str(raw.get("actor") or "tellmesh:uri3")
    raw_roles = raw.get("roles")
    roles = (
        tuple(str(r).strip() for r in raw_roles if str(r).strip())
        if isinstance(raw_roles, (list, tuple, set, frozenset)) and raw_roles
        else _parse_csv_env("URI3_URTLOG_ROLES", _DEFAULT_URTLOG_ROLES)
    )
    raw_groups = raw.get("groups")
    groups = (
        tuple(str(g).strip() for g in raw_groups if str(g).strip())
        if isinstance(raw_groups, (list, tuple, set, frozenset)) and raw_groups
        else _parse_csv_env("URI3_URTLOG_GROUPS", _DEFAULT_URTLOG_GROUPS)
    )
    clearance = str(raw.get("clearance") or _default_urtlog_clearance()).strip() or _DEFAULT_URTLOG_CLEARANCE
    tenant = str(raw.get("tenant") or "default")
    idem_key = str(raw["idempotency_key"]) if raw.get("idempotency_key") else None

    api_url = os.environ.get("URTLOG_API_URL", "").strip()
    if api_url:
        parsed = urlsplit(api_url)
        if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
            raise ValueError("URTLOG_API_URL only permits literal loopback HTTP origins")
        body = json.dumps(
            {
                "uri": norm_uri,
                "arguments": arguments,
                "actor": actor,
                "roles": list(roles),
                "groups": list(groups),
                "clearance": clearance,
                "tenant": tenant,
                **({"idempotency_key": idem_key} if idem_key else {}),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = Request(
            f"{parsed.scheme}://{parsed.netloc}/v1/uribus/call",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Urtlog-Principal": actor,
                "X-Urtlog-Roles": ",".join(roles),
                "X-Urtlog-Groups": ",".join(groups),
                "X-Urtlog-Clearance": clearance,
            },
            method="POST",
        )
        opener = build_opener(ProxyHandler({}))
        with opener.open(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    state_dir = resolve_urtlog_state_dir(root)
    if state_dir is None:
        raise ValueError("proc:// call requires URTLOG_API_URL or URTLOG_STATE_DIR")
    from urtlog.registry import UnifiedRegistry
    from urtlog.security import UrnVault
    from urtlog.server import UrtServiceFacade
    from urtlog.store import UrtLogStore

    with ExitStack() as stack:
        store = stack.enter_context(closing(UrtLogStore(state_dir)))
        registry = stack.enter_context(closing(UnifiedRegistry(state_dir)))
        facade = UrtServiceFacade(store, UrnVault(state_dir / "vault"), registry)
        return facade.uribus.call(norm_uri, arguments, actor=actor, roles=roles, tenant=tenant, idempotency_key=idem_key)


@dataclass(frozen=True)
class VaultResolver:
    scheme: str = "vault"

    def resolve(self, uri: str) -> dict[str, Any]:
        return resolve_vault(uri)

    def call(self, uri: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return call_vault(uri, payload)


@dataclass(frozen=True)
class SecretResolver:
    scheme: str = "secret"

    def resolve(self, uri: str) -> dict[str, Any]:
        return resolve_vault(uri)

    def call(self, uri: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return call_vault(uri, payload)


@dataclass(frozen=True)
class ProcResolver:
    scheme: str = "proc"

    def resolve(self, uri: str) -> dict[str, Any]:
        return resolve_proc(uri)

    def call(self, uri: str, payload: dict[str, Any] | None = None) -> Any:
        return call_proc(uri, payload)
