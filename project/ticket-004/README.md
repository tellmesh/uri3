# Ticket 004: Export TellMesh resource-access catalog v1 and sync to URTLog UnifiedRegistry

- **ID**: ticket-004
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-01

## Goal and scope

Export TellMesh configurations (`config/*.uri.yaml` `vault://` / `grant://` refs), agent service endpoints (`deployments/agent_deployments.yaml`), declared data-source resources (`contracts/resources.yaml`), and `touri` capabilities as a conformant `wellmanifest.resource-access-catalog/v1` document (`uri3/doctor/resource_access.py`), wire it into `uri3 doctor` (`--build-registry` / `--export-resource-access`), and add `sync_tellmesh_catalog_to_urtlog()` to sync entries into URTLog `UnifiedRegistry`.

## Acceptance criteria

- [x] AC-01: `export_tellmesh_resource_access_catalog()` produces a `wellmanifest.resource-access-catalog/v1` document conforming to `wellmanifest/account-runtime` (`resource_access_conformance.py`) without exposing plaintext secrets.
- [x] AC-02: `uri3 doctor --build-registry` writes `.registry/resource_access_catalog.json` alongside existing index files and `--export-resource-access` exposes the catalog cleanly.
- [x] AC-03: Targeted pytest suite (`33 passed`) and `./project/governance-check.sh --base origin/main` pass cleanly.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 64/100 |
| Complexity | M |
| Estimated effort | 60 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
