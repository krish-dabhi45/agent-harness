# Implementation progress and verification ledger

Format: `docs/plan/PHASE_LEDGER_TEMPLATE.md`. Machine-readable ledger: `docs/requirement-ledger.json`. Evidence: `docs/evidence/phase1/` (hashes in `SHA256SUMS`). Statuses are evidence-based; the model in every test is a scripted MOCK.

## Run / phase metadata

- Phase and work items: Phase 0 (P0.1 done; P0.2 partial; P0.3 done); Phase 1 slice (P1.1–P1.3, P1.5, P1.6 done for scope; P1.4 partial); **Phase 2 slice 1: P2.1–P2.3 (provider endpoints, model discovery, Chat Completions adapter, usage/token budget, error categories, live smoke tests) + cross-platform code paths; P2.6 compaction foundation (ADR-0007). P2.4 watcher index and P2.5 language intelligence implemented in the 2026-12-09 sprint (ADR-0009; offline-verified, partial — see sprint section).** **Phase 3 (P3.1–P3.3, P3.4 npm/native adapters): implemented and verified offline (ADR-0008); project dependency installation, system packages and real registries not done.**
- Repository: baseline content digest `306c81bd06182357b65bd1fa60b667ea4cb16d42fbbbc527a71da79086a587c7`; local git baseline commit `950840c` (unmodified v0.2). All Phase 0/1 changes are **uncommitted** in the working tree (`git diff 950840c`); the agent's commit attempt was denied by the session permission policy.
- Working tree / user changes: none found before work began (fresh import).
- Environment: Linux 7.0.0-44-generic x86_64, 4 CPUs, 15 GiB RAM; Python 3.12.16 (uv-managed `.venv`; system Python 3.14.4); Node v22.21.1; httpx 0.29.0, jsonschema 4.26.0, pytest 9.2.0, openai 2.54.0, anthropic 0.125.0 (installed, not pinned by lockfile); ripgrep not on subprocess PATH; Docker 29.10.0 daemon reachable; `bwrap` and `code` present but unused.
- Execution backend: `disabled` by default. **D02 decided: `sandbox` = bubblewrap + seccomp + systemd cgroup scope (ADR-0005)**, verified on this host (bubblewrap 0.11.1, systemd user session, AppArmor `bwrap-userns-restrict` profile). trusted-local used only in tests on synthetic tmp workspaces. No container started.
- Provider/model: no model IDs in the repo (ADR-0006). Endpoints/keys from environment only; model must be in the endpoint's `/models` list. No live API calls made: OPENAI_API_KEY and ANTHROPIC_API_KEY are not set in this environment (presence checked, values never read).
- Decisions: ADR-0001..0004 (`docs/decisions/`). Pending: D02, D03, D10 (below).
- Scope exclusions this session: Phase 2+ (providers live, context/LSP, dependency online, web/browser/vision, IDE product, packs, benchmarks vs competitors).

## Requirement ledger (summary; details in JSON)

| Requirement | Test IDs | Status | Evidence / blocker |
|---|---|---|---|
| REQ-ARCH baseline | BASELINE | PASSED | 16/16 v0.2 tests after root-cause fix; 40/40 total |
| REQ-ARCH lockfile | P0.2-LOCK | PASSED | `uv.lock` (30 packages, sha256-hashed); `uv lock --check` exit 0 |
| REQ-ARCH lint/type | P0.2-LINT | BLOCKED | ruff download denied |
| REQ-ARCH CI | P0.2-CI | IN_PROGRESS | workflow written, never executed |
| Fixture provider | P0.3 | PASSED | real CLI subprocess test, operator-gated |
| REQ-COMPAT shared policy | P1.1, K08 | PASSED | lock/parity/mode tests |
| REQ-KERNEL | K01, K02, K04, K05 | PASSED | see pytest.txt |
| REQ-STATE journal/recovery | K06, ST01 | PASSED | crash injection (BaseException stand-in for process death) |
| REQ-SCHED | K03 | IN_PROGRESS | resource-key locks/dependency skip not implemented |
| REQ-KERNEL budgets | K07 | IN_PROGRESS | token/cost budgets not implemented |
| REQ-TOOLS | T01–T10 | IN_PROGRESS | multi-file transaction, dirty buffers, process tools missing |
| REQ-VERIFY | Q01–Q08 | IN_PROGRESS | zero-test detection, baseline classification, ledger finalizer missing |
| REQ-SEC | S01–S04 | PASSED (best effort) | residual parent-dir race; redaction not exhaustive |
| REQ-EXEC | P1.6 / D02 | PASSED | sandbox self-test 8/8 + 14 adversarial tests; Docker backend still unverified |
| REQ-PERF regression | protected bench | PASSED | D10 resolved: interleaved A/B p50 +5.9..6.8 %, p95 +4.7..6.0 % |
| REQ-MODEL D03 | model list gate, env-only credentials | PASSED | Phase 2 tests |
| REQ-MODEL M01–M09 | adapters (offline, real SDK + mock HTTP) | IN_PROGRESS | live M07 skipped: no keys |
| REQ-KERNEL K07-tokens | token budget | PASSED | unknown usage stops budgeted runs |
| REQ-ARCH platforms | Linux/macOS/Windows | PASSED | CI run 48305849304 green on all three (platform-gated skips listed in the gap sprint section) |
| REQ-DEPS DPT01–DPT08 | dependency provisioning | PASSED | `tests/test_dependencies.py` (30 tests incl. sandbox variants); `docs/evidence/phase3/` |
| REQ-DEPS e2e crop | DEPS-E2E-CROP | PASSED | fixture crop wheel provisioned in sandbox; output validated by system Pillow 12.1.1 |
| REQ-DEPS real registry | DEPS-REAL-REGISTRY | BLOCKED | external package sources not authorized |
| REQ-DEPS project installs / system packages / attestations | DEPS-PROJECT, DEPS-SYSTEM, DEPS-ATTEST | NOT_STARTED | backlog |
| Remaining Phase 2–7 requirements | I, LSP, WEB, V, IDE, X, CAP, APP, PERF, BENCH | NOT_STARTED | v0.2 behavior preserved |

