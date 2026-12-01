# Ticket 003: Dispatch proc URIs via full UrtServiceFacade UriBus route families

- **ID**: ticket-003
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-01

## Goal and scope

Upgrade `call_proc()` in `uri3/resolvers/vault_resolver.py` to initialize `UrtServiceFacade` when dispatching locally via `URTLOG_STATE_DIR` so all 12 UriBus route families (`system`, `device`, `app`, `code`, `profile`, `permissions`, `task`, `decision`, etc.) are available, and mark built-in `proc://uribus/...` routes on `resolve_proc()` while keeping fail-closed `available: False`.

## Acceptance criteria

- [x] AC-01: `pytest -q tests/test_urtlog_vault_uribus.py tests/test_resolvers.py tests/test_ssh_auth.py tests/test_uri_yaml.py tests/test_dispatch.py` passes (`compliant` across all 12 UriBus families).
- [x] AC-02: `./project/governance-check.sh --base origin/main` passes with `GOV-PASS`.
