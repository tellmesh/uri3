# Ticket 001: Adopt wellmanifest new-project 0.20.168 governance standard

- **ID**: ticket-001
- **Owner**: tom
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-01

## Goal and scope

Adopt `wellmanifest/new-project` `0.20.168` (`b7d2de9ad8d1e993262d99cd92d89dfede23a116`)
governance tooling in `tellmesh/uri3`, set `docker.required=false`, configure
`application` workstream ownership for `uri3/**` and `config/**`, and wire
`[tool.wellmanifest]` + `wellmanifest_governance` pytest plugin in `pyproject.toml`.
No product runtime logic modifications.

## Acceptance criteria

- [x] AC-01: `./project/governance-check.sh --base origin/main` passes (`GOV-PASS`).
- [x] AC-02: `python3 -m pytest -q tests/test_resolvers.py` passes with governance gate active.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