### Milestone 2026-12-11: interactive CLI, physical-device audit, browser worker, app-run freeze (ADR-0015)

Decision record: `docs/decisions/ADR-0015-interactive-cli-audit-app-delivery.md`. Evidence: `docs/evidence/adr0015/`.

**Baseline.** Reproduced 255 passed / 17 skipped; Node 4/4 with the venv `python` on PATH. The rehearsal server was not running.

**Operator decisions (2026-12-10).**
- Key file `~/.config/agent-harness/nvidia.key` (0600), operator-created.
- 131,072 tokens per message (estimate-based reservation accepted); 3,000,000 total for live work.
- CPH2471 authorized for the generated app and the fixture reference audit.
- All three skills approved.
- Feasibility app only; no A/B trial.

**Done and verified (MOCK_PROVIDER / DETERMINISTIC / LIVE_WEB).**
- **Interactive CLI** (`chat.py`; Service `continue`/`steer`/`runs`/`diff`): real-pty tests, a clean-venv install check and startup of 0.19 s median.
- **Approval binding** (approval id, per-call decisions, argument digests).
- **`--verify-tests`**.
- **K07 first-request calibration** (chars/2, replayed against ADR-0014 live data).
- **Physical CPH2471 fixture audit**: 39/39 after the explorer fixes (case-folded tracing; no capture of, or input into, foreign windows) and evaluator fixes (streamed logcat, case-insensitive labels).
- **Browser worker** (headless Chrome over a CDP pipe, egress gate per request, robots.txt): local fixture test and live example.com.
- **Skills** approved into the catalog; the UI/UX Pro Max package gained its MIT LICENSE (`tree:c7d15063…`).

**Frozen before generation.** `docs/evaluation/adr0015/FREEZE.md` holds the task, the protected acceptance check (A1–A11, dry-run validated on the fixture), the settings and the budget.

**Pending live (operator key file not yet present).**
- `benchmarks/cli_live_session.py`: live CLI scenarios 1–10.
- `benchmarks/app_dev_live.py`: natural-language audit → PRD → app build → approval-gated install → device checks → independent acceptance.

**Still BLOCKED.**
- Independent design review (no reviewers).
- P0.2-LINT (ruff denied again by the permission policy).
- Native OpenAI/Anthropic live qualification (no keys).

**Next action.** When the key file exists, run the two live drivers (commands in the gap ledger), then update the ledgers with `ledger_update.py` and the evidence sums.

### Milestone 2026-12-10d: live qualification (blocked) and execution-prerequisite slices (ADR-0014)

- **Live (after the operator supplied a key):** all 8 tests of `tests/test_live_nvidia.py` passed against the real endpoint (32 inference requests, 71,899 tokens, 0 retries, 0 overshoot), after two fixes driven by measurements: coding-test cap 14,000→24,000 and file-tool line arrays (`--line-arguments`; the endpoint cut multi-line string tool arguments at the first newline). First-request input estimate under-counts by ~40 %. Evidence `docs/evidence/adr0014/live/`. The key was pasted in chat: rotate it.
- **Slices (DETERMINISTIC, tests/test_prerequisites.py, 11):** T01 `apply_patch` transaction; Q03 per-batch digest check + read-only verification inputs in the sandbox; Q07 durable approval stop (`--approve-tool`, `--resume ID --approve|--deny`); K07 `--strict-tokens guaranteed` + per-request estimate/usage records + unknown-usage counting; Q08 manifest ownership in the ledger verdict.
- **Other:** Impeccable package now carries the upstream MIT licence (digest `tree:6896c549…42e0`); A/B 001 pre-registration completed as a draft (not registered).
- **Baseline:** 242 passed, 9 skipped; Node 4/4. **Final:** 254 passed, 17 skipped (live tests: run separately, see §1a), exit 0; Node 4/4.
- **Next action:** blocker 15.

### Milestone 2026-12-10c: selected compatible endpoint, image cap, strict token reservation, skill packages (ADR-0013)

- **Scope:** operator decisions of 2026-12-10 (model `thinkingmachines/inkling-2-small`, `openai` adapter, `openai-chat`, `https://integrate.api.nvidia.com/v1`; skill candidates; physical-device preference). Offline work only: no request was sent to the endpoint, nothing was approved into the skill catalog, nothing was run on the attached device.
- **Baseline reproduced:** 235 passed, 9 skipped; **Final:** 242 passed, 9 skipped (live); Node 4/4 (`docs/evidence/adr0013/`).
- **Added:** `--max-images`, `--reasoning-effort`, `--strict-tokens`, `token_breakdown`, `budget_overshoot`; `tests/test_compatible_endpoint.py` (7, real SDK over a mock transport enforcing the documented 422 image rule); `benchmarks/impeccable_native_package.py`; `docs/evaluation/skill-ab-001-preregistration.md` (draft).
- **Not claimed:** live behaviour of the endpoint, strict input bounds on Chat Completions (estimate basis), model listing availability, any UI quality or generation result.
- **Next action:** operator items in blocker 14.

### Milestone 2026-12-10b: protected verification, skills, audit reliability, build readiness (ADR-0012)

- **Baseline reproduced:** 210 passed, 9 skipped (live); Node 4/4.
- **Final:** 235 passed, 9 skipped (live); Node 4/4 (`docs/evidence/adr0012/pytest.txt`).
- **Cumulative gaps:** `docs/gap-ledger.md`.

