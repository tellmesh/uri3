"""Export TellMesh configurations and capabilities as `wellmanifest.resource-access-catalog/v1` and sync to URTLog."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import urllib.parse
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

SCHEMA_URI = "https://wellmanifest.dev/schemas/resource-access/v1"
SCHEMA_ID = "wellmanifest.resource-access-catalog/v1"
CATALOG_ID = "tellmesh-uri3-resource-access"
SOURCE_REF = "registry://tellmesh.dev/uri3/resource-access/v1"
SERVICE_ACCESS_DETAIL_REF = "schema://wellmanifest.dev/service-access/v1"
TELLMESH_RESOURCE_DETAIL_REF = "schema://tellmesh.dev/contracts/resources/v1"
TELLMESH_CAPABILITY_DETAIL_REF = "schema://tellmesh.dev/touri/capability/v1"
DEFAULT_OWNER_REF = "repository://github.com/tellmesh/tellmesh"

BOUNDARY = {
    "acts": False,
    "authority": "evidence-only",
    "knowledgeGrantsAuthority": False,
    "credentialValuesAllowed": False,
    "discoveryGrantsInvocation": False,
    "gapFallback": "knowledge-gap",
    "supervisorDecisionScope": "declared-resources-only",
    "supervisorMayAddResources": False,
    "supervisorMayGrantAuthority": False,
}

_READ_CAPABILITY_KINDS = frozenset({"observe", "pure", "query", "read", "sensor", "fetch", "view"})
_IDENT_BAD = re.compile(r"[^a-z0-9._-]+")
_LOCATOR_RE = re.compile(r"\A[a-z][a-z0-9+.-]{0,31}:[A-Za-z0-9._~:/@%+-]{1,287}\Z")
_SECRET_SCAN_RE = re.compile(
    r"(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|"
    r"\bgithub_pat_[A-Za-z0-9_]{20,}|\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b|"
    r"(?:password|passwd|token|secret|api[-_]?key)\s*[:=]\s*[^\s,;]{4,})",
    re.I,
)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256(basis: Any) -> str:
    blob = json.dumps(basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _identifier(raw: Any, fallback: str) -> str:
    text = _IDENT_BAD.sub("-", str(raw or "").strip().lower()).strip("-._")[:96]
    if not text or not ("a" <= text[0] <= "z"):
        return fallback
    return text


def _safe_locator(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    addr = raw.strip()
    if not addr or any(c in addr for c in ("?", "#", "{", "}", "\\")) or _SECRET_SCAN_RE.search(addr):
        return None
    if not _LOCATOR_RE.fullmatch(addr):
        return None
    if "://" in addr:
        rest = addr.partition("://")[2].rstrip("/")
        if not rest or rest[0] in {"/", ":"} or rest[-1] in {"/", ":"} or "//" in rest or "::" in rest:
            return None
        candidate = f"{addr.partition('://')[0]}://{rest}"
        authority, slash, path = rest.partition("/")
        if "@" in authority and ":" in authority.rpartition("@")[0]:
            return None
        host, port_sep, port = authority.rpartition("@")[2].partition(":")
        if not host or host in {".", ".."} or host.startswith(".") or host.endswith(".") or ".." in host:
            return None
        if port_sep and (":" in port or not port.isdigit() or not 1 <= int(port) <= 65535):
            return None
        if slash and (not path or any(seg in {"", ".", ".."} for seg in re.split(r"[/:]", path))):
            return None
        return candidate
    if addr[0] == ":" or addr[-1] == ":" or "::" in addr or any(seg in {"", ".", ".."} for seg in addr.split(":")):
        return None
    return addr


def _stable_id(prefix: str, locator: str) -> str:
    return f"{prefix}-{hashlib.sha256(locator.encode('utf-8')).hexdigest()[:16]}"


def _walk_ref_uris(node: Any, refs: list[tuple[str, str]]) -> None:
    if isinstance(node, Mapping):
        for val in node.values():
            _walk_ref_uris(val, refs)
    elif isinstance(node, list):
        for item in node:
            _walk_ref_uris(item, refs)
    elif isinstance(node, str):
        text = node.strip()
        if text.startswith("vault://"):
            if safe := _safe_locator(text):
                refs.append(("credential-ref", safe))
        elif text.startswith("grant://"):
            if safe := _safe_locator(text):
                refs.append(("grant-ref", safe))


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, yaml.YAMLError):
        return {}


def _load_yaml_list_or_mapping(path: Path) -> Any:
    if not path.is_file():
        return []
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []


def _resource_entry(
    *,
    res_id: str,
    kind: str,
    res_class: str,
    address: str,
    owner_ref: str,
    mode: str,
    observed_iso: str,
    effects: list[str],
    invocable: bool,
    basis: Any,
    requires: list[str] | None = None,
    detail_refs: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "id": _identifier(res_id, f"{kind}-item"),
        "kind": kind,
        "class": _identifier(res_class, kind),
        "address": address,
        "ownerRef": owner_ref,
        "provenance": {
            "mode": mode,
            "sourceRef": SOURCE_REF,
            "revision": _sha256(basis),
            "observedAt": observed_iso,
            "expiresAt": None,
        },
        "effects": effects,
        "requires": list(dict.fromkeys(requires or [])),
        "control": {"grantMode": "none", "readbackOperationRefs": []},
        "detailRefs": list(dict.fromkeys(detail_refs or [])),
        "invocable": invocable,
    }


def _collect_config_refs(
    root: Path,
    owner_ref: str,
    observed_iso: str,
    add_resource: Any,
) -> tuple[list[str], dict[str, list[str]]]:
    global_ref_ids: list[str] = []
    deployment_ref_ids: dict[str, list[str]] = {}
    config_dir = root / "config"
    if not config_dir.is_dir():
        return global_ref_ids, deployment_ref_ids

    for cfg in sorted(config_dir.glob("*.uri.yaml")):
        doc = _load_yaml_mapping(cfg)
        spec = doc.get("spec") if isinstance(doc.get("spec"), Mapping) else {}
        if cfg.name == "deployments.uri.yaml":
            defaults = spec.get("defaults")
            default_refs: list[tuple[str, str]] = []
            _walk_ref_uris(defaults, default_refs)
            for kind, locator in default_refs:
                rid = _stable_id("cred" if kind == "credential-ref" else "grant", locator)
                cls = "vault-ref" if kind == "credential-ref" else "grant-ref"
                if add_resource(_resource_entry(
                    res_id=rid, kind=kind, res_class=cls, address=locator, owner_ref=owner_ref,
                    mode="declared", observed_iso=observed_iso, effects=[], invocable=False,
                    basis={"config": cfg.name, "scope": "defaults", "address": locator},
                )):
                    if kind == "credential-ref" and rid not in global_ref_ids:
                        global_ref_ids.append(rid)

            deployments = spec.get("deployments") if isinstance(spec.get("deployments"), Mapping) else {}
            for dep_id, dep_cfg in sorted(deployments.items()):
                dep_refs: list[tuple[str, str]] = []
                _walk_ref_uris(dep_cfg, dep_refs)
                for kind, locator in dep_refs:
                    rid = _stable_id("cred" if kind == "credential-ref" else "grant", locator)
                    cls = "vault-ref" if kind == "credential-ref" else "grant-ref"
                    add_resource(_resource_entry(
                        res_id=rid, kind=kind, res_class=cls, address=locator, owner_ref=owner_ref,
                        mode="declared", observed_iso=observed_iso, effects=[], invocable=False,
                        basis={"config": cfg.name, "deployment": str(dep_id), "address": locator},
                    ))
                    if kind == "credential-ref":
                        deployment_ref_ids.setdefault(str(dep_id), [])
                        if rid not in deployment_ref_ids[str(dep_id)]:
                            deployment_ref_ids[str(dep_id)].append(rid)
        else:
            other_refs: list[tuple[str, str]] = []
            _walk_ref_uris(spec or doc, other_refs)
            for kind, locator in other_refs:
                rid = _stable_id("cred" if kind == "credential-ref" else "grant", locator)
                cls = "vault-ref" if kind == "credential-ref" else "grant-ref"
                add_resource(_resource_entry(
                    res_id=rid, kind=kind, res_class=cls, address=locator, owner_ref=owner_ref,
                    mode="declared", observed_iso=observed_iso, effects=[], invocable=False,
                    basis={"config": cfg.name, "address": locator},
                ))
    return global_ref_ids, deployment_ref_ids


def _collect_deployments(
    root: Path,
    owner_ref: str,
    observed_iso: str,
    global_ref_ids: list[str],
    deployment_ref_ids: dict[str, list[str]],
    add_resource: Any,
) -> None:
    raw = _load_yaml_list_or_mapping(root / "deployments" / "agent_deployments.yaml")
    entries = raw.get("deployments") if isinstance(raw, Mapping) else raw
    if not isinstance(entries, list):
        return
    for item in entries:
        if not isinstance(item, Mapping):
            continue
        dep_id = str(item.get("id") or item.get("agent_ref") or "").strip()
        declared = item.get("declared") if isinstance(item.get("declared"), Mapping) else {}
        candidate_uri = item.get("health_uri") or declared.get("health_uri") or item.get("card_uri") or declared.get("card_uri")
        locator = _safe_locator(candidate_uri)
        if not locator:
            continue
        requires = list(dict.fromkeys([*global_ref_ids, *deployment_ref_ids.get(dep_id, [])]))
        detail_refs = [SERVICE_ACCESS_DETAIL_REF] if requires else []
        add_resource(_resource_entry(
            res_id=_stable_id("svc", dep_id or locator),
            kind="service",
            res_class="agent-endpoint",
            address=locator,
            owner_ref=owner_ref,
            mode="generated",
            observed_iso=observed_iso,
            effects=["observe", "read"],
            invocable=True,
            requires=requires,
            detail_refs=detail_refs,
            basis={"id": dep_id, "address": locator, "requires": requires},
        ))


def _collect_contract_resources(root: Path, owner_ref: str, observed_iso: str, add_resource: Any) -> None:
    doc = _load_yaml_mapping(root / "contracts" / "resources.yaml")
    items = doc.get("resources")
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, Mapping):
            continue
        proj = str(item.get("projection") or item.get("schema") or item.get("uri") or "").strip()
        if not proj:
            continue
        ident = _identifier(proj.replace("_", "-"), "resource")
        locator = _safe_locator(f"urn:tellmesh:resource:{ident}")
        if not locator:
            continue
        add_resource(_resource_entry(
            res_id=_stable_id("data", locator),
            kind="data-source",
            res_class="tellmesh-resource",
            address=locator,
            owner_ref=owner_ref,
            mode="declared",
            observed_iso=observed_iso,
            effects=["read"],
            invocable=True,
            detail_refs=[TELLMESH_RESOURCE_DETAIL_REF],
            basis={"projection": proj, "schema": item.get("schema"), "owner": item.get("owner_agent")},
        ))


def _load_yaml_capabilities(registry_path: Path) -> list[tuple[str, str, str, str]]:
    """Parse ``*.uri.capability.yaml`` directly when ``touri.loader`` or its runtime deps are unavailable."""
    entries: list[tuple[str, str, str, str]] = []
    for path in sorted(registry_path.glob("*.uri.capability.yaml")):
        doc = _load_yaml_mapping(path)
        cap = doc.get("capability")
        if not isinstance(cap, Mapping):
            continue
        cap_id = str(cap.get("id") or "").strip()
        if not cap_id:
            continue
        entries.append((
            cap_id,
            str(cap.get("kind") or "").strip().lower(),
            str(cap.get("scheme") or "").strip(),
            str(cap.get("operation") or "").strip(),
        ))
    return entries


def _collect_touri_capabilities(
    registry_path: Path | None,
    owner_ref: str,
    observed_iso: str,
    add_resource: Any,
    gaps: list[dict[str, Any]],
) -> None:
    if registry_path is None or not registry_path.is_dir():
        return
    entries: list[tuple[str, str, str, str]]
    try:
        from touri.loader import load_registry

        manifests = load_registry(registry_path)
        entries = [
            (
                str(getattr(m.capability, "id", "") or "").strip(),
                str(getattr(m.capability, "kind", "") or "").strip().lower(),
                str(getattr(m.capability, "scheme", "") or "").strip(),
                str(getattr(m.capability, "operation", "") or "").strip(),
            )
            for m in manifests
            if str(getattr(m.capability, "id", "") or "").strip()
        ]
    except Exception:
        entries = _load_yaml_capabilities(registry_path)

    seen_gap_keys: set[tuple[str, str, str]] = set()
    for cap_id, cap_kind, cap_scheme, cap_operation in entries:
        cap_ident = _identifier(cap_id, "capability")
        if cap_kind in _READ_CAPABILITY_KINDS:
            locator = _safe_locator(f"proc://tellmesh/capability/{cap_ident}")
            if locator:
                add_resource(_resource_entry(
                    res_id=_stable_id("op", locator),
                    kind="operation",
                    res_class="touri-capability",
                    address=locator,
                    owner_ref=owner_ref,
                    mode="declared",
                    observed_iso=observed_iso,
                    effects=["read"],
                    invocable=True,
                    detail_refs=[TELLMESH_CAPABILITY_DETAIL_REF],
                    basis={"id": cap_id, "kind": cap_kind, "scheme": cap_scheme, "operation": cap_operation},
                ))
        else:
            gap_class = _identifier(f"mutating-{cap_ident}", "mutating-cap")
            key = ("operation", gap_class, "actuate")
            if key not in seen_gap_keys:
                seen_gap_keys.add(key)
                gaps.append({
                    "kind": "operation",
                    "class": gap_class,
                    "effect": "actuate",
                    "reasonCode": "grant-or-readback-missing",
                    "requiredOwnerRef": owner_ref,
                    "requiredCapability": cap_ident,
                })


def export_tellmesh_resource_access_catalog(
    root: Path,
    *,
    registry_path: Path | None = None,
    owner_ref: str = DEFAULT_OWNER_REF,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Export TellMesh credentials, agent services, resources, and touri capabilities as `resource-access-catalog/v1`."""
    observed = now or datetime.now(UTC)
    observed_iso = _iso(observed)
    resources: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    gaps: list[dict[str, Any]] = []

    def add_resource(item: dict[str, Any]) -> bool:
        key = (item["kind"], item["address"])
        if item["id"] in seen_ids or key in seen_keys or len(resources) >= 1024:
            return False
        seen_ids.add(item["id"])
        seen_keys.add(key)
        resources.append(item)
        return True

    add_resource(_resource_entry(
        res_id="tellmesh-resource-access-registry",
        kind="data-source",
        res_class="tellmesh-registry",
        address="urn:tellmesh:registry:resource-access",
        owner_ref=owner_ref,
        mode="generated",
        observed_iso=observed_iso,
        effects=["read"],
        invocable=True,
        detail_refs=[],
        basis={"catalogId": CATALOG_ID, "root": root.name},
    ))

    global_refs, deployment_refs = _collect_config_refs(root, owner_ref, observed_iso, add_resource)
    _collect_deployments(root, owner_ref, observed_iso, global_refs, deployment_refs, add_resource)
    _collect_contract_resources(root, owner_ref, observed_iso, add_resource)
    _collect_touri_capabilities(registry_path, owner_ref, observed_iso, add_resource, gaps)

    offered = {
        (item["kind"], item["class"], eff)
        for item in resources
        if item["invocable"]
        for eff in item["effects"]
    }
    filtered_gaps = [g for g in gaps if (g["kind"], g["class"], g["effect"]) not in offered][:256]

    return {
        "$schema": SCHEMA_URI,
        "schema": SCHEMA_ID,
        "catalogId": CATALOG_ID,
        "sourceRevision": _sha256({"resources": resources, "gaps": filtered_gaps}),
        "observedAt": observed_iso,
        "resources": resources,
        "gaps": filtered_gaps,
        "boundary": dict(BOUNDARY),
    }


