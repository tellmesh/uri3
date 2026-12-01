# Ticket 002: Resolve vault and uribus addresses via urtlog and redact env URI values

- **ID**: ticket-002
- **Owner**: tom
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-01

## Goal and scope

Align TellMesh `uri3` address and credential resolution with `uritime/urtlog`
(`UrnVault` + `UnifiedRegistry` + `UriBus`) and `wellmanifest.resource-access-catalog/v1`:

- Add `uri3/resolvers/vault_resolver.py` for `vault://`, `secret://`, and `proc://`
  (`resolve_vault` returns redacted metadata only; `read_vault_secret` serves explicit
  internal `resolve_secrets=True` boundaries; `resolve_proc` queries `UnifiedRegistry`;
  `call_proc` dispatches over literal-loopback `URTLOG_API_URL` or local `UriBus`).
- Harden `uri3/resolvers/env_resolver.py` fail-closed: redact `value` by default
  unless `URI3_ENV_ALLOW_PLAINTEXT=1`, disable `persist=` unless
  `URI3_ENV_ALLOW_PERSIST=1`, and restrict `.env` writes to repository `.env` (`0o600`).
- Wire into `dispatch.py`, `registry.py`, `resolve_core.py`, `uri_yaml.py`, `ssh_auth.py`,
  `llm_profile_builder.py`, protocol scheme specs, and `config/uri3.uri.yaml`.

## Acceptance criteria

- [x] AC-01: Full `uri3` pytest suite passes (including redacted `env://`, `vault://`,
      fallback without `urtlog`, and `proc://` `UnifiedRegistry`/`UriBus` tests).
- [x] AC-02: `./project/governance-check.sh --base 49692cb33c973981106ad406cd84d0d482483a3d` passes (`GOV-PASS`).

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