| Item | Status | Evidence |
|---|---|---|
| Q01–Q06, Q08 (zero tests, skips, tampering incl. protected paths/dirs, baseline classification, provenance, counts, evidence-computed release status) | PASSED | `tests/test_verification.py` (real pytest); `ledger-check.json` |
| Q07 approval half | IN_PROGRESS | needs P5.3 approvals |
| P6.1 X01/X02 skills (Agent Skills format, digest approval, progressive load, scoped resources, no escalation, resume policy) | PASSED (offline) | `tests/test_skills.py`; `skills-eval.json` (frontend-design and ui-ux-pro-max compatible; impeccable needs a binary download, so not approvable as-is) |
| Skill approval | BLOCKED (operator) | no skill in the operator catalog |
| ADR-0011 L4 (settings persistence) | PASSED (live) | reproduced missing before; 3/3 after |
| Scrolling, occlusion, semantic input, duplicate suppression, resume identity, budgets | PASSED (live and offline) | `before-extended-audit-eval.json` vs `after-audit-eval.json` (all 26 ground-truth items 3/3) |
| device_install (approval-gated) | PASSED | live + aapt2 mismatch test |
| Known-good project build/lint/install/launch/screenshot/audit through the harness (scripted model) | PASSED | `build-readiness.json`. Pre-existing project, not generation. |
| Project dependency installs (DEPS-PROJECT) | BLOCKED | not exercised: the project has no third-party dependencies |

**Files:**

- **New source:** `src/agent_harness/{verify,skills,ledger}.py`.
- **Changed source:** `src/agent_harness/{kernel,tools,device,audit,prd,ide,cli}.py`.
- **New tests:** `tests/{test_verification,test_skills}.py`; changed `tests/test_device_audit.py`.
- **Fixture:** HelpActivity added, `build.sh` (PATH, `LINT=1`), `ground_truth.json` extended.
- **Benchmarks:** new `benchmarks/{skills_eval,build_readiness}.py`; changed `benchmarks/audit_eval.py`.
- **Docs:** ADR-0012 and `docs/gap-ledger.md` (new); `CHANGELOG.md`, `docs/security/threat-model.md` and the ledger updated.

**Next increment gate:** not met. Blockers:

- live model access (M07/V01/C01);
- a physical device or authorized reference app;
- approved package origins and egress for project dependencies;
- the operator's skill approval;
- a pre-registered A/B protocol (BENCH01/03/04, rubric).

### Sprint 2026-12-10: P4.5 + reference-app audit half of P6.4 (ADR-0011)

**Scope.** P4.5 and the reference-app audit half of P6.4 were promoted per the maintainer directive; the plan's order amendment is in §18. Nothing existing was recreated:

- MCP stdio uses the pinned SDK;
- persistence uses State schema v5 and the artifact store;
- tools use `Tools.register` and the `policy()` fingerprint;
- the service gained an `audit` op;
- public research uses the web gateway (ADR-0010).

No browser work existed to preserve.

| Item | Status | Evidence |
|---|---|---|
| Upstream audit, revisions and licenses (App Factory f309cf0, Maestro 7279552 / CLI 2.11.0, mobile-mcp d1e9469 / 1.0.10, DroidBot cc4cc93, android_env 534287e, android_world 55ddaf5) | DONE | ADR-0011 table |
| Pinned MCP SDK with Maestro stdio (`mcp==2.3.0`, protocol 2025-11-25, tool schemas listed) | PASSED (live) | `backends.json`; ADR-0011 |
| Backend comparison: Maestro / mobile-mcp / uiautomator dump (cold, warm, interaction, recovery) | PASSED (live) | `backends.json` |
| Device lease, ownership, stale screen/element/target checks, bounded recovery, cancellation | PASSED (live and offline) | `device-tools-live.json`; `tests/test_device_audit.py` |
| Tools `device_*` in the registry behind an operator grant in the resume policy | PASSED | tests; live tool check |
| Autonomous exploration on the fixture (3 runs) | PASSED (live) | `audit-eval.json`: 6/6 screens, 14/14 transitions, 2/2 rules, 1/1 exceptional, 3/4 lifecycle, no denied actions executed |
| Persisted evidence → validated structured PRD, through the harness CLI | PASSED (live) | `cli-audit.json`; `PRD-notes-fixture.md` |
| Model reasoning for ambiguous input | IMPLEMENTED; simulated only | live blocked: no model keys |
| Model-driven baseline comparison | BLOCKED | no model keys; operator command in ADR-0011 |
| Third-party reference app / physical device | BLOCKED | none authorized or attached |
| Full suite | 210 passed, 9 skipped (live) | `docs/evidence/phase4-device/pytest.txt` |

**Files:**

- **New source:** `src/agent_harness/{device,audit,prd}.py`.
- **Changed source:** `src/agent_harness/{state,tools,ide,cli}.py`.
- **New tests and fixtures:** `tests/test_device_audit.py`; `tests/fixtures/android/{notes/*,hierarchies/*.json}`.
- **New benchmarks:** `benchmarks/{device_backends,audit_eval,device_tools_live}.py`.
- **Docs:** ADR-0011 (new); updated `docs/plan/IMPLEMENTATION_PLAN.md` (order note), `CHANGELOG.md` and `docs/security/threat-model.md`.

### Phase 4 amendment 2026-12-10: production web intelligence, P4.1 + P4.2 (ADR-0010)

| Item | Status | Evidence (`docs/evidence/phase4-web/`) |
|---|---|---|
| Kilo Code audit at `ab82cc1e44dedcca6280cf30f57e539e9ffa266b` (5 files) | done | ADR-0010 |
| MCP transport: official SDK `mcp==2.3.0` (optional extra `web`), pinned in `uv.lock` | implemented | `pyproject.toml`, `uv.lock` |
| Exa + Parallel hosted MCP, anonymous, fixed endpoints, tool allowlist, schema-validated args | offline-verified + **live-verified** (anonymous) | `pytest.txt` (44 web tests), `live-smoke.txt` (3 passed) |
| Unified `web_search` (purposes, auto/exa/parallel, deterministic fallback, budget, cooldown, cache) | offline-verified + live-verified | MCP-W11–W14, `eval.json` |
| `web_fetch`: direct SSRF-safe HTTP; provider extraction behind the same URL policy | offline-verified; direct and provider fetch live-verified | MCP-W18, `live-smoke.txt` |
| Search-quality evaluation (20 queries × exa/parallel/auto) | measured (automatic proxies) | `eval.json` |
| Context7 | evaluated; not integrated (no benefit shown; 3.9–11.3 s per item) | `eval.json` |
| TinyFish | **blocked**: needs an account; no image search offered | ADR-0010 |
| Research-driven agent evaluation with independent grading | **blocked**: no live model credentials | — |
| Brave | no longer required; optional adapter (protected v0.2 test passes) | `pytest.txt` |