def _urtlog_entry_kwargs(item: Mapping[str, Any], repository: str) -> dict[str, Any] | None:
    kind = str(item.get("kind") or "")
    address = str(item.get("address") or "")
    if not address:
        return None
    effects = tuple(str(e) for e in (item.get("effects") or ()))
    if kind == "credential-ref":
        urn_addr = address
        if address.startswith("vault://"):
            parsed = urllib.parse.urlsplit(address)
            inner = parsed.path.lstrip("/")
            if inner.startswith("urn:"):
                urn_addr = inner
        return {
            "entry_id": f"tellmesh:{item['id']}",
            "kind": "urn",
            "address": urn_addr,
            "owner": repository,
            "system": "tellmesh",
            "description": f"TellMesh credential reference ({item.get('class')})",
            "sensitivity": "secret",
            "effects": (),
            "available": False,
            "canonical": True,
            "revision": str((item.get("provenance") or {}).get("revision") or "generated"),
            "metadata": {"resource_kind": kind, "vault_locator": address},
        }
    reg_kind = "url" if kind == "service" else ("uri" if kind == "operation" else "urn")
    return {
        "entry_id": f"tellmesh:{item['id']}",
        "kind": reg_kind,
        "address": address,
        "owner": repository,
        "system": "tellmesh",
        "description": f"TellMesh {kind} ({item.get('class')})",
        "sensitivity": "internal",
        "effects": effects or ("read",),
        "available": bool(item.get("invocable")),
        "canonical": True,
        "revision": str((item.get("provenance") or {}).get("revision") or "generated"),
        "metadata": {"resource_kind": kind, "class": item.get("class")},
    }


