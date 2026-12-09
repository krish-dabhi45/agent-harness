# Implementation progress and verification ledger — template

Copy into repository `PROGRESS.md` and maintain a structured equivalent at `docs/requirement-ledger.json` or CSV. This template is not evidence of implemented features.

## Run / phase metadata

- Phase and work item IDs:
- Repository commit or content digest (before/after):
- Working tree / existing user changes:
- OS, architecture, CPU/RAM, Python, Node, SDK and lockfile versions:
- Execution backend, sandbox/image digest, permission profile:
- Provider/model ID (fixture or live), usage/budget if applicable:
- Approved decision IDs / pending decisions:
- Scope and exclusions:

## Requirement ledger

| Requirement ID | Expected measurable behavior | Status | Implementation ref | Test ID | Evidence ref | Observed result / blocker |
|---|---|---|---|---|---|---|
| REQ-KERNEL | Example: do not execute incomplete tool JSON | NOT_STARTED | — | K02 | — | — |

Allowed statuses: NOT_STARTED, IN_PROGRESS, PASSED, FAILED, BLOCKED, NOT_APPLICABLE (reason required). Never equate mocked test PASS with live feature validation. For each evidence record add timestamp, source type, environment, path/hash and scope.

## Test execution log

| Check/test ID | Exact command / fixture | Exit code | Passed / failed / skipped | Evidence artifact | Notes |
|---|---|---:|---|---|---|
| BASELINE | `PYTHONPATH=src python -m pytest -q` | pending | pending | — | Run on current source |

## Decision log

| ADR / D ID | Question | Decision or pending | Reason / alternatives | Impact | Approval |
|---|---|---|---|---|---|
| D02 | Actual execution backend | pending | Keep disabled until verified | Blocks live isolated execution only | — |

## Blocker record

- Requirement / test ID:
- Exact failing command or action:
- Sanitized output/error and exit code:
- Alternatives attempted and results:
- Missing capability, permission or external dependency:
- Exact operator input needed (never secret value):
- Safe work that can continue independently:

## Phase summary

- Actual files and commits changed:
- Verified behavior and evidence:
- Security review and remaining risk:
- Latency measurement (method, fixture, sample count, environment, p50/p95; distinguish estimate from measurement):
- Failed/skipped/unverified requirements:
- Next work item and required decisions:

## Machine-readable record example (illustrative, not actual result)

```json
{
  "requirement_id": "REQ-KERNEL",
  "test_id": "K02",
  "expected": "Incomplete tool arguments do not execute",
  "status": "NOT_STARTED",
  "implementation_refs": [],
  "evidence_ids": [],
  "observed": null,
  "environment": null,
  "timestamp": null,
  "blocker": null,
  "next_action": "Add a failing provider stream fixture and implement the validation gate"
}
```