Observed limits:
- **Exa anonymous rate limit:** hit during the evaluation. In `auto` mode, 6 attempts were refused and all 6 fell back to Parallel. Numeric anonymous limits are undocumented by both vendors.
- **Exa HTTP 503:** one explicit Exa query got a 503.
- **Not built:** PDF parsing and JavaScript rendering in direct fetch (the browser is P4.3).
- **Not production-ready:** search quality is measured by proxies only.

### Sprint 2026-12-09: Phase 3 accepted; P2.4, P2.5 and Phase 2 gaps (ADR-0009)

Maintainer decisions: Phase 3 accepted as an offline milestone. PyPI and npm are approved candidate origins (exact locks and per-tool approval still required; redirects restricted). The p50 read slowdown is accepted provisionally. No imaging libraries for demos.

| Item | Status | Evidence (`docs/evidence/phase2-sync/`) |
|---|---|---|
| Lockfile for provider SDKs | implemented, verified (`uv lock --check`) | `uv.lock` |
| Catalog origin allowlist + redirect restriction | offline-verified | `test_redirects_followed_only_within_approved_origins_…` |
| P2.4 query path without tree enumeration, inotify, coalesced queue, agent-edit notification | offline-verified (Linux) | `test_index_sync.py` (10), bench |
| P2.4 .gitignore + operator exclusions | offline-verified, checked against `git check-ignore` | `test_gitignore_semantics_match_git_check_ignore` |
| P2.4 reconciliation (restart, overflow, ignore change), transactions, freshness | offline-verified | `test_index_sync.py` |
| P2.4 dependency records (Python AST, JS/TS lexical) | offline-verified; JS/TS lexical only | `test_dependency_records_…` |
| P2.4 macOS/Windows (poll mode / VS Code file events) | partial: written, not executed | — |
| P2.4 I06 ranking evaluation | not started | — |
| P2.5 headless LSP client (one configurable server) | offline-verified with the real Dart language server, trusted-local and sandbox | `test_language.py` |
| P2.5 AST/lexical fallback, versions, stale-position and unsaved-buffer guards | offline-verified | `test_language.py` |
| P2.5 VS Code providers via bridge | partial: protocol test + mock-VS Code translation tests; **no real extension host run** | `node.txt`, `test_service_routes_…` |
| Prompt caching (official endpoints only) | implemented; request shapes verified with real SDKs over mock HTTP; hit rate not measured | `test_prompt_caching.py` |
| Live provider validation (M07, G1) | **blocked**: no keys / authorized model IDs | 6 skipped |

**Phase 2 is not complete:** live validation is blocked, the real VS Code host is unverified, I06 is not done and macOS/Windows are not executed.

### Gap sprint 2026-12-09 (remaining Phase 2/3 items)

Maintainer decisions:
- **Live provider runs:** the operator runs them (command in blocker 4).
- **macOS/Windows:** a private GitHub repo plus the CI matrix.
- **Project dependency installs:** wait for the Phase 4 egress policy.
- **Signatures:** npm registry signatures and PyPI PEP 740, as an optional `signatures` extra.

| Item | Status | Evidence |
|---|---|---|
| Real VS Code extension host (LSP-VSCODE) | PASSED (VS Code 1.144.1, Xvfb, built-in TypeScript providers; agent run with MOCK scripted model through the real service). Webview and modal dialog not driven | `docs/evidence/phase2-sync/vscode-host.json` |
| I02: edit during scan, git checkout, permission change and restore | PASSED (Linux). Fixed: an unreadable directory broke every sync | `test_index_sync.py` |
| I04: JS/TS parser (Tree-sitter) | PASSED | `test_js_ts_symbols_come_from_a_parser_not_line_patterns` |
| Global git excludes file | PASSED (checked against `git check-ignore`) | `test_global_git_excludes_file_matches_git_check_ignore` |
| I06 ranking evaluation | PASSED: BM25 MRR 0.944 vs rg-only 0.499 (40 self-annotated queries) | `docs/evidence/phase2-ranking/ranking-eval.json`, ADR-0009 |
| DEPS-ATTEST: npm signatures + PEP 740 | PASSED (offline tests and real registries) | `test_dependencies.py`, `docs/evidence/phase3-registry/` |
| DEPS-REAL-REGISTRY | PASSED: PyPI sampleproject + npm semver provisioned in the sandbox | `docs/evidence/phase3-registry/provision-sandbox.json` |
| DEPS-PROJECT | BLOCKED by decision (Phase 4 egress) | — |
| Live providers (M07) | BLOCKED: operator-run | blocker 4 |
| macOS/Windows | PASSED on CI. Run 48305849304 (private repo `krish-dabhi45/agent-harness`, branch `phase2-3-gaps`): ubuntu 147 passed / 10 skipped; macOS 121 / 36; Windows 116 / 41; Node 4/4 on each; Python 3.12 and 3.13. Skips are platform-gated: the sandbox is Linux x86_64 only, inotify is Linux only, and some fixtures need POSIX shell/pgrep. Also skipped everywhere: the Dart SDK, the Pillow validator and live tests. | GitHub Actions |
| CI-found fixes | Throwaway HOME for trusted-local installs/tools (the cache root was HOME). Windows: POSIX import resolution; rooted `/x` paths rejected as documents/notifications; UTF-8 reads of source, `.gitignore`, LSP lines, capability JSON. | commits after `d3b8a91` |

### Phase 2 prerequisite audit (2026-12-09, before Phase 3)

| Item | Audit | Evidence (`docs/evidence/phase3/pytest.txt`) |
|---|---|---|
| P2.1 SDK pinning, profiles, streaming, continuation | PARTIAL | adapters/continuation pass over mock HTTP (test_phase2_providers.py, test_compaction.py); no lockfile; no live run |
| P2.2 retries, usage, credentials | VERIFIED (offline) | test_token_budget_…, test_provider_errors_are_categorized_…, test_endpoint_configuration_rules |
| P2.3 live provider smoke | BLOCKED | 6 live tests skipped: no keys |
| P2.4 discovery/ignore, watcher, FTS/AST/edges (repository synchronization) | NOT_IMPLEMENTED | only v0.2 CodeIndex (full walk per query, Python AST only) |
| P2.5 LSP | NOT_IMPLEMENTED | no LSP client |
| P2.6 token budgets, compaction, caching | PARTIAL | budgets, compaction, artifact recovery verified offline; prompt caching not implemented; no live run |