def sync_tellmesh_catalog_to_urtlog(
    catalog: Mapping[str, Any],
    *,
    state_dir: Path | str | None = None,
    repository: str = "tellmesh/tellmesh",
) -> dict[str, Any]:
    """Fail-open sync of an exported TellMesh `resource-access-catalog/v1` into URTLog `UnifiedRegistry`."""
    raw_dir = str(state_dir).strip() if state_dir is not None else os.environ.get("URTLOG_STATE_DIR", "").strip()
    if not raw_dir:
        return {"synced": False, "count": 0, "reason": "disabled"}
    try:
        urtlog_mod = importlib.import_module("urtlog")
    except (ImportError, OSError, AttributeError, RuntimeError):
        return {"synced": False, "count": 0, "reason": "urtlog_not_installed"}

    target_dir = Path(raw_dir).expanduser().resolve()
    synced = 0
    try:
        with urtlog_mod.UrtClient(target_dir, source="tellmesh-uri3", repository=repository) as client:
            for item in catalog.get("resources") or ():
                if not isinstance(item, Mapping):
                    continue
                kwargs = _urtlog_entry_kwargs(item, repository)
                if kwargs is None:
                    continue
                client.registry.upsert(urtlog_mod.RegistryEntry(**kwargs))
                synced += 1
        return {"synced": True, "count": synced}
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError) as exc:
        return {"synced": False, "count": synced, "reason": str(exc)}
