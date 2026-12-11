# Cumulative gap ledger (after ADR-0015, 2026-12-11)

Every requirement not yet PASSED, from ADR-0001 to ADR-0014, plan sections 3, 13, 15, 16 and 18, and `docs/requirement-ledger.json`. The ledger index (#n) refers to that JSON file.

Column "Next milestone" marks prerequisites for the next application-development increment: generate an original app from requirements, evaluate it on a real device, and measure a design skill against a matched baseline.

**Status counts** (`python -m agent_harness.ledger .`, computed from evidence). Before ADR-0012: 75 PASSED, 12 IN_PROGRESS, 8 BLOCKED, 8 NOT_STARTED. After ADR-0012: 79 PASSED, 12 IN_PROGRESS, 9 BLOCKED, 8 NOT_STARTED (108 entries). After ADR-0013: 84 PASSED, 15 IN_PROGRESS, 12 BLOCKED, 8 NOT_STARTED (119 entries). After ADR-0014 (including the live run): 95 PASSED, 14 IN_PROGRESS, 10 BLOCKED, 8 NOT_STARTED (127 entries; 0 demoted, 0 altered; 6 evidence manifests not committed). Release verdict: engineering preview (not production-ready). ADR-0013 PASSED items are offline (mock contract) evidence, not live endpoint evidence.

## ADR-0015: interactive CLI, physical-device audit, browser worker, app-delivery run

Evidence: `docs/evidence/adr0015/`. Kinds: LIVE_API, LIVE_WEB, MOCK_PROVIDER, DETERMINISTIC, BLOCKED.

| ID | Origin | Implementation | Reproduce | Root cause / correction | Evidence (kind) | Status | Remaining |
|---|---|---|---|---|---|---|---|
| CLI-INTERACTIVE | directive §5, plan P5 | chat.py; Service continue/steer/runs/diff; Kernel.follow_up | `pytest tests/test_interactive_cli.py` | CLI was one task per process with no conversation; added the follow-up continuation of the same run | cli/pty-session-mock.txt, pytest-final.txt (MOCK_PROVIDER, real pty) | VERIFIED (mock) | live scenarios (CLI-LIVE) |
| CLI-LIVE | directive §5 scenarios 1-10 | benchmarks/cli_live_session.py | `PYTHONPATH=src .venv/bin/python benchmarks/cli_live_session.py docs/evidence/adr0015/live-cli @$HOME/.config/agent-harness/nvidia.args` with OPENAI_BASE_URL/OPENAI_API_KEY exported | — | — | BLOCKED | operator key file absent |
| CLI-INSTALL | directive §12 | pyproject, uv.lock, docs/cli.md | see install/clean-install.txt | — | install/clean-install.txt (DETERMINISTIC) | VERIFIED | — |
| CANCEL-STATUS | found in ADR-0015 | ide.py `_run` | pty test (Ctrl-C) | the Service reported "cancelled" even when the kernel recorded recovery_required | pytest-final.txt | FIXED+VERIFIED | — |
| CANCEL-CONTINUE | found in ADR-0015 | kernel.py settle/recover/skip | pty test | a cancelled or incomplete batch left tool calls without results, so the history was not continuable | pytest-final.txt | FIXED+VERIFIED | — |
| RESUME-SKILLS | found in ADR-0015 | cli.py session() | — | `--resume` dropped `--skill`/`--no-skills`, so policy-checked resumes failed | pytest-final.txt | FIXED | — |
| Q07-BINDING | directive §2 | kernel.py, ide.py | test_follow_up_refuses… | decisions were batch-wide with no batch identity | pytest-final.txt (DETERMINISTIC) | VERIFIED | — |
| Q03-TESTS-REQUIRED | directive §2 | kernel.py, `--verify-tests` | test_q03_test_verifier_needs… | exit 0 with unrecognized output passed | pytest-final.txt | VERIFIED | plain `--verify` stays exit-status (labelled) |
| K07-ESTIMATE-ERROR | ADR-0014 §1a | kernel.py FIRST_CHARS_PER_TOKEN | test_k07_first_request_estimate… | chars/3 undercounted first requests by up to 1.43x; now chars/2 | replay of LIVE_API data | FIXED (measured margin) | not a guaranteed bound; guaranteed mode still refuses this endpoint |
| DEV-PHYSICAL / APP-AUDIT-PHYSICAL | ADR-0011/0013 | audit.py, audit_eval.py | `PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py NFJVSOAQ7SOFAAU4 notes.apk` | all-caps OEM buttons broke value tracing; a foreign app in front was recorded, screenshotted and sent Back; evaluator lost events to a 256 KiB logcat buffer and matched case-sensitively | phone-audit/ before 32/39-equivalent, after **39/39** (DETERMINISTIC, physical) | VERIFIED | third-party reference app not authorized (APP-REFAPP) |
| P4.3-BROWSER | plan P4.3 | browser.py, tools.py | `pytest tests/test_browser.py` | missing real browser | pytest-final.txt, browser/example-com.json (DETERMINISTIC + LIVE_WEB) | VERIFIED | PDF rendering; DNS TOCTOU between egress check and Chrome |
| SKILL-APPROVAL | ADR-0012/0013 | skills.py catalog | `python -m agent_harness.skills list` | the UI/UX Pro Max package lacked its MIT notice; added and re-approved | skills/catalog.json | VERIFIED | — |
| APP-GEN-LIVE | directive §8-9 | benchmarks/app_dev_live.py; docs/evaluation/adr0015 | `PYTHONPATH=src .venv/bin/python benchmarks/app_dev_live.py docs/evidence/adr0015/app-run @$HOME/.config/agent-harness/nvidia.args NFJVSOAQ7SOFAAU4 1500000` | — | FREEZE.md (frozen) | BLOCKED | operator key file absent |
| DESIGN-REVIEW | plan 16.1 | — | — | — | — | BLOCKED | independent reviewers |
| BENCH-PREREG-001 | ADR-0013/0014 | docs/evaluation | — | — | — | BLOCKED (deferred by operator) | reviewers; feasibility run is not a trial |
| P0.2-LINT | Phase 0 | — | — | ruff run denied again by the session permission policy | — | BLOCKED | operator permission for ruff/mypy |
| Rehearsal server | ADR-0014 | — | `ps` | not running at sprint start | process table | CLOSED | — |
| Native OpenAI/Anthropic live | M01-M09, P2.3 | providers.py | `AGENT_HARNESS_LIVE=1 pytest -m live` | — | — | BLOCKED | keys; NVIDIA compatibility is not evidence for them |
| General-purpose live tasks | directive §11 | — | — | — | — | BLOCKED | key (backend repair, refactor, dependency recovery, web research, RAG sync not run live) |
| DEPS-PROJECT | Phase 3 | — | — | target-project package installation still absent; the app run is SDK-only by choice | — | NOT_STARTED | egress policy for package registries |

## ADR-0014: live qualification attempt and execution-prerequisite slices

Evidence kinds: LIVE_API, MOCK_PROVIDER, DETERMINISTIC, BLOCKED. Evidence: `docs/evidence/adr0014/`.

| ID | Origin | Source | Reproduce | Evidence (kind) | Severity | Status | Depends on | Next action |
|---|---|---|---|---|---|---|---|---|
| NV-LIVE-QUALIFICATION | ADR-0013/0014 | tests/test_live_nvidia.py | `AGENT_HARNESS_LIVE=1 … pytest -m live tests/test_live_nvidia.py` | live/live-results.jsonl (LIVE_API): 8/8 passed after fixes; first-run failure and block kept | — | PASSED | — | rotate the key that was pasted in chat |
| NV-MODEL-DISCOVERY | ADR-0013 | models.py, ide.py | `agent-harness --list-models --provider openai` | live test 1 (LIVE_API) | — | PASSED | — | — |
| K07-ESTIMATE-ERROR | ADR-0014 §1a | kernel.py `_estimate`, CHARS_PER_TOKEN | live suite; live-summary.txt | LIVE_API: first requests actual/estimate median 1.40 (under-count ~40 %); anchored 1.00; images over-estimated for small PNGs | medium: a first-request reservation can overshoot | measured, open | operator budget decision | accept estimate-only budgets with this error, or require a count API |
| NV-MULTILINE-ARGS | ADR-0014 §1a (live) | tools.py `_joined`, `--line-arguments` | live-multiline-argument-diagnosis.txt | LIVE_API + DETERMINISTIC | high for code generation without the fix | PASSED (mitigated) | — | use `--line-arguments` on this endpoint; cause (model vs server parser) unknown |
| K07 guarantee on this endpoint | ADR-0014 | kernel.py strict block | test_k07_guaranteed_mode… | DETERMINISTIC | medium | limitation (by design) | a count API or published tokenizer | operator accepts estimate-only budgets for this endpoint, or not |
| K07 cost | ADR-0006 | — | — | — | medium | IN_PROGRESS | enforceable pricing + authorization | — |
| Q08-OWNERSHIP | plan Q08 | ledger.py | `python -m agent_harness.ledger .` | ledger-check.json (DETERMINISTIC) | medium: evidence trust | IN_PROGRESS | operator authorization to commit | commit evidence and manifests |
| Q03 non-sandbox backends | ADR-0014 | execution.py | — | — | low (detection still blocks) | limitation | — | — |
| P5.3 approval UI | plan §14 | ide/vscode | — | — | medium (CLI path works) | NOT_STARTED | P5.1/P5.2 | webview approval controls over the existing protocol |
| T01 remainder | plan §8 | tools.py | — | — | low | IN_PROGRESS | — | regex mode, process tools, WorkspaceEdit |
| BENCH-PREREG-001 | ADR-0013/0014 | docs/evaluation | — | — | high: gates A/B | IN_PROGRESS | operator values | accept PROPOSED rows, fill OPEN rows, record digest |
| Rehearsal server left running | ADR-0014 | scratchpad | — | — | low | open | operator | `pkill -f rehearsal_server.py` |

Closed by ADR-0014 slices (DETERMINISTIC): T01-PATCH, Q03-TEMPORARY, Q07 (Service/CLI), APPROVAL-SERVICE, K07-GUARANTEED; SKILL-PACKAGES MIT obligation resolved (package digest `tree:6896c549…42e0`).

## ADR-0013: selected compatible endpoint (thinkingmachines/inkling-2-small at integrate.api.nvidia.com), skills, device

Compatibility requirements within the existing architecture (ledger test ids in brackets). Contract: `docs/evidence/adr0013/endpoint-contract.md`.

| Requirement | Implementation | Evidence | Status | Remaining |
|---|---|---|---|---|
| Max four image parts per request, history included [NV-IMAGE-LIMIT] | `--max-images`; kernel replaces the oldest tool images through the ADR-0007 publish path; user images never dropped | mock server enforcing the documented 422; mutation (no limit) fails with 422 | PASSED (mock) | live check |
| Streaming and tool calls [NV-STREAM-TOOLS] | existing Chat adapter; reasoning deltas excluded | mock SSE per documented schema | PASSED (mock) | live check |
| Reasoning effort and accounting [NV-REASONING] | `--reasoning-effort` (saved, sent only when set); `token_breakdown` | mock | PASSED (mock) | whether completion_tokens includes reasoning on this endpoint: first live response |
| Exact model discovery [NV-MODEL-DISCOVERY] | unchanged: exact id from `/models` | offline tests | BLOCKED | `/v1/models` not documented; operator `--list-models` |
| Input-token reservation [K07-STRICT] | `--strict-tokens`: input + output reserved before sending; count API when available | tests | PASSED (offline) | Chat endpoints: estimate basis, no strict guarantee; K07 cost (price table) still open |
| Long-session local context [NV-LONG-SESSION] | native compaction not assumed (`native: false`); ADR-0007 pruning + image cap | tests | IN_PROGRESS | never run live; estimates only |
| Quota and rate limits [NV-RATE-LIMIT] | unchanged: SDK retries 2, categorized failure | existing test | IN_PROGRESS | no pacing; a 429 after retries ends the run (not resumable); limits undocumented |
| Live qualification [NV-LIVE-QUALIFICATION] | — | — | BLOCKED | operator credentials, endpoint and budget authorization |
| Skill packages [SKILL-PACKAGES] | three candidates prepared; Impeccable text-only package (`benchmarks/impeccable_native_package.py`) | `skills-check.json` | PASSED | ehmo MIT text not in upstream repo |
| Skill approval [SKILL-APPROVAL] | — | — | BLOCKED | operator runs `skills approve` after review |
| A/B 001 pre-registration [BENCH-PREREG-001] | `docs/evaluation/skill-ab-001-preregistration.md` (draft) | — | IN_PROGRESS | requirement set, runs, rubric, decision rule, device, spend |
| Physical device [DEV-PHYSICAL] | existing adb/Maestro/grant | `device-attached.txt` (listing only) | BLOCKED | target package and permitted operations |

Budget terms kept apart: provider context capacity (1,048,576 documented; `--context-window`), per-request completion limit (131,072 including reasoning; the harness sends its own cap, default 8,192), cumulative harness usage (`--max-tokens`; 131,072 proposed for a pilot run, pending confirmation of the total-run budget), financial limit (none implemented: no price table, K07).

## Closed or narrowed by ADR-0012

| ID | Origin | What changed | Evidence |
|---|---|---|---|
| Q03 zero tests / skips / tampering | plan §15:398; ADR-0003 | Counts are parsed from runner output, and a run that exits 0 with zero tests, or with skips the operator did not allow, fails. Verifier argv directories are pinned. Operator `--protect` paths cannot be written by file tools, and any change blocks the run, with or without a verifier. | tests/test_verification.py (real pytest) |
| Q04 pre-existing failure classification | §15:398 | A baseline verifier run happens before the first turn; remaining failures are classified as `pre_existing` or `introduced`. | test_q04 |
| Q05 screenshot provenance | §15:398 | `device_screen` journals the serial, device build, observation id, foreground app, screenshot digest and timestamp. | build-readiness.json actions |
| Q06 truthful outcome | §15:398 | The pass reason carries the parsed counts, or states "exit status only". | test_q01_q06 |
| Q08 release status from evidence | §15:396-398 | `python -m agent_harness.ledger` recomputes status from evidence digests. | test_q08; run on the real ledger: 0 demoted, 0 altered |
| P6.1 X01 lazy skill loading, X02 no escalation | §5:126, §13:362-364 | Agent Skills format; operator approval by digest; metadata, then instructions, then resources; a fixed context budget; the run policy is unchanged by loading. | tests/test_skills.py; skills-eval.json |
| S07 untrusted instructions (skills part) | §9:258 | Skill text never grants tools; scope is enforced. | tests/test_skills.py |
| V05 approval-gated install (#22 part) | §12.4 | `device_install` behind the grant's install flag; package checked. | build-readiness.json; test_install_refuses… |
| APP-PRD L4 / APP-FAULTS (#98, #99) | ADR-0011 | Settings persistence/reset, validation rules, occlusion, scrolling, input inference, cumulative budgets, resume identity. | after-audit-eval.json; tests/test_device_audit.py |

## Open

| ID | Origin | Implementation | Deficiency | Next milestone | Status | Next action |
|---|---|---|---|---|---|---|
| M07 live providers (#19, #31, #33) | §7; ADR-0006 | providers.py | No live multi-turn run on either provider. Model selected by the operator (ADR-0013: inkling-2-small on a Chat Completions endpoint). | **yes**: generation needs a model | BLOCKED (local credentials; endpoint and budget authorization) | Operator: `AGENT_HARNESS_LIVE=1 … tests/test_live_providers.py` |
| C01–C04 live compaction / cache (#30, #36, #70) | §7; ADR-0007 | kernel.py, providers.py | Never run live; cache hit rate unmeasured. | yes: long sessions | BLOCKED (M07) | Live long-session test after M07 |
| V01 live native vision; V02/V03/V06/V07 (#21, #54) | §12.3 | providers.py, tools.read_image | No live image input; no decompression-bomb or visual-regression tests. | **yes**: design review from screenshots | BLOCKED (M07) for live; NOT_STARTED offline | Bomb test; live V01 after M07 |
| APP-REASON (#100) | ADR-0011 | audit.py reasoner | Reasoner exercised with a simulated model only (now called only when the error text states no format). | partly | BLOCKED (M07) | `--audit --provider --model` |
| APP-BASELINE (#101) | ADR-0011 | benchmarks/audit_eval.py | Model-driven baseline arm never run. | indirect | BLOCKED (M07) | ADR-0011 command |
| APP-REFAPP (#102) | ADR-0011 | none | A physical device is attached (ADR-0013, listing only); no target package or operations authorized; no authorized third-party reference app. | **yes**: real device evaluation | BLOCKED (operator) | Operator names the device and the app |
| APP02–APP06 (#26) | §16.1 | none | No original design workflow, parity tests, generated build or rubric review. | **yes**: this is the milestone | NOT_STARTED | Next increment, after the blockers above |
| BENCH01/03/04 (P7.3) | §17.1; §16.1:422 | none | No pre-registered design-skill A/B protocol: requirement sets, matched model, budget, device, blind rubric. | **yes**: the skill-effect measurement | NOT_STARTED | Pre-register before any generation run |
| DEPS-PROJECT (#57) | §11 P3.4; ADR-0008 | none | No installation of target-project dependencies (pub, Maven, Gradle, npm) under an approved origin and digest policy. The ADR-0012 build used a project with zero third-party dependencies. | **yes** for stacks with package dependencies | BLOCKED (operator origins; P4.2 command egress) | Operator approves origins (pub.dev, Maven Central, Google Maven); implement project installs through the ADR-0008 provisioning path |
| P1.6 egress / D02 (#16) | ADR-0005 | sandbox.py | No network egress allowlist proxy for commands (needed by Gradle and Flutter builds that fetch). | yes, unless dependencies are pre-provisioned | PARTIAL | Phase 4 egress proxy |
| DEPS-SYSTEM (#58) | §11 | detection only | The SDK and JDK are used through `--sandbox-read` operator grants, not catalogued and digest-pinned as tools (digests are recorded in evidence only). | low | NOT_STARTED | Catalog them under ADR-0008 |
| CAP01–CAP05 / P6.3 (#25) | §16 | none | No live general-purpose task evaluations. | no | BLOCKED (M07) | After M07 |
| X03 hooks, X04 MCP approved server, X05 subagents | §13:364 | none | No typed hooks; no configured MCP server fixture; no subagents (not justified). | no | NOT_STARTED | P6.1 remainder |
| S01–S04 residual (#15) | ADR-0004 | security.py | Parent-directory swap race (no openat2); redaction not exhaustive. | no | PARTIAL | openat2 RESOLVE_BENEATH walk |
| S05–S12 mapping, S11, S12 | §9:258 | various | No S-ID ledger rows; MCP privilege abuse and IDE trust/CSP untested. | no | NOT_STARTED | Map tests; add S11 and S12 |
| K03 scheduler resource keys (#8) | §6 | tools.batch | No resource-key locks or dependent-skip. | no | IN_PROGRESS | — |
| K07 cost budget (#12) | ADR-0006 | kernel.py | Token budget with optional strict pre-dispatch reservation (ADR-0013; estimate basis on Chat endpoints); no price table. | yes: matched spend in the A/B | IN_PROGRESS | Maintainer: price table, or token budget as the matching control |
| T01–T10 (#13) | §8 | tools.py | Multi-file patch manifest with rollback added in ADR-0014; no regex mode, no process tools. | yes: generated apps are large multi-file writes | IN_PROGRESS | regex mode, process tools |
| Q07 approval stop | §15:398 | kernel.py, ide.py, cli.py | Closed for Service/CLI in ADR-0014 (durable stop, approve/deny, restart-safe); IDE UI is P5.3. | no | PASSED (Service/CLI) | P5.3 UI |
| P0.2-LINT (#2), P0.2-CI (#3) | §18 P0.2 | ci.yml | No recorded lint or type run; CI action SHAs unpinned. | no | BLOCKED / PARTIAL | Operator permits ruff and mypy |
| PERF-regression (#18) | §17 | — | p95 rule interpretation (median of runs versus every run) undecided. | no | IN_PROGRESS | Maintainer decision |
| P2.4/P2.5/I05/I06/LSP (#34, #35, #65, #67, #69) | §10; ADR-0009 | index.py, language.py | No native macOS/Windows watchers; I06 measured on one corpus; no headless Python or JS LSP; stale blocker text. | no | IN_PROGRESS | Close with limits |
| WEB01–WEB06 mapping, WEB05 injection, dev-local grant | §12; ADR-0010 | web.py | No WEB-ID mapping; no injection test; no dev-local grant. | no | PARTIAL | — |
| WEB-AGENT-EVAL (#92), WEB-TINYFISH (#91) | ADR-0010 | — | Needs live model or account. | no | BLOCKED | — |
| P4.3 browser worker / V04 | §12.2 | none | No Playwright worker. | only for web targets | NOT_STARTED | Kept mandatory (ADR-0011 order note) |
| iOS execution | §12.4; ADR-0011 | none | No macOS host. | only for iOS targets | BLOCKED (host) | — |
| P5.1–P5.6 / IDE01–IDE08 (#24) | §14 | ide.py, ide/vscode | No test-electron, VSIX, approval UI or protocol v2. | no (CLI suffices) | NOT_STARTED | — |
| ST02–ST06; retention | §13; ADR-0007 | state.py | No replay or isolation tests; no retention or pinning. | no | NOT_STARTED | — |
| PERF01–PERF06 / P7.1–P7.2 | §17 | benchmarks | No tracing spans; turn overhead and cancel p95 unmeasured. | no | NOT_STARTED | — |
| G0–G8 release gates | §19 | — | G1 blocked (live models), G3/G6/G7/G8 not started, G2/G4/G5 partial. | — | engineering preview | — |

## Document contradictions found (reconciled in ADR-0012, not by editing accepted ADRs)

- **ADR-0001:7** says the lockfile is BLOCKED; it later PASSED (ledger #1).
- **D10:** ADR-0004:8, ADR-0006:19 and ADR-0009:48 give different states. The current state is ledger #18 (p50 accepted provisionally, p95 rule pending).
- **Platforms:** ADR-0006:25,33 says only Linux was executed; CI later ran on macOS and Windows (ledger #29).
- **Registries:** ADR-0008:3,44 says no external registry was contacted; origins were later approved (ADR-0009:47, ledger #56).
- **VS Code providers:** ADR-0009:35 says they were not run; ADR-0009:6,64 says a real extension host was used.
- **Stale text:** stale blocker text in ledger #35 and #69, and stale lines in PROGRESS.md (13, 29, 43, 112-116, 151-152, 241).
- **Plan departures already recorded:**
  - ADR-0005:35 mounts the real workspace instead of a staged snapshot;
  - ADR-0010:116 has no dev-local grant (plan WEB01);
  - ADR-0011 re-orders §18.