Phase 2 is therefore **not complete**. P2.4/P2.5, prompt caching, the lockfile and live validation stay in the backlog; Phase 3 proceeded on the maintainer's explicit directive.

## Test execution log

| Check | Command | Exit | Result | Evidence |
|---|---|---:|---|---|
| BASELINE (before changes) | `PYTHONPATH=src python -m pytest -q` | 1 | 15 passed, 1 failed (`test_real_edit_and_verify`) | this file |
| Baseline after fix (×5) | same | 0 | 16 passed each | this file |
| Full suite | `PYTHONPATH=src python -m pytest -v -p no:cacheprovider` | 0 | 54 passed in 31.82 s (incl. 14 sandbox adversarial) | `docs/evidence/phase1/pytest.txt` |
| Sandbox probe | `agent-harness --probe --execution sandbox --workspace <repo>` | 0 | verified_isolation=true, 8/8 checks, MemoryMax 2 GiB, MemorySwapMax 0, TasksMax 512 | `probe-sandbox.json` |
| Node bridge | `node --test ide/vscode/bridge.test.js` | 0 | 1 passed | `node.txt` |
| ADR-0013 baseline | `.venv/bin/python -m pytest -q -p no:cacheprovider` | 0 | 235 passed, 9 skipped | `docs/evidence/adr0013/baseline-pytest.txt` |
| ADR-0013 final | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 242 passed, 9 skipped (6 live provider, 3 live web) | `docs/evidence/adr0013/pytest.txt` |
| ADR-0013 Node | `PATH=.venv/bin:$PATH PYTHONPATH=src node --test ide/vscode/bridge.test.js ide/vscode/language.test.js` | 0 | 4/4 (a first run without the venv on PATH failed: `spawn python ENOENT`) | `docs/evidence/adr0013/node.txt` |
| ADR-0013 image-cap mutation | new image test with `max_images` removed | 1 | run failed with HTTP 422 from the mock (test fails as intended) | this file |
| ADR-0013 Impeccable package ×2 | `PYTHONPATH=src .venv/bin/python benchmarks/impeccable_native_package.py <clone> <out>` | 0 | same digest `tree:9667d37d…1eb222b` both builds | `impeccable-native-package.json` |
| ADR-0013 ledger | `.venv/bin/python -m agent_harness.ledger .` | 0 | 119 entries: 84 PASSED, 15 IN_PROGRESS, 12 BLOCKED, 8 NOT_STARTED; 0 demoted, 0 altered | `ledger-check.json` |
| ADR-0014 baseline | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 242 passed, 9 skipped | `docs/evidence/adr0014/baseline-pytest.txt` |
| ADR-0014 CLI discovery | `OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1 … agent_harness.cli --list-models --provider openai` | 2 | refused: OPENAI_API_KEY not configured (no request) | `cli-list-models.txt` |
| ADR-0014 listing probe | `curl https://integrate.api.nvidia.com/v1/models` (unauthenticated) | 0 | HTTP 200, 33 models, exact id listed | `models-probe.json` |
| ADR-0014 live suite | `pytest -m live tests/test_live_nvidia.py` | 0 | 8 skipped (BLOCKED: live disabled, no key) | `live-blocked.txt` |
| ADR-0014 rehearsal | live suite against `rehearsal_server.py` on 127.0.0.1 | 0 | 8 passed (MOCK_PROVIDER; after fixing 3 suite defects) | `rehearsal-mock-provider.jsonl` |
| ADR-0014 Impeccable package ×2 | `benchmarks/impeccable_native_package.py` | 0 | same digest `tree:6896c549…42e0` | `impeccable-native-package.json` |
| ADR-0014 build readiness | `AGENT_HARNESS_FIXTURE_PROVIDER=1 PYTHONPATH=src .venv/bin/python benchmarks/build_readiness.py emulator-5584` | 0 | checks_passed (exit status only); screens 7/7, transitions 100 %, all ground-truth items | `build-readiness.json` |
| ADR-0014 final | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 254 passed, 17 skipped (all live; live suite run separately: 8/8 LIVE_API) | `pytest.txt` |
| ADR-0014 Node | `PATH=.venv/bin:$PATH PYTHONPATH=src node --test ide/vscode/bridge.test.js ide/vscode/language.test.js` | 0 | 4/4 | `node.txt` |
| Dispatch bench | `PYTHONPATH=src python benchmarks/local_dispatch.py` | 0 | read p50 0.313/p95 0.358 ms; 4-read p50 1.326/p95 1.541 ms (n=250) | `bench-dispatch.json` |
| Baseline dispatch (HEAD copy, same host, ×3) | same on `git archive HEAD` | 0 | read p50 0.274–0.286; 4-read p50 1.162–1.219, p95 1.311–1.402 | this file |
| Index bench | `PYTHONPATH=src python benchmarks/index_refresh.py` | 0 | unchanged (index code not modified) | `bench-index.json` |
| Docker probe | `agent-harness --probe --execution docker --docker-image python:3.12-slim …` | 0 | available=false (image absent), verified_isolation=false | `probe-docker.json` |
| Phase 2 full suite | `PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 65 passed, 6 skipped (live, disabled) | `docs/evidence/phase2/pytest.txt` |
| D10 A/B | `PYTHONPATH=src:/tmp/ab python benchmarks/ab_read_dispatch.py 5000` ×3 | 0 | p50 +5.9..+6.8 %, p95 +4.7..+6.0 % | `docs/evidence/phase2/d10-ab-read-dispatch.jsonl` |
| Model list without key | `agent-harness --list-models --provider openai` | 2 | exact OPENAI_API_KEY blocker | `docs/evidence/phase2/list-models-no-key.txt` |
| Phase 3 full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 122 passed, 6 skipped (live) in 131 s | `docs/evidence/phase3/pytest.txt` |
| Phase 3 Node bridge | `PATH=.venv/bin:$PATH node --test ide/vscode/bridge.test.js` | 0 | 1 passed (exit 1 without a `python` on PATH: spawn ENOENT) | `docs/evidence/phase3/node.txt` |
| Dependency bench | `PYTHONPATH=src python benchmarks/dependencies.py docs/evidence/phase3` | 0 | see ADR-0008 table; crop validated (16x12, pixels match) | `bench-dependencies.json`, `crop-task-*.png` |
| D10 A/B (Phase 3) | `PYTHONPATH=src:<v0.2 copy> python benchmarks/ab_read_dispatch.py 5000` ×5 | 0 | p50 +10.3..+10.9 %, p95 +8.5..+9.8 % (before fix: +22..+25 %) | `d10-ab-read-dispatch.jsonl`, `d10-ab-before-fix.jsonl` |
| Lockfile | `uv lock`; `uv lock --check` | 0; 0 | 30 packages resolved; lock current | `uv.lock` |
| Sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 141 passed, 6 skipped (live) in 132 s | `docs/evidence/phase2-sync/pytest.txt` |
| Phase 4 web full suite | same | 0 | 195 passed, 9 skipped (6 provider live, 3 web live) in 141 s | `docs/evidence/phase4-web/pytest.txt` |
| Phase 4 web live smoke | `AGENT_HARNESS_LIVE_WEB=1 PYTHONPATH=src python -m pytest tests/test_web_live.py -v -s` | 0 | 3 passed (anonymous Exa, Parallel, auto + direct) | `live-smoke.txt` |
| ADR-0012 baseline | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -q -rs -p no:cacheprovider` | 0 | 210 passed, 9 skipped (reproduced) | — |
| ADR-0012 full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 235 passed, 9 skipped (live) in 150 s | `docs/evidence/adr0012/pytest.txt` |
| ADR-0012 before/after audits | `PYTHONPATH=<frozen src or src> .venv/bin/python benchmarks/audit_eval.py emulator-5584 <notes.apk> --runs N` | 0 | before: PRD invalid, 9 ground-truth items missed; after: 26/26 ×3 | `before-*.json`, `after-audit-eval.json` |
| Build readiness | `AGENT_HARNESS_FIXTURE_PROVIDER=1 PYTHONPATH=src .venv/bin/python benchmarks/build_readiness.py emulator-5584` | 0 | checks_passed (first attempt failed: java not on sandbox PATH; fixed in build.sh) | `build-readiness.json` |
| Skills compatibility | `PYTHONPATH=src .venv/bin/python benchmarks/skills_eval.py <name>=<dir>@<repo> …` | 0 | 3 spec-valid; impeccable needs a binary download | `skills-eval.json` |
| Ledger finalizer | `PYTHONPATH=src .venv/bin/python -m agent_harness.ledger .` | 0 | 79 PASSED, 0 demoted, 0 altered; engineering preview | `ledger-check.json` |
| Phase 4 device sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 210 passed, 9 skipped (live) in 144 s | `docs/evidence/phase4-device/pytest.txt` |
| Device backends | `PYTHONPATH=src .venv/bin/python benchmarks/device_backends.py emulator-5584 <mobile-mcp lib/index.js> nutri-audit` | 0 | see ADR-0011 | `backends.json` |
| Audit evaluation | `PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py emulator-5584 <notes.apk> --runs 3` | 0 | 3/3 explorer runs completed; baseline blocked | `audit-eval.json` |
| CLI audit | `PYTHONPATH=src .venv/bin/python -m agent_harness.cli --workspace <ws> --state-dir <dir> --audit --device emulator-5584 --device-app dev.harness.notes --device-allow '^Delete$'` | 0 | completed, PRD valid, 134 s | `cli-audit.json` |
| Device tools live | `PYTHONPATH=src .venv/bin/python benchmarks/device_tools_live.py emulator-5584` | 0 | 7/7 checks | `device-tools-live.json` |
| Web evaluation | `PYTHONPATH=src python benchmarks/web_eval.py` | 0 | see ADR-0010 table | `eval.json` |
| Node (web sprint) | `PATH=.venv/bin:$PATH node --test ide/vscode/bridge.test.js ide/vscode/language.test.js` | 0 | 4 passed | `node.txt` |
| Sprint Node tests | `PATH=.venv/bin:$PATH node --test ide/vscode/bridge.test.js ide/vscode/language.test.js` | 0 | 4 passed (language.test.js uses a mock VS Code API) | `docs/evidence/phase2-sync/node.txt` |
| Index sync bench | `PYTHONPATH=src:<v0.2 copy> python benchmarks/index_sync.py` | 0 | 10,000 files: warm query p50 0.83 ms (v0.2 1,422 ms), external edit visible p50 1.9 ms, burst 0.61 s | `bench-index-sync.json` |
| D10 A/B (sprint) | `ab_read_dispatch.py 5000` ×8 | 0 | p50 median +10.3 %; p95 median +9.05 %, range +1.9..+13.4 % | `d10-ab-read-dispatch.jsonl` |
| Gap sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 150 passed, 6 skipped (live) in 134 s | `docs/evidence/phase2-sync/pytest-gaps.txt` |
| Gap sprint Node tests | `PATH=$PWD/.venv/bin:$PATH node --test ide/vscode/bridge.test.js ide/vscode/language.test.js` | 0 | 4 passed (a relative PATH entry fails: the bridge spawns from another cwd) | — |
| Real VS Code host | `PYTHONPATH=src .venv/bin/python ide/vscode/host/run_host.py docs/evidence/phase2-sync/vscode-host.json` | 0 | ok, VS Code 1.144.1 | `vscode-host.json` |
| I06 ranking | `RG=<VS Code bundled rg> PYTHONPATH=src .venv/bin/python benchmarks/ranking_eval.py docs/evidence/phase2-ranking/ranking-eval.json` | 0 | see ADR-0009 table | `ranking-eval.json` |
| Real registry lock | `python -m agent_harness.capabilities lock-pypi --registry https://pypi.org/simple --executable sample 'sampleproject==4.0.0'`; `lock-npm --registry https://registry.npmjs.org --executable semver 'semver@7.6.3'` | 0; 0 | PEP 740 verified (pypa/sampleproject, release.yml); npm signature verified | `docs/evidence/phase3-registry/lock-*.json` |
| Real registry provisioning | `PYTHONPATH=src .venv/bin/python benchmarks/registry_provision.py docs/evidence/phase3-registry` | 0 | both ok in sandbox; cache reuse ok | `provision-sandbox.json` |
| Lint | `uvx ruff check …` | — | denied by permission policy | — |

