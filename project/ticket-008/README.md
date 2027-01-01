# Ticket 008: Validate workflow graphs in standalone wheels (PLF-44621)

- **ID**: ticket-008
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

The graph validator needs the workflow schema outside a source checkout. Include a deterministic projection of the existing schema in the Python package. Preserve the explicit operator selection and normal graph checks.

SESSION_EXECUTION_AUTHORIZATION under the owner request for URI dependency defect repair. PLF-44621 and tellmesh/uri3#10 cover standalone validation, package tests and independent review for publication to main. No live dispatch or upload to the package index.

## Acceptance criteria

- [x] AC-01: Include a portable schema view in the wheel and verify it against the exact canonical schemas/workflow_graph.schema.json bytes. Retain the single authored schema and Draft 2020-12 validation. Do not mask malformed or missing explicitly selected schemas.
- [x] AC-02: Prove valid and invalid workflow graphs and cycle checks without a repository. Cover explicit override, projection drift and a standalone wheel import. Do not execute a graph.
- [x] AC-03: Recheck the installed artifact on the five ServiceRadar offers and reject mismatched evidence. No global installation, registry deployment or package index upload.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.

<!-- ticket-radar:start -->
## Ticket Radar

Initial planned-scope estimate; advisory only, not execution or merge approval.

| Measure | Initial assessment |
| --- | --- |
| Impact score | 60/100 |
| Complexity | L |
| Estimated effort | 68 min |
| Planning budget | 30 min |
| Split recommended | yes |

Diagnostics: RADAR-ACCEPTANCE-MISSING, RADAR-BUDGET-EXCEEDED.
<!-- ticket-radar:end -->