## Decision log

| ID | Question | Decision / pending | Impact |
|---|---|---|---|
| ADR-0001 | Baseline, VCS, dev env | accepted | local git, py3.12 venv |
| ADR-0002 | One Service for CLI/IDE; read-only default; shared lock | accepted; **CLI migration needs maintainer ack** | `--mode edit` now required for writes |
| ADR-0003 | Journal, reconciliation, undo, verification limits | accepted | new statuses `recovery_required`, `blocked`, `failed_checks` |
| ADR-0013 | Selected compatible endpoint; image cap; strict reservation; skill packages; device | accepted for offline scope; live qualification, skill approval and device use await the operator | new opt-in flags; defaults unchanged |
| ADR-0014 | Live qualification suite; T01/Q03/Q07/K07/Q08 slices | accepted; live qualification blocked on operator credentials | new opt-in flags `--approve-tool`, `--approve`, `--deny`, `--strict-tokens guaranteed`; tool `apply_patch` |
| ADR-0004 | File policy, error codes, redaction | accepted | ~10% local read overhead |
| D02 / ADR-0005 | Execution backend | **decided by maintainer**: same model as Claude Code / Codex (bubblewrap + seccomp), exact spec in ADR-0005 | `--execution sandbox` available; default stays `disabled` |
| D03 / ADR-0006 | Models, credentials, live ceiling | **decided by maintainer**: endpoint `/models` list, env-only base URL + key, 1M tokens/provider/session for live tests | live runs need local keys + model env |
| Platforms / ADR-0006 | Linux, macOS, Windows | **decided by maintainer** | sandbox only on Linux; macOS Seatbelt pending a Mac |
| D10 / ADR-0006 | Redaction overhead | **resolved by optimization** (< 10 %, measured) | none |
| ADR-0007 | Session compaction | accepted (maintainer) | schema v3 |
| ADR-0008 | Capability registry and dependency provisioning | accepted (maintainer Phase 3 directive) | schema v4 `provisioning`; `run_capability` also with `sandbox`; `run_command` recovers catalog executables once |
| Pending | External package sources (PyPI / npm registry) | **operator decision required** | real-package provisioning blocked until approved |
| ADR-0012 | Protected verification, skills, audit reliability, build readiness | **decided (directive 2026-12-10)**: verifier argv dirs pinned, `--protect`, count-aware verification, baseline classification; Agent Skills with digest approval and progressive loading; no skill approved yet | `--protect`, `--allow-skips`, `--skill`, `--no-skills`, `--device-install`, `python -m agent_harness.{skills,ledger}` |
| Pending | Skill approval; package origins for project dependencies (pub.dev / Maven Central / Google Maven / npm); A/B protocol; cost budget control | operator | next increment gate |
| ADR-0011 | Reference-app audit backend and PRD | **decided (directive 2026-12-10)**: Maestro `maestro mcp` (inspect only) + adb; DroidBot-style explorer; App Factory PRD checks adapted to independent redesign | `device_*` tools, `--audit`, schema v5 |
| Pending | Authorized third-party reference app, physical device, model keys for reasoning and the baseline arm | operator | live qualification beyond the fixture |
| ADR-0010 | Web search default | **decided by maintainer**: Exa + Parallel hosted MCP (anonymous) replace Brave; Brave optional adapter | `web_search`/`web_fetch`; `[web]` extra |
| Pending | Web provider keys | operator: `AGENT_HARNESS_WEB_AUTH=exa,parallel` + keys only if anonymous limits are insufficient (may incur cost) | anonymous Exa limit observed during evaluation |
| Pending | Read dispatch p50 +10.3–10.9 % vs v0.2 (p95 +8.5–9.8 %, criterion met) | operator decision | accept, or drop the per-read output hash from the compaction dedup identity |

## Blocker records

1. ~~P0.2-LOCK~~ resolved (`uv.lock`). P0.2-LINT — `uv lock` and `uvx ruff check` were denied by the development session permission policy. No alternative attempted (would circumvent the denial). Operator input: run `uv lock` and `uvx ruff check --select F,B src tests` yourself, or allow these commands. Independent work continued.
2. ~~REQ-EXEC / D02~~ — resolved by ADR-0005. Remaining: network allowlist proxy (Phase 4), aarch64/macOS backends.
3. ~~REQ-PERF / D10~~ — resolved (ADR-0006).
4. M07 live — operator-run (decision 2026-12-09). In your own terminal: export `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (+ optional base URLs). Pick model IDs from `PYTHONPATH=src .venv/bin/python -m agent_harness.cli --list-models --provider openai` (and `anthropic`), then export `AGENT_HARNESS_LIVE_OPENAI_MODEL` / `AGENT_HARNESS_LIVE_ANTHROPIC_MODEL`. Run `AGENT_HARNESS_LIVE=1 PYTHONPATH=src .venv/bin/python -m pytest -m live -rs -s tests/test_live_providers.py` and record the summary here.
5. ~~macOS/Windows execution~~ — CI matrix green (run 48305849304). Remaining: the macOS Seatbelt sandbox still needs design + a Mac; on macOS/Windows the index runs in poll mode. Formerly: no host here. Operator: a remote with Actions (matrix ready) or local runs on a Mac and a Windows PC. macOS Seatbelt sandbox needs a Mac to verify before it can be enabled.
6. ~~DEPS-REAL-REGISTRY authorization~~ — origins approved 2026-12-09; no real package provisioned (not needed). Formerly: external package sources not authorized. Operator: approve (or not) `https://pypi.org/simple` + `https://files.pythonhosted.org` and `https://registry.npmjs.org` as origins; then `python -m agent_harness.capabilities lock-pypi …`, review, set `approved`/`policy.online` in the catalog.
7. REQ-PERF — p50 accepted provisionally. p95 median +9.05 % but 2 of 8 runs above 10 %: maintainer to state whether the rule applies to the median of runs.
9. WEB-AGENT-EVAL — research-driven agent evaluation needs live model keys (same as item 4).
13. ADR-0012 gate for the next increment: live model keys + model ids (M07), physical device or authorized reference app, approved package origins and command egress for project dependencies (DEPS-PROJECT, P1.6), operator skill approval, pre-registered design A/B protocol (BENCH01/03/04). See `docs/gap-ledger.md`.
14. ADR-0013 operator items: (a) configure credentials locally and authorize endpoint use and a budget, then `--list-models` (is the exact id listed? `/v1/models` is undocumented) and `tests/test_live_providers.py`; (b) confirm the total-run token budget (131,072 proposed); (c) review and approve skill directories (`python -m agent_harness.skills approve <dir>`; Impeccable: build with `benchmarks/impeccable_native_package.py`, MIT text of ehmo's platform-design-skills still to obtain); (d) fill the open items of `docs/evaluation/skill-ab-001-preregistration.md`; (e) name the target package and permitted operations for the attached physical device (model CPH2471).
15. ADR-0014 operator items: (a) rotate the NVIDIA key pasted in chat (live suite already run and passed); (b) accept or reject estimate-only budgets for this endpoint (guaranteed mode cannot run on it); (c) authorize committing the evidence manifests (Q08); (d) A/B 001 OPEN/PROPOSED rows; (e) stop the rehearsal server: `pkill -f rehearsal_server.py`.
11. AUDIT-BASELINE / AUDIT-REASONER: the model-driven baseline arm and live ambiguous-input reasoning need `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` plus a model id (operator-run; command in ADR-0011).
12. AUDIT-REFAPP: no authorized third-party reference app named; a physical device is now attached (ADR-0013, listing only) but no package or operation is authorized. Operator: name the app (package, and whether destructive labels may be authorized) and attach or name the device.
10. WEB-TINYFISH — TinyFish needs an operator account; not evaluated live.
8. ~~LSP-VSCODE~~ — resolved: `PYTHONPATH=src .venv/bin/python ide/vscode/host/run_host.py` (real extension host). Remaining manual check: the webview panel's Run flow with a real provider.

## Phase summary

- Files changed (vs `950840c`): `src/agent_harness/{types,security(new),tools,kernel,state,execution,providers,ide,cli}.py`, `tests/{conftest,test_phase1}.py` (new; v0.2 tests untouched), `pyproject.toml` (0.3.0.dev0), docs (`CLAUDE.md`, `PROGRESS.md`, `CHANGELOG.md`, `README.md`, `docs/**`), `.github/workflows/ci.yml`.
- Verified behavior: see test log; every PASSED item maps to a named test in `pytest.txt`.
- Security review: `docs/security/threat-model.md` (residual risks listed). No secrets read; canaries are synthetic.
- Latency: measured, local, n=250 per sample set, warm; not end-to-end; no model/network.
- Unverified: live providers, real VS Code host, isolation, CI execution.
- Phase 4 amendment 2026-12-10 (ADR-0010): files `src/agent_harness/web.py` (new), `src/agent_harness/{tools,ide,cli}.py`, `ide/vscode/extension.js`, `pyproject.toml`, `uv.lock`, `tests/test_web.py`, `tests/test_web_live.py`, `tests/fixtures/web/{exa,parallel}.json` (new), `benchmarks/web_eval.py`, `docs/plan/IMPLEMENTATION_PLAN.md` (12.1a), ADR-0010. 195 passed / 9 live skipped; web live 3/3. Stopped after P4.1/P4.2 as directed.
- Sprint 2026-12-09 (ADR-0009): files `src/agent_harness/{index (rewritten),language (new),tools,ide,execution,providers,kernel,cli,capabilities}.py`, `ide/vscode/{language.js,language.test.js (new),extension.js,package.json}`, `tests/{test_index_sync,test_language,test_prompt_caching}.py` (new), `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/index_sync.py`, `uv.lock`. 141 passed / 6 live skipped; Node 4/4. Next: maintainer decisions above, real VS Code host run, live keys; then Phase 4 (bounded, per the image-handling requirements recorded in the sprint directive).
- Phase 3 (ADR-0008): capability registry + provisioning (`capabilities.py` extended in place; v0.2 catalog still loads), schema v4 provisioning journal, structured missing-dependency detection with one safe retry, wheel/npm/archive mechanisms, sandboxed offline installs, content-addressed cache with cross-process lock and manifest verification, lock-pypi/lock-npm/gc operator commands. 30 new tests; full suite 122 passed, 6 live skipped. Files: `src/agent_harness/{capabilities,tools,execution,state,types,kernel,ide}.py`, `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/dependencies.py`, `docs/{dependencies.md,decisions/ADR-0008-dependency-acquisition.md}`. Security: installs never get network (sandbox) or credentials, scripts disabled, archives filtered; trusted-local remains host-trust (orphaned installer after SIGKILL documented). Next: operator decisions above; then backlog P2.4/P2.5 or Phase 4 as directed (Phase 3 gaps DEPS-PROJECT needs Phase 4 egress policy).
- Session compaction foundation done offline (ADR-0007; 92 passed, 6 live skipped; `docs/evidence/compaction/`). Live validation blocked on keys. Context-window handling done (C01 partial; `docs/providers.md` § Context window). Next work item: Phase 2 slice 2 — P2.4 shared ignore/discovery + incremental watcher index (I01–I03), P2.6 token counting/compaction at action boundaries (C01–C02); P2.5 LSP after. Remaining Phase 1 gaps (multi-file patch manifest, zero-test detection, resource-key scheduler) tracked in the ledger.
