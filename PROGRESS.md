# Implementation progress and verification ledger

Format: `docs/design.md#phase-ledger-template`. Machine-readable ledger: `docs/requirement-ledger.json`. Evidence: `docs/evidence/phase1.json` (hashes in `SHA256SUMS`). Statuses are evidence-based; the model in every test is a scripted MOCK.

## Run / phase metadata

- Phase and work items: Phase 0 (P0.1 done; P0.2 partial; P0.3 done); Phase 1 slice (P1.1–P1.3, P1.5, P1.6 done for scope; P1.4 partial); **Phase 2 slice 1: P2.1–P2.3 (provider endpoints, model discovery, Chat Completions adapter, usage/token budget, error categories, live smoke tests) + cross-platform code paths; P2.6 compaction foundation (ADR-0007). P2.4 watcher index and P2.5 language intelligence implemented in the 2026-12-09 sprint (ADR-0009; offline-verified, partial — see sprint section).** **Phase 3 (P3.1–P3.3, P3.4 npm/native adapters): implemented and verified offline (ADR-0008); project dependency installation, system packages and real registries not done.**
- Repository: baseline content digest `306c81bd06182357b65bd1fa60b667ea4cb16d42fbbbc527a71da79086a587c7`; local git baseline commit `950840c` (unmodified v0.2). All Phase 0/1 changes are **uncommitted** in the working tree (`git diff 950840c`); the agent's commit attempt was denied by the session permission policy.
- Working tree / user changes: none found before work began (fresh import).
- Environment: Linux 7.0.0-44-generic x86_64, 4 CPUs, 15 GiB RAM; Python 3.12.16 (uv-managed `.venv`; system Python 3.14.4); Node v22.21.1; httpx 0.29.0, jsonschema 4.26.0, pytest 9.2.0, openai 2.54.0, anthropic 0.125.0 (installed, not pinned by lockfile); ripgrep not on subprocess PATH; Docker 29.10.0 daemon reachable; `bwrap` and `code` present but unused.
- Execution backend: `disabled` by default. **D02 decided: `sandbox` = bubblewrap + seccomp + systemd cgroup scope (ADR-0005)**, verified on this host (bubblewrap 0.11.1, systemd user session, AppArmor `bwrap-userns-restrict` profile). trusted-local used only in tests on synthetic tmp workspaces. No container started.
- Provider/model: no model IDs in the repo (ADR-0006). Endpoints/keys from environment only; model must be in the endpoint's `/models` list. No live API calls made: OPENAI_API_KEY and ANTHROPIC_API_KEY are not set in this environment (presence checked, values never read).
- Decisions: ADR-0001..0004 (`docs/design.md#decisions`). Pending: D02, D03, D10 (below).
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
| REQ-DEPS DPT01–DPT08 | dependency provisioning | PASSED | `tests/test_env.py` (30 tests incl. sandbox variants); `docs/evidence/phase3.json` |
| REQ-DEPS e2e crop | DEPS-E2E-CROP | PASSED | fixture crop wheel provisioned in sandbox; output validated by system Pillow 12.1.1 |
| REQ-DEPS real registry | DEPS-REAL-REGISTRY | BLOCKED | external package sources not authorized |
| REQ-DEPS project installs / system packages / attestations | DEPS-PROJECT, DEPS-SYSTEM, DEPS-ATTEST | NOT_STARTED | backlog |
| Remaining Phase 2–7 requirements | I, LSP, WEB, V, IDE, X, CAP, APP, PERF, BENCH | NOT_STARTED | v0.2 behavior preserved |

### Milestone 2026-12-14d: any number of reference apps per session (ADR-0017 section 9)

- **Device access.** One session can be given any number of apps (`--device-app` repeated). The agent names the app on
  each app-level device call and audits the apps one by one with `device_audit`, which writes `audit/<package>/`.
  `--audit` audits every granted app in turn.
- **PRD check.** `--mandatory-in-all` makes "mandatory = observed in every reference" a check.
- **Audit engine fixes, found live.**
  - A relaunch after a stuck ad recorded the splash and ended the audit at 32 of 400 steps.
  - Waits between Back presses on an ad now grow.
- **Removed.** The hardcoded two-app driver.
- **Skill.** `android-app-build` 2.1.0 needs re-approval.
- **Tests.** 328 passed / 18 skipped; ruff and mypy are clean.

### Milestone 2026-12-14c: model qualification (ADR-0017 §12)

LIVE_API, NVIDIA endpoint, `mistralai/mistral-large-4-1t-a52b`. Details: design.md ADR-0017 section 8.

- **Result:** 6 of 8 tasks pass their hidden protected checks: Q2 UX architecture, Q3 screenshot, Q5 multi-file, Q6
  toolchain, Q7 recovery, Q8 repair. Q1 (PRD-1 synthesis) and Q4 (native screen layout) fail.
- **Cost:** 4.13M tokens in the counted runs; 6.84M across all attempts, including failed and superseded ones.
- **Required settings:**
  - `reasoning_effort=low`: by default the model spent whole 8,192-token replies on reasoning;
  - a context target that fits the inputs: 24k cannot hold the ~85k-token audit, 96k can.
- **Harness fixes:**
  - per-request read timeout: the endpoint sends tool-call arguments in one chunk, so 90 s was too short;
  - argv guard narrowed after it refused valid `python -c` text;
  - empty-reply HTTP 400;
  - the PRD evidence-list message.
- **Tests:** 325 passed / 18 skipped; ruff and mypy (as CI runs them) are clean.
- **Ledger:** ADR17-QUALIFY PASSED (the qualification was run and recorded; the model is not qualified for Q1/Q4); 122
  PASSED; 0 demoted, 0 altered.

### Milestone 2026-12-14b: hardware, sandboxed Flutter build, design search (ADR-0017, second slice)

No live model inference, and nothing was generated by a model.

- **Device** (CPH2471, Android 12):
  - build → update → persistence passes through the harness's own install code (`update_persistence.py`);
  - the signing-mismatch report was wrong on hardware: the adb stderr was dropped, so it read as a network error, the
    3r detour's root cause. Fixed;
  - R1 fails the real 3/12 baseline (bar ~650 px above the system bar), after a parser fix for Android 12 insets;
  - your installed 3/12 build was left installed and unchanged (an update with the 3r key was refused).
- **DEPS-PROJECT:** the Flutter template builds offline inside the harness sandbox (`--sandbox-overlay` for the SDK and
  pub cache, read-only Gradle cache, lean JVM profile). 200 s cold, 35 s warm; repeatable, not bit-reproducible. Still
  open: acquiring packages that are not cached.
- **Skills:**
  - UI/UX Pro Max search runs through the sandbox, with results recorded; they lean web, and the skill filters them;
  - the trace shows the 3/12 run never ran the search and never loaded `app-design-review`;
  - `android-app-build` gained the Flutter build profile. It must be re-approved.
- **Tests:** 321 passed / 18 skipped, including the operator's added CLI gate test. ruff and mypy are clean.
- **Ledger:** 161 rows, 121 PASSED / 23 IN_PROGRESS / 6 BLOCKED / 4 NOT_STARTED / 7 SUPERSEDED; 0 demoted, 0 altered.

### Milestone 2026-12-14: execution control, install safety, approval gate, PRD pair (ADR-0017, in progress)

Decision record: `docs/design.md#adr-0017`. Evidence: `docs/evidence/adr0017.json`. **The product milestone is not reached:**
no prototype, approval record or production app exists yet, and nothing ran on a device or a live model in this slice.

- **Baseline:** pre-edit snapshot 310 passed / 18 skipped (transcribed; the raw file was lost on a session restart);
  after: **319 passed / 18 skipped**; ruff and mypy (CI flags) clean. No stray processes. The 3/12 build, its screenshots,
  the 3r workspace and run database are archived read-only at `~/agent-harness-runs/regression-baseline-bible-v2-3of12/`.
- **Execution control:**
  - the objective's token, time, request and repair budgets are checked before every request;
  - the reservation is capped by the objective's remainder (estimated, labelled);
  - no message resets them;
  - `--context-target`; `--objective-scope` (only in-scope changes are progress);
  - `--deny-command`, tested on the real 3r emulator/adb argvs.
- **Install:** a signature mismatch is refused, never uninstalled (reverses ADR-0016 §3c). `device_clean_install` exists
  only with `--device-clean-install` and every call waits for approval. Stable-keystore rule in `android-app-build` v2.0.0.
- **Approval gate:**
  - `--objective-gate` stops the prototype stage as `awaiting_approval`, with digests of PRD-1/PRD-2/prototype/screenshots;
  - `--resume RUN --design approve|reject|revise --note` is the only way through;
  - approved artifacts changed in production stop the run.
- **PRD pair:** `python -m agent_harness.prd PRD-1.md PRD-2.md --evidence …` validates decisions, mappings, states and
  reachability.
- **Regressions:** `docs/evaluation/adr0017/regressions_bible.py` R1 (navigation in the safe bottom region) and R2
  (update keeps data; `--previous` catches keystore drift); the frozen v2 check is unchanged.
- **Flutter:** an offline debug build (no network namespace) of the template app works from local caches in 51 s.
  DEPS-PROJECT is narrowed, not closed.
- **Measured:** the archived runs sent a median of 78k / 55k input tokens per request; 56-72 % of input tokens were
  above a 24k working set.
- **Ledger:** 159 rows, computed 118 PASSED / 23 IN_PROGRESS / 7 BLOCKED / 4 NOT_STARTED / 7 SUPERSEDED (Phase-1
  placeholders); 0 demoted, 0 altered. Stale "no keys / no device / CI never ran / lint blocked" rows reconciled.
- **Next, needing the operator:**
  - re-approve the two edited skills;
  - attach and unlock the CPH2471;
  - authorize a token budget for model qualification and the regression run;
  - decide at the prototype gate.

### Housekeeping 2026-12-12: file consolidation (558 → 145 files)
Nothing the agent runs changed except `ledger.py` (below). Every merge was checked line by line against its sources.
- **Docs (39 Markdown files outside skills and evidence → 5: four documents plus the frozen v2 task):** `README.md` now holds the CLI guide (`#cli`, `#providers`, `#dependencies`);
  `PROGRESS.md` holds the changelog (`#changelog`) and the gap ledger (`#gap-ledger`); `docs/design.md` holds the plan
  (`#plan`), the threat model (`#threat-model`) and all ADRs (`#adr-NNNN`); `docs/evaluation/FREEZE.md` holds every freeze
  record, the notes-app task text (embedded verbatim, hash re-checked) and the A/B preregistration (verbatim). Left as
  files because they are frozen and pinned by hash: `docs/evaluation/adr0015/acceptance.py`, and in `adr0016/` the
  v2 check, `TASK-bible-v2.md` and `PRD-bible-v2.md` (the reference PRD, moved from the M6 inputs; hash unchanged).
- **Tests (25 test modules plus a fixture module → 7 topic modules):** `test_core`, `test_providers`, `test_index`, `test_env`, `test_device`,
  `test_web`, `test_cli`. Module-wide marks became per-test marks; ten colliding helpers were renamed. The collected
  test names are identical before and after, except `test_ranking_eval_metrics`, which tested a removed benchmark.
  The VS Code extension-host runner became an opt-in test (`AGENT_HARNESS_VSCODE_HOST=1`; run once here, passed).
  The two Node test files became `ide/vscode/test.js`. The seven recorded hierarchies became one fixture file.
- **Scripts:** `benchmarks/` is gone. The live-run driver moved to `tests/live_cli.py`; the other 18 one-off benchmark
  scripts were removed with `ranking_queries.json` and a third-party LICENSE (their results are in the evidence bundles; `path@ecc712f` names a file whose last committed
  version is in git commit `ecc712f`; uncommitted edits are only in the archives below). The Windows import check
  (never committed) became the CI test `test_every_module_imports_without_posix_only_modules`. The superseded v1 Bible
  evaluator was removed; v2 keeps its criteria. The three identical skill LICENSE files became `skills/LICENSE`
  (skills re-approved in the global, `bible-v2-state-3` and `bible-audit7-state` catalogs).
- **Evidence (341 files → 68):** the 288 text files became one bundle per milestone, `docs/evidence/<milestone>.json`,
  keyed by original path with each file's SHA-256 (all checked against the old `SHA256SUMS` before deletion). The 53
  screenshots and APKs stay as files; `docs/evidence/SHA256SUMS` covers them and the bundles. Raw transcripts,
  `results.json` copies of `summary.json`, and byte-identical PRD/input copies were dropped (listed in each bundle under
  `removed_duplicates`); the live driver no longer writes the first two.
- **`ledger.py`:** a citation `bundle.json#member` must exist in the bundle and match its recorded digest, and a
  `SHA256SUMS` above a file (paths relative to it) is checked like one beside it. New test
  `test_q08_bundled_and_nested_evidence_is_checked`. Four rows that were PASSED with no evidence now cite
  `docs/evidence/adr0016.json#regression-2026-12-12/`. Ledger check: 108 PASSED, 0 demoted, 0 altered.
- **Archives:** `~/agent-harness-archive/agent-harness-v0.2-before-consolidation-2026-12-12.tar.gz` (before the first
  pass) and `…-before-consolidation-2-2026-12-12.tar.gz` (before this one).

### Milestone 2026-12-11: interactive CLI, physical-device audit, browser worker, app-run freeze (ADR-0015)

Decision record: `docs/design.md#adr-0015`. Evidence: `docs/evidence/adr0015.json`.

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

**Frozen before generation.** `docs/evaluation/FREEZE.md#notes-app` holds the task, the protected acceptance check (A1–A11, dry-run validated on the fixture), the settings and the budget.

**Pending live (operator key file not yet present).**
- `benchmarks/cli_live_session.py@ecc712f`: live CLI scenarios 1–10.
- `benchmarks/app_dev_live.py@ecc712f`: natural-language audit → PRD → app build → approval-gated install → device checks → independent acceptance.

**Still BLOCKED.**
- Independent design review (no reviewers).
- P0.2-LINT (ruff denied again by the permission policy).
- Native OpenAI/Anthropic live qualification (no keys).

**Next action.** When the key file exists, run the two live drivers (commands in the gap ledger), then update the ledgers with `ledger_update.py` and the evidence sums.

### Milestone 2026-12-10d: live qualification (blocked) and execution-prerequisite slices (ADR-0014)

- **Live (after the operator supplied a key):** all 8 tests of `tests/test_providers.py` passed against the real endpoint (32 inference requests, 71,899 tokens, 0 retries, 0 overshoot), after two fixes driven by measurements: coding-test cap 14,000→24,000 and file-tool line arrays (`--line-arguments`; the endpoint cut multi-line string tool arguments at the first newline). First-request input estimate under-counts by ~40 %. Evidence `docs/evidence/adr0014.json#live/`. The key was pasted in chat: rotate it.
- **Slices (DETERMINISTIC, tests/test_providers.py, 11):** T01 `apply_patch` transaction; Q03 per-batch digest check + read-only verification inputs in the sandbox; Q07 durable approval stop (`--approve-tool`, `--resume ID --approve|--deny`); K07 `--strict-tokens guaranteed` + per-request estimate/usage records + unknown-usage counting; Q08 manifest ownership in the ledger verdict.
- **Other:** Impeccable package now carries the upstream MIT licence (digest `tree:6896c549…42e0`); A/B 001 pre-registration completed as a draft (not registered).
- **Baseline:** 242 passed, 9 skipped; Node 4/4. **Final:** 254 passed, 17 skipped (live tests: run separately, see §1a), exit 0; Node 4/4.
- **Next action:** blocker 15.

### Milestone 2026-12-10c: selected compatible endpoint, image cap, strict token reservation, skill packages (ADR-0013)

- **Scope:** operator decisions of 2026-12-10 (model `thinkingmachines/inkling-2-small`, `openai` adapter, `openai-chat`, `https://integrate.api.nvidia.com/v1`; skill candidates; physical-device preference). Offline work only: no request was sent to the endpoint, nothing was approved into the skill catalog, nothing was run on the attached device.
- **Baseline reproduced:** 235 passed, 9 skipped; **Final:** 242 passed, 9 skipped (live); Node 4/4 (`docs/evidence/adr0013.json`).
- **Added:** `--max-images`, `--reasoning-effort`, `--strict-tokens`, `token_breakdown`, `budget_overshoot`; `tests/test_providers.py` (7, real SDK over a mock transport enforcing the documented 422 image rule); `benchmarks/impeccable_native_package.py@ecc712f`; `docs/evaluation/FREEZE.md#skill-ab-001` (draft).
- **Not claimed:** live behaviour of the endpoint, strict input bounds on Chat Completions (estimate basis), model listing availability, any UI quality or generation result.
- **Next action:** operator items in blocker 14.

### Milestone 2026-12-10b: protected verification, skills, audit reliability, build readiness (ADR-0012)

- **Baseline reproduced:** 210 passed, 9 skipped (live); Node 4/4.
- **Final:** 235 passed, 9 skipped (live); Node 4/4 (`docs/evidence/adr0012.json#pytest.txt`).
- **Cumulative gaps:** `PROGRESS.md#gap-ledger`.

| Item | Status | Evidence |
|---|---|---|
| Q01–Q06, Q08 (zero tests, skips, tampering incl. protected paths/dirs, baseline classification, provenance, counts, evidence-computed release status) | PASSED | `tests/test_core.py` (real pytest); `ledger-check.json` |
| Q07 approval half | IN_PROGRESS | needs P5.3 approvals |
| P6.1 X01/X02 skills (Agent Skills format, digest approval, progressive load, scoped resources, no escalation, resume policy) | PASSED (offline) | `tests/test_env.py`; `skills-eval.json` (frontend-design and ui-ux-pro-max compatible; impeccable needs a binary download, so not approvable as-is) |
| Skill approval | BLOCKED (operator) | no skill in the operator catalog |
| ADR-0011 L4 (settings persistence) | PASSED (live) | reproduced missing before; 3/3 after |
| Scrolling, occlusion, semantic input, duplicate suppression, resume identity, budgets | PASSED (live and offline) | `before-extended-audit-eval.json` vs `after-audit-eval.json` (all 26 ground-truth items 3/3) |
| device_install (approval-gated) | PASSED | live + aapt2 mismatch test |
| Known-good project build/lint/install/launch/screenshot/audit through the harness (scripted model) | PASSED | `build-readiness.json`. Pre-existing project, not generation. |
| Project dependency installs (DEPS-PROJECT) | BLOCKED | not exercised: the project has no third-party dependencies |

**Files:**

- **New source:** `src/agent_harness/{verify,skills,ledger}.py`.
- **Changed source:** `src/agent_harness/{kernel,tools,device,audit,prd,ide,cli}.py`.
- **New tests:** `tests/{test_verification,test_skills}.py`; changed `tests/test_device.py`.
- **Fixture:** HelpActivity added, `build.sh` (PATH, `LINT=1`), `ground_truth.json` extended.
- **Benchmarks:** new `benchmarks/{skills_eval,build_readiness}.py`; changed `benchmarks/audit_eval.py@ecc712f`.
- **Docs:** ADR-0012 and `PROGRESS.md#gap-ledger` (new); `PROGRESS.md#changelog`, `docs/design.md#threat-model` and the ledger updated.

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
| Device lease, ownership, stale screen/element/target checks, bounded recovery, cancellation | PASSED (live and offline) | `device-tools-live.json`; `tests/test_device.py` |
| Tools `device_*` in the registry behind an operator grant in the resume policy | PASSED | tests; live tool check |
| Autonomous exploration on the fixture (3 runs) | PASSED (live) | `audit-eval.json`: 6/6 screens, 14/14 transitions, 2/2 rules, 1/1 exceptional, 3/4 lifecycle, no denied actions executed |
| Persisted evidence → validated structured PRD, through the harness CLI | PASSED (live) | `cli-audit.json`; `PRD-notes-fixture.md` |
| Model reasoning for ambiguous input | IMPLEMENTED; simulated only | live blocked: no model keys |
| Model-driven baseline comparison | BLOCKED | no model keys; operator command in ADR-0011 |
| Third-party reference app / physical device | BLOCKED | none authorized or attached |
| Full suite | 210 passed, 9 skipped (live) | `docs/evidence/phase4-device.json#pytest.txt` |

**Files:**

- **New source:** `src/agent_harness/{device,audit,prd}.py`.
- **Changed source:** `src/agent_harness/{state,tools,ide,cli}.py`.
- **New tests and fixtures:** `tests/test_device.py`; `tests/fixtures/android/{notes/*,hierarchies/*.json}`.
- **New benchmarks:** `benchmarks/{device_backends,audit_eval,device_tools_live}.py`.
- **Docs:** ADR-0011 (new); updated `docs/design.md#plan` (order note), `PROGRESS.md#changelog` and `docs/design.md#threat-model`.

### Phase 4 amendment 2026-12-10: production web intelligence, P4.1 + P4.2 (ADR-0010)

| Item | Status | Evidence (`docs/evidence/phase4-web.json`) |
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

| Item | Status | Evidence (`docs/evidence/phase2-sync.json`) |
|---|---|---|
| Lockfile for provider SDKs | implemented, verified (`uv lock --check`) | `uv.lock` |
| Catalog origin allowlist + redirect restriction | offline-verified | `test_redirects_followed_only_within_approved_origins_…` |
| P2.4 query path without tree enumeration, inotify, coalesced queue, agent-edit notification | offline-verified (Linux) | `test_index.py` (10), bench |
| P2.4 .gitignore + operator exclusions | offline-verified, checked against `git check-ignore` | `test_gitignore_semantics_match_git_check_ignore` |
| P2.4 reconciliation (restart, overflow, ignore change), transactions, freshness | offline-verified | `test_index.py` |
| P2.4 dependency records (Python AST, JS/TS lexical) | offline-verified; JS/TS lexical only | `test_dependency_records_…` |
| P2.4 macOS/Windows (poll mode / VS Code file events) | partial: written, not executed | — |
| P2.4 I06 ranking evaluation | not started | — |
| P2.5 headless LSP client (one configurable server) | offline-verified with the real Dart language server, trusted-local and sandbox | `test_index.py` |
| P2.5 AST/lexical fallback, versions, stale-position and unsaved-buffer guards | offline-verified | `test_index.py` |
| P2.5 VS Code providers via bridge | partial: protocol test + mock-VS Code translation tests; **no real extension host run** | `node.txt`, `test_service_routes_…` |
| Prompt caching (official endpoints only) | implemented; request shapes verified with real SDKs over mock HTTP; hit rate not measured | `test_providers.py` |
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
| Real VS Code extension host (LSP-VSCODE) | PASSED (VS Code 1.144.1, Xvfb, built-in TypeScript providers; agent run with MOCK scripted model through the real service). Webview and modal dialog not driven | `docs/evidence/phase2-sync.json#vscode-host.json` |
| I02: edit during scan, git checkout, permission change and restore | PASSED (Linux). Fixed: an unreadable directory broke every sync | `test_index.py` |
| I04: JS/TS parser (Tree-sitter) | PASSED | `test_js_ts_symbols_come_from_a_parser_not_line_patterns` |
| Global git excludes file | PASSED (checked against `git check-ignore`) | `test_global_git_excludes_file_matches_git_check_ignore` |
| I06 ranking evaluation | PASSED: BM25 MRR 0.944 vs rg-only 0.499 (40 self-annotated queries) | `docs/evidence/phase2-ranking.json#ranking-eval.json`, ADR-0009 |
| DEPS-ATTEST: npm signatures + PEP 740 | PASSED (offline tests and real registries) | `test_env.py`, `docs/evidence/phase3-registry.json` |
| DEPS-REAL-REGISTRY | PASSED: PyPI sampleproject + npm semver provisioned in the sandbox | `docs/evidence/phase3-registry.json#provision-sandbox.json` |
| DEPS-PROJECT | BLOCKED by decision (Phase 4 egress) | — |
| Live providers (M07) | BLOCKED: operator-run | blocker 4 |
| macOS/Windows | PASSED on CI. Run 48305849304 (private repo `krish-dabhi45/agent-harness`, branch `phase2-3-gaps`): ubuntu 147 passed / 10 skipped; macOS 121 / 36; Windows 116 / 41; Node 4/4 on each; Python 3.12 and 3.13. Skips are platform-gated: the sandbox is Linux x86_64 only, inotify is Linux only, and some fixtures need POSIX shell/pgrep. Also skipped everywhere: the Dart SDK, the Pillow validator and live tests. | GitHub Actions |
| CI-found fixes | Throwaway HOME for trusted-local installs/tools (the cache root was HOME). Windows: POSIX import resolution; rooted `/x` paths rejected as documents/notifications; UTF-8 reads of source, `.gitignore`, LSP lines, capability JSON. | commits after `d3b8a91` |

### Phase 2 prerequisite audit (2026-12-09, before Phase 3)

| Item | Audit | Evidence (`docs/evidence/phase3.json#pytest.txt`) |
|---|---|---|
| P2.1 SDK pinning, profiles, streaming, continuation | PARTIAL | adapters/continuation pass over mock HTTP (test_providers.py, test_core.py); no lockfile; no live run |
| P2.2 retries, usage, credentials | VERIFIED (offline) | test_token_budget_…, test_provider_errors_are_categorized_…, test_endpoint_configuration_rules |
| P2.3 live provider smoke | BLOCKED | 6 live tests skipped: no keys |
| P2.4 discovery/ignore, watcher, FTS/AST/edges (repository synchronization) | NOT_IMPLEMENTED | only v0.2 CodeIndex (full walk per query, Python AST only) |
| P2.5 LSP | NOT_IMPLEMENTED | no LSP client |
| P2.6 token budgets, compaction, caching | PARTIAL | budgets, compaction, artifact recovery verified offline; prompt caching not implemented; no live run |

Phase 2 is therefore **not complete**. P2.4/P2.5, prompt caching, the lockfile and live validation stay in the backlog; Phase 3 proceeded on the maintainer's explicit directive.

## Test execution log

| Check | Command | Exit | Result | Evidence |
|---|---|---:|---|---|
| ADR-0018 baseline (clean 11f7fae) | `.venv/bin/python -m pytest -q -p no:cacheprovider` | 0 | 329 passed, 18 skipped | `docs/evidence/adr0018.json#pytest-baseline.txt` |
| ADR-0018 after (×3) | same | 0 | 333 passed, 18 skipped (pre-existing web.py thread race warned in 3 of 6 runs; guarded) | `adr0018.json#pytest-after.txt` |
| ADR-0018 lint | `ruff check src tests`; `mypy src/agent_harness --ignore-missing-imports` | 0 | clean | `adr0018.json#lint.txt` |
| ADR-0018 ledger | `python -m agent_harness.ledger .` | 1 | 129 PASSED, 0 demoted, 0 altered; engineering preview | this file |
| BASELINE (before changes) | `PYTHONPATH=src python -m pytest -q` | 1 | 15 passed, 1 failed (`test_real_edit_and_verify`) | this file |
| Baseline after fix (×5) | same | 0 | 16 passed each | this file |
| Full suite | `PYTHONPATH=src python -m pytest -v -p no:cacheprovider` | 0 | 54 passed in 31.82 s (incl. 14 sandbox adversarial) | `docs/evidence/phase1.json#pytest.txt` |
| Sandbox probe | `agent-harness --probe --execution sandbox --workspace <repo>` | 0 | verified_isolation=true, 8/8 checks, MemoryMax 2 GiB, MemorySwapMax 0, TasksMax 512 | `probe-sandbox.json` |
| Node bridge | `node --test ide/vscode/test.js` | 0 | 1 passed | `node.txt` |
| ADR-0013 baseline | `.venv/bin/python -m pytest -q -p no:cacheprovider` | 0 | 235 passed, 9 skipped | `docs/evidence/adr0013.json#baseline-pytest.txt` |
| ADR-0013 final | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 242 passed, 9 skipped (6 live provider, 3 live web) | `docs/evidence/adr0013.json#pytest.txt` |
| ADR-0013 Node | `PATH=.venv/bin:$PATH PYTHONPATH=src node --test ide/vscode/test.js` | 0 | 4/4 (a first run without the venv on PATH failed: `spawn python ENOENT`) | `docs/evidence/adr0013.json#node.txt` |
| ADR-0013 image-cap mutation | new image test with `max_images` removed | 1 | run failed with HTTP 422 from the mock (test fails as intended) | this file |
| ADR-0013 Impeccable package ×2 | `PYTHONPATH=src .venv/bin/python benchmarks/impeccable_native_package.py@ecc712f <clone> <out>` | 0 | same digest `tree:9667d37d…1eb222b` both builds | `impeccable-native-package.json` |
| ADR-0013 ledger | `.venv/bin/python -m agent_harness.ledger .` | 0 | 119 entries: 84 PASSED, 15 IN_PROGRESS, 12 BLOCKED, 8 NOT_STARTED; 0 demoted, 0 altered | `ledger-check.json` |
| ADR-0014 baseline | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 242 passed, 9 skipped | `docs/evidence/adr0014.json#baseline-pytest.txt` |
| ADR-0014 CLI discovery | `OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1 … agent_harness.cli --list-models --provider openai` | 2 | refused: OPENAI_API_KEY not configured (no request) | `cli-list-models.txt` |
| ADR-0014 listing probe | `curl https://integrate.api.nvidia.com/v1/models` (unauthenticated) | 0 | HTTP 200, 33 models, exact id listed | `models-probe.json` |
| ADR-0014 live suite | `pytest -m live tests/test_providers.py` | 0 | 8 skipped (BLOCKED: live disabled, no key) | `live-blocked.txt` |
| ADR-0014 rehearsal | live suite against `rehearsal_server.py` on 127.0.0.1 | 0 | 8 passed (MOCK_PROVIDER; after fixing 3 suite defects) | `rehearsal-mock-provider.jsonl` |
| ADR-0014 Impeccable package ×2 | `benchmarks/impeccable_native_package.py@ecc712f` | 0 | same digest `tree:6896c549…42e0` | `impeccable-native-package.json` |
| ADR-0014 build readiness | `AGENT_HARNESS_FIXTURE_PROVIDER=1 PYTHONPATH=src .venv/bin/python benchmarks/build_readiness.py@ecc712f emulator-5584` | 0 | checks_passed (exit status only); screens 7/7, transitions 100 %, all ground-truth items | `build-readiness.json` |
| ADR-0014 final | `.venv/bin/python -m pytest -q -p no:cacheprovider -rs` | 0 | 254 passed, 17 skipped (all live; live suite run separately: 8/8 LIVE_API) | `pytest.txt` |
| ADR-0014 Node | `PATH=.venv/bin:$PATH PYTHONPATH=src node --test ide/vscode/test.js` | 0 | 4/4 | `node.txt` |
| Dispatch bench | `PYTHONPATH=src python benchmarks/local_dispatch.py@ecc712f` | 0 | read p50 0.313/p95 0.358 ms; 4-read p50 1.326/p95 1.541 ms (n=250) | `bench-dispatch.json` |
| Baseline dispatch (HEAD copy, same host, ×3) | same on `git archive HEAD` | 0 | read p50 0.274–0.286; 4-read p50 1.162–1.219, p95 1.311–1.402 | this file |
| Index bench | `PYTHONPATH=src python benchmarks/index_refresh.py@ecc712f` | 0 | unchanged (index code not modified) | `bench-index.json` |
| Docker probe | `agent-harness --probe --execution docker --docker-image python:3.12-slim …` | 0 | available=false (image absent), verified_isolation=false | `probe-docker.json` |
| Phase 2 full suite | `PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 65 passed, 6 skipped (live, disabled) | `docs/evidence/phase2.json#pytest.txt` |
| D10 A/B | `PYTHONPATH=src:/tmp/ab python benchmarks/ab_read_dispatch.py@ecc712f 5000` ×3 | 0 | p50 +5.9..+6.8 %, p95 +4.7..+6.0 % | `docs/evidence/phase2.json#d10-ab-read-dispatch.jsonl` |
| Model list without key | `agent-harness --list-models --provider openai` | 2 | exact OPENAI_API_KEY blocker | `docs/evidence/phase2.json#list-models-no-key.txt` |
| Phase 3 full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 122 passed, 6 skipped (live) in 131 s | `docs/evidence/phase3.json#pytest.txt` |
| Phase 3 Node bridge | `PATH=.venv/bin:$PATH node --test ide/vscode/test.js` | 0 | 1 passed (exit 1 without a `python` on PATH: spawn ENOENT) | `docs/evidence/phase3.json#node.txt` |
| Dependency bench | `PYTHONPATH=src python benchmarks/dependencies.py@ecc712f docs/evidence/phase3.json` | 0 | see ADR-0008 table; crop validated (16x12, pixels match) | `bench-dependencies.json`, `crop-task-*.png` |
| D10 A/B (Phase 3) | `PYTHONPATH=src:<v0.2 copy> python benchmarks/ab_read_dispatch.py@ecc712f 5000` ×5 | 0 | p50 +10.3..+10.9 %, p95 +8.5..+9.8 % (before fix: +22..+25 %) | `d10-ab-read-dispatch.jsonl`, `d10-ab-before-fix.jsonl` |
| Lockfile | `uv lock`; `uv lock --check` | 0; 0 | 30 packages resolved; lock current | `uv.lock` |
| Sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -v -rs -p no:cacheprovider` | 0 | 141 passed, 6 skipped (live) in 132 s | `docs/evidence/phase2-sync.json#pytest.txt` |
| Phase 4 web full suite | same | 0 | 195 passed, 9 skipped (6 provider live, 3 web live) in 141 s | `docs/evidence/phase4-web.json#pytest.txt` |
| Phase 4 web live smoke | `AGENT_HARNESS_LIVE_WEB=1 PYTHONPATH=src python -m pytest tests/test_web.py -v -s` | 0 | 3 passed (anonymous Exa, Parallel, auto + direct) | `live-smoke.txt` |
| ADR-0012 baseline | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -q -rs -p no:cacheprovider` | 0 | 210 passed, 9 skipped (reproduced) | — |
| ADR-0012 full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 235 passed, 9 skipped (live) in 150 s | `docs/evidence/adr0012.json#pytest.txt` |
| ADR-0012 before/after audits | `PYTHONPATH=<frozen src or src> .venv/bin/python benchmarks/audit_eval.py@ecc712f emulator-5584 <notes.apk> --runs N` | 0 | before: PRD invalid, 9 ground-truth items missed; after: 26/26 ×3 | `before-*.json`, `after-audit-eval.json` |
| Build readiness | `AGENT_HARNESS_FIXTURE_PROVIDER=1 PYTHONPATH=src .venv/bin/python benchmarks/build_readiness.py@ecc712f emulator-5584` | 0 | checks_passed (first attempt failed: java not on sandbox PATH; fixed in build.sh) | `build-readiness.json` |
| Skills compatibility | `PYTHONPATH=src .venv/bin/python benchmarks/skills_eval.py@ecc712f <name>=<dir>@<repo> …` | 0 | 3 spec-valid; impeccable needs a binary download | `skills-eval.json` |
| Ledger finalizer | `PYTHONPATH=src .venv/bin/python -m agent_harness.ledger .` | 0 | 79 PASSED, 0 demoted, 0 altered; engineering preview | `ledger-check.json` |
| Phase 4 device sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 210 passed, 9 skipped (live) in 144 s | `docs/evidence/phase4-device.json#pytest.txt` |
| Device backends | `PYTHONPATH=src .venv/bin/python benchmarks/device_backends.py@ecc712f emulator-5584 <mobile-mcp lib/index.js> nutri-audit` | 0 | see ADR-0011 | `backends.json` |
| Audit evaluation | `PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py@ecc712f emulator-5584 <notes.apk> --runs 3` | 0 | 3/3 explorer runs completed; baseline blocked | `audit-eval.json` |
| CLI audit | `PYTHONPATH=src .venv/bin/python -m agent_harness.cli --workspace <ws> --state-dir <dir> --audit --device emulator-5584 --device-app dev.harness.notes --device-allow '^Delete$'` | 0 | completed, PRD valid, 134 s | `cli-audit.json` |
| Device tools live | `PYTHONPATH=src .venv/bin/python benchmarks/device_tools_live.py@ecc712f emulator-5584` | 0 | 7/7 checks | `device-tools-live.json` |
| Web evaluation | `PYTHONPATH=src python benchmarks/web_eval.py@ecc712f` | 0 | see ADR-0010 table | `eval.json` |
| Node (web sprint) | `PATH=.venv/bin:$PATH node --test ide/vscode/test.js` | 0 | 4 passed | `node.txt` |
| Sprint Node tests | `PATH=.venv/bin:$PATH node --test ide/vscode/test.js` | 0 | 4 passed (language.test.js uses a mock VS Code API) | `docs/evidence/phase2-sync.json#node.txt` |
| Index sync bench | `PYTHONPATH=src:<v0.2 copy> python benchmarks/index_sync.py@ecc712f` | 0 | 10,000 files: warm query p50 0.83 ms (v0.2 1,422 ms), external edit visible p50 1.9 ms, burst 0.61 s | `bench-index-sync.json` |
| D10 A/B (sprint) | `ab_read_dispatch.py 5000` ×8 | 0 | p50 median +10.3 %; p95 median +9.05 %, range +1.9..+13.4 % | `d10-ab-read-dispatch.jsonl` |
| Gap sprint full suite | `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m pytest -v -rs -p no:cacheprovider` | 0 | 150 passed, 6 skipped (live) in 134 s | `docs/evidence/phase2-sync.json#pytest-gaps.txt` |
| Gap sprint Node tests | `PATH=$PWD/.venv/bin:$PATH node --test ide/vscode/test.js` | 0 | 4 passed (a relative PATH entry fails: the bridge spawns from another cwd) | — |
| Real VS Code host | `PYTHONPATH=src .venv/bin/python tests/test_index.py::test_real_vscode_extension_host_uses_vscode_language_providers docs/evidence/phase2-sync.json#vscode-host.json` | 0 | ok, VS Code 1.144.1 | `vscode-host.json` |
| I06 ranking | `RG=<VS Code bundled rg> PYTHONPATH=src .venv/bin/python benchmarks/ranking_eval.py@ecc712f docs/evidence/phase2-ranking.json#ranking-eval.json` | 0 | see ADR-0009 table | `ranking-eval.json` |
| Real registry lock | `python -m agent_harness.capabilities lock-pypi --registry https://pypi.org/simple --executable sample 'sampleproject==4.0.0'`; `lock-npm --registry https://registry.npmjs.org --executable semver 'semver@7.6.3'` | 0; 0 | PEP 740 verified (pypa/sampleproject, release.yml); npm signature verified | `docs/evidence/phase3-registry.json#lock-*.json` |
| Real registry provisioning | `PYTHONPATH=src .venv/bin/python benchmarks/registry_provision.py@ecc712f docs/evidence/phase3-registry.json` | 0 | both ok in sandbox; cache reuse ok | `provision-sandbox.json` |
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
| ADR-0016 | Agent stops early, loops, overclaims completion; generic UI | accepted (in progress): kernel-owned retries; pre-dispatch refusal of repeated read-only calls (`REPEATED`, ok=false); cycle/stagnation strikes with failed-strategy records; objective budgets that messages cannot replenish and unknown usage cannot satisfy; "model finished, unverified" instead of "done"; acceptance classification and sanitized repair loop; frozen evaluator v2 (B1-B11, U1); browser DNS pinning | M6 not met: attempt 3 app scored 3/12 on the frozen evaluator; its repair round ended `budget_exhausted` (17.8M tokens) before the model finished, so acceptance was not re-run (`docs/evidence/adr0016.json#m6/bible-v2-build-3/ATTEMPT-3.md`); M2/M3/M5/M7 open (see ADR-0016 §6) |

## Blocker records

1. ~~P0.2-LOCK~~ resolved (`uv.lock`). P0.2-LINT — `uv lock` and `uvx ruff check` were denied by the development session permission policy. No alternative attempted (would circumvent the denial). Operator input: run `uv lock` and `uvx ruff check --select F,B src tests` yourself, or allow these commands. Independent work continued.
2. ~~REQ-EXEC / D02~~ — resolved by ADR-0005. Remaining: network allowlist proxy (Phase 4), aarch64/macOS backends.
3. ~~REQ-PERF / D10~~ — resolved (ADR-0006).
4. M07 live — operator-run (decision 2026-12-09). In your own terminal: export `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (+ optional base URLs). Pick model IDs from `PYTHONPATH=src .venv/bin/python -m agent_harness.cli --list-models --provider openai` (and `anthropic`), then export `AGENT_HARNESS_LIVE_OPENAI_MODEL` / `AGENT_HARNESS_LIVE_ANTHROPIC_MODEL`. Run `AGENT_HARNESS_LIVE=1 PYTHONPATH=src .venv/bin/python -m pytest -m live -rs -s tests/test_providers.py` and record the summary here.
5. ~~macOS/Windows execution~~ — CI matrix green (run 48305849304). Remaining: the macOS Seatbelt sandbox still needs design + a Mac; on macOS/Windows the index runs in poll mode. Formerly: no host here. Operator: a remote with Actions (matrix ready) or local runs on a Mac and a Windows PC. macOS Seatbelt sandbox needs a Mac to verify before it can be enabled.
6. ~~DEPS-REAL-REGISTRY authorization~~ — origins approved 2026-12-09; no real package provisioned (not needed). Formerly: external package sources not authorized. Operator: approve (or not) `https://pypi.org/simple` + `https://files.pythonhosted.org` and `https://registry.npmjs.org` as origins; then `python -m agent_harness.capabilities lock-pypi …`, review, set `approved`/`policy.online` in the catalog.
7. REQ-PERF — p50 accepted provisionally. p95 median +9.05 % but 2 of 8 runs above 10 %: maintainer to state whether the rule applies to the median of runs.
9. WEB-AGENT-EVAL — research-driven agent evaluation needs live model keys (same as item 4).
13. ADR-0012 gate for the next increment: live model keys + model ids (M07), physical device or authorized reference app, approved package origins and command egress for project dependencies (DEPS-PROJECT, P1.6), operator skill approval, pre-registered design A/B protocol (BENCH01/03/04). See `PROGRESS.md#gap-ledger`.
14. ADR-0013 operator items: (a) configure credentials locally and authorize endpoint use and a budget, then `--list-models` (is the exact id listed? `/v1/models` is undocumented) and `tests/test_providers.py`; (b) confirm the total-run token budget (131,072 proposed); (c) review and approve skill directories (`python -m agent_harness.skills approve <dir>`; Impeccable: build with `benchmarks/impeccable_native_package.py@ecc712f`, MIT text of ehmo's platform-design-skills still to obtain); (d) fill the open items of `docs/evaluation/FREEZE.md#skill-ab-001`; (e) name the target package and permitted operations for the attached physical device (model CPH2471).
15. ADR-0014 operator items: (a) rotate the NVIDIA key pasted in chat (live suite already run and passed); (b) accept or reject estimate-only budgets for this endpoint (guaranteed mode cannot run on it); (c) authorize committing the evidence manifests (Q08); (d) A/B 001 OPEN/PROPOSED rows; (e) stop the rehearsal server: `pkill -f rehearsal_server.py`.
11. AUDIT-BASELINE / AUDIT-REASONER: the model-driven baseline arm and live ambiguous-input reasoning need `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` plus a model id (operator-run; command in ADR-0011).
12. AUDIT-REFAPP: no authorized third-party reference app named; a physical device is now attached (ADR-0013, listing only) but no package or operation is authorized. Operator: name the app (package, and whether destructive labels may be authorized) and attach or name the device.
10. WEB-TINYFISH — TinyFish needs an operator account; not evaluated live.
8. ~~LSP-VSCODE~~ — resolved: `PYTHONPATH=src .venv/bin/python tests/test_index.py::test_real_vscode_extension_host_uses_vscode_language_providers` (real extension host). Remaining manual check: the webview panel's Run flow with a real provider.

## Phase summary

- ADR-0016 (2026-12-11): files `src/agent_harness/{reliability,objective,design}.py` (new), `src/agent_harness/{kernel,tools,types,chat,cli,ide,device,audit,prd,providers,index,web,browser}.py`, `skills/{android-app-build,app-design-review,app-audit}` (new), `benchmarks/{cli_script,app_dev_live,windows_import_check}.py`, `docs/evaluation/adr0016/` (TASK-bible-v2, acceptance_bible_v2, FREEZE-bible-v2), `docs/evaluation/adr0015/{acceptance_bible.py,FREEZE-bible.md}` (amendment 4), tests `test_{reliability,objective,design}.py` (new) plus updated repeat/compaction/image tests and `test_web.py::test_chrome_never_resolves_hosts_itself`. 297+1 passed, 17 skipped; ruff and mypy (CI flags) clean. Evaluator v2 B6 detection validated on hardware with a negative control. Live M6 build: see `docs/evidence/adr0016.json#m6/bible-v2-build/`.
- Files changed (vs `950840c`): `src/agent_harness/{types,security(new),tools,kernel,state,execution,providers,ide,cli}.py`, `tests/{conftest,test_phase1}.py` (new; v0.2 tests untouched), `pyproject.toml` (0.3.0.dev0), docs (`CLAUDE.md`, `PROGRESS.md`, `PROGRESS.md#changelog`, `README.md`, `docs/**`), `.github/workflows/ci.yml`.
- Verified behavior: see test log; every PASSED item maps to a named test in `pytest.txt`.
- Security review: `docs/design.md#threat-model` (residual risks listed). No secrets read; canaries are synthetic.
- Latency: measured, local, n=250 per sample set, warm; not end-to-end; no model/network.
- Unverified: live providers, real VS Code host, isolation, CI execution.
- Phase 4 amendment 2026-12-10 (ADR-0010): files `src/agent_harness/web.py` (new), `src/agent_harness/{tools,ide,cli}.py`, `ide/vscode/extension.js`, `pyproject.toml`, `uv.lock`, `tests/test_web.py`, `tests/test_web.py`, `tests/fixtures/web/{exa,parallel}.json` (new), `benchmarks/web_eval.py@ecc712f`, `docs/design.md#plan` (12.1a), ADR-0010. 195 passed / 9 live skipped; web live 3/3. Stopped after P4.1/P4.2 as directed.
- Sprint 2026-12-09 (ADR-0009): files `src/agent_harness/{index (rewritten),language (new),tools,ide,execution,providers,kernel,cli,capabilities}.py`, `ide/vscode/{language.js,language.test.js (new),extension.js,package.json}`, `tests/{test_index_sync,test_language,test_prompt_caching}.py` (new), `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/index_sync.py@ecc712f`, `uv.lock`. 141 passed / 6 live skipped; Node 4/4. Next: maintainer decisions above, real VS Code host run, live keys; then Phase 4 (bounded, per the image-handling requirements recorded in the sprint directive).
- Phase 3 (ADR-0008): capability registry + provisioning (`capabilities.py` extended in place; v0.2 catalog still loads), schema v4 provisioning journal, structured missing-dependency detection with one safe retry, wheel/npm/archive mechanisms, sandboxed offline installs, content-addressed cache with cross-process lock and manifest verification, lock-pypi/lock-npm/gc operator commands. 30 new tests; full suite 122 passed, 6 live skipped. Files: `src/agent_harness/{capabilities,tools,execution,state,types,kernel,ide}.py`, `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/dependencies.py@ecc712f`, `docs/{dependencies.md,decisions/ADR-0008-dependency-acquisition.md}`. Security: installs never get network (sandbox) or credentials, scripts disabled, archives filtered; trusted-local remains host-trust (orphaned installer after SIGKILL documented). Next: operator decisions above; then backlog P2.4/P2.5 or Phase 4 as directed (Phase 3 gaps DEPS-PROJECT needs Phase 4 egress policy).
- Session compaction foundation done offline (ADR-0007; 92 passed, 6 live skipped; `docs/evidence/compaction.json`). Live validation blocked on keys. Context-window handling done (C01 partial; `README.md#providers` § Context window). Next work item: Phase 2 slice 2 — P2.4 shared ignore/discovery + incremental watcher index (I01–I03), P2.6 token counting/compaction at action boundaries (C01–C02); P2.5 LSP after. Remaining Phase 1 gaps (multi-file patch manifest, zero-test detection, resource-key scheduler) tracked in the ledger.

<a id="changelog"></a>

## Changelog

### Unreleased: ADR-0018 slice 1 (2026-12-15, engineering preview)

- Design contract reads the PRD pair's R/SCR/BG ids and DESIGN.md sections by name; adds visual language, per-screen
  hierarchy, asset records (G9) and Flutter token checks; PASS/FAILED/PARTIAL/BLOCKED with exit codes 0/1/2/3.
- Prototype gate recomputes readiness from files and the journal (device captures from the bound build, contract PASS,
  per-state coverage, measured layout findings); new required gate roles `design` and `source`; optional `verification`
  role compares production captures with the approved screens.
- `device_capture`/`device_install`/`skill_load`/`skill_read` journal provenance; `AndroidDevice.environment()`.
- Agent CLI exit code follows the objective outcome; the CLI prints the skills a run was offered.
- Windows fixes: ledger manifest paths, lease holder readable under the Windows lock, SDK build tools by suffix and numeric version.
- Skills: android-app-build 3.0.0, app-design-review 3.0.0, app-audit 1.1.0 (re-approval needed).
- web.py: the browser reader thread no longer raises when the event loop closed first (intermittent test warning).
- Not done: live visual A/B, delivery, iOS, lifecycle/recovery/context/competitive work (docs/design.md ADR-0018 §4).

### 0.3.0 (2026-12-11, engineering preview)

Breaking (CLI) — see `docs/design.md#adr-0002`:
- CLI is a client of the IDE Service: read-only `inspect` mode by default (`--mode edit` for writes), runs stored in `--state-dir`, workspace-relative `--image`, service-format `--inspect` output.

Added:
- ADR-0013 (selected OpenAI-compatible endpoint, within the existing Chat Completions adapter):
  - `--max-images N` / `max_images`: per-request image-part cap including history; oldest tool images replaced by references to their stored originals; user-attached images never dropped.
  - `--reasoning-effort V` / `reasoning_effort`: sent only when set; saved with the run. Streamed `reasoning_content` is not kept or echoed back.
  - `--strict-tokens` / `strict_tokens` (with `--max-tokens`): pre-dispatch reservation of input plus output; input from the provider count API when the estimate does not fit, otherwise a labelled estimate (not a guarantee); `budget_overshoot` recorded.
  - `token_breakdown` (input, output, reasoning, cached, unreported) per run; Chat `total_tokens` above prompt+completion billed as the larger.
  - `benchmarks/impeccable_native_package.py@ecc712f` (text-only package for review); `docs/evaluation/FREEZE.md#skill-ab-001` (draft).
- ADR-0012 (verification, skills, audit reliability, build readiness):
  - Protected verification: operator `--protect PATH` (file tools refuse writes; any change, by any means, blocks the run, also without a verifier); verifier argv directories pinned (tree digests); test counts parsed (pytest, unittest, node:test/TAP, Jest, Dart/Flutter) so exit-0 runs with zero tests or unallowed skips fail (`--allow-skips` to accept); baseline verifier run classifies remaining failures as pre-existing or introduced; device screenshot provenance journaled; `python -m agent_harness.ledger` computes release status from evidence digests.
  - Skills (P6.1): Agent Skills format, operator approval by tree digest (`python -m agent_harness.skills approve <dir>`), tools `skill_load`/`skill_read` (metadata in the tool description within a 2,000-char budget; instructions and resources paged and scoped), skills part of the resume policy; `--skill NAME`, `--no-skills`.
  - Audit reliability: occluded controls (tap at the visible band, fully covered = inaccessible), scrolling while content changes and scroll-aware navigation, input values derived from the app's own error text (model only when the text states no format, `max_model_calls`), cumulative time and action budgets across resume, resume refused for a different device build or app version, setting persistence/reset and validation rules in the PRD, repeated rows as one list, resource-id names never quoted.
  - `device_install` behind the grant's `install` flag (`--device-install`; package checked with aapt2, no permission grants); an uninstalled app can be leased for installing.
  - Evaluation: extended fixture (scrolling, occlusion, email validation) with ground truth written from source; `benchmarks/skills_eval.py@ecc712f`, `benchmarks/build_readiness.py@ecc712f`.
- Reference-app audit (ADR-0011): Android device backend (`device.py`: Maestro 2.11.0 `maestro mcp` over the pinned MCP SDK for screen reads, adb for actions; machine-wide device lease; stale-screen/element/target checks; bounded driver recovery; never stops foreign automation), autonomous exploration (`audit.py`: DroidBot-style greedy search, authorization-gated actions, resumable, persisted in state schema v5 + artifact store; optional one-turn model reasoning for rejected inputs) and structured PRD generation + validation (`prd.py`, App Factory checks adapted to independent redesign). Tools `device_screen`, `device_tap`, `device_type`, `device_back`, `device_launch`, `device_audit` behind the operator grant `--device SERIAL --device-app PKG [--device-allow REGEX]`; operator op `--audit` (protocol `audit`). Fixture app `tests/fixtures/android/notes` (SDK build tools only) with independent ground truth; `benchmarks/device_backends.py@ecc712f`, `benchmarks/audit_eval.py@ecc712f`.
- State schema v5 (tables `audits`, `audit_states`, `audit_events`, `audit_steps`).
- Web intelligence (ADR-0010): `web_search` over Exa and Parallel hosted MCP via the official MCP SDK (anonymous by default; purposes; auto Exa→Parallel deterministic fallback; per-run budget; cooldown; 10-minute cache; provenance with raw-response artifacts) and `web_fetch` (direct SSRF-safe HTTP with address pinning and re-validated redirects; provider extraction behind the same URL policy). Optional extra `web` (`mcp==2.3.0`). Env: `AGENT_HARNESS_WEB_AUTH`, `AGENT_HARNESS_WEB_BUDGET`, `EXA_API_KEY`, `PARALLEL_API_KEY`.
- `benchmarks/web_eval.py@ecc712f` (20-query search-quality evaluation), `tests/test_web.py` (opt-in `AGENT_HARNESS_LIVE_WEB=1`).
- Permission modes `inspect`/`edit`/`execute` (protocol 1 `allow_write` still accepted); shared per-user workspace lock for CLI and IDE.
- Action journal (state schema v2 with migrations), hash-based reconciliation, `recover` and `undo` operations, statuses `recovery_required`, `blocked`, `failed_checks`.
- `edit_file` exact single-occurrence replacement (CRLF and file mode preserved).
- Verifier input pinning, repeated-failure and repair-count limits; persisted budgets.
- Structured tool error codes; sanitized errors; best-effort secret redaction; write-back guard for redacted content.
- Shared file policy on ripgrep output; Python search fallback without ripgrep; hard-link and extended secret-path denial.
- Read-only execution backend `probe`; operator-gated MOCK fixture provider.
- `sandbox` execution backend (bubblewrap + seccomp-bpf + systemd cgroup scope; no network; self-test gate, no fallback) — CLI `--execution sandbox [--sandbox-read DIR]`, IDE option, protocol `execution: "sandbox"`, `sandbox_read`. See ADR-0005.

- Provider endpoints from environment (`OPENAI_BASE_URL`/`ANTHROPIC_BASE_URL` + keys), OpenAI-compatible Chat Completions adapter, model discovery (`models` op, `--list-models`, IDE "Load models"), runs refused for models not offered by the endpoint, endpoint pinning on resume, provider error categories, SDK retries 2.
- Token budget (`max_tokens` / `--max-tokens`) from reported usage; unknown usage never counted as zero.
- Opt-in live smoke tests (`-m live`, 1M tokens/provider/session ceiling).
- macOS/Windows code paths: platform state dirs, `msvcrt` lock, `O_BINARY`, junction and drive-path refusal, `taskkill` tree kill, Windows env allowlist, venv `Scripts`. Not executed on those OSes yet.
- `benchmarks/ab_read_dispatch.py@ecc712f` (same-process A/B vs v0.2).
- Context-window handling (superseded in part by ADR-0007): limits read from the endpoint's model list (Anthropic, OpenRouter, vLLM, DeepSeek, Groq, Mistral, Gemini fields), operator overrides `--context-window`/`--max-output`, labelled 128k default; compaction of earlier tool outputs at 75 % of the input budget; one compact-and-retry when the provider rejects a request as too long, learned window remembered per model. See `README.md#providers`.
- Session compaction foundation (ADR-0007): state schema v3 with append-only transcript, generation-based active context and content-addressed artifacts; full tool output stored before a 30,000-char preview; original images stored; `history_list`/`history_get`/`history_read` tools; provider-specific pruning with protocol validation; Anthropic `compact_20260112` and OpenAI `responses.compact` native compaction with fallback; exact token counting via provider APIs; typed file-read deduplication; `CONTEXT_BUDGET_EXHAUSTED` pause; command output capture limit 4 MB (was a 32 KB tail).
- `benchmarks/compaction.py@ecc712f`.
- Dependency provisioning (ADR-0008, `README.md#dependencies`): catalog v2 separating capability, executable, package and installation mechanism (`installed`, `wheel`, `npm`, `archive`); resolution order installed → verified cache → approved alternative → approved download; offline installs through the execution backend (sandbox supported); content-addressed cache with cross-process lock, manifest re-verification, `gc`; schema v4 `provisioning` journal used by crash recovery; `run_command` provisions a missing catalog executable and retries once; error codes `PACKAGE_UNAVAILABLE`, `INCOMPATIBLE_PLATFORM`, `NETWORK_ERROR`, `VERIFICATION_FAILED`; operator commands `python -m agent_harness.capabilities lock-pypi|lock-npm|gc`.
- `benchmarks/dependencies.py@ecc712f`.
- Incremental repository synchronization (ADR-0009): queries no longer walk/hash the tree; Linux inotify watcher (ctypes), VS Code file events, direct notification after agent edits; `.gitignore` (root, nested, `info/exclude`) and operator exclusions; reconciliation on restart, overflow, ignore changes, poll mode elsewhere; FTS rows keyed by rowid; JS/TS lexical symbols; import dependency records; freshness in results; `index_dependencies` tool; one index per service.
- Language intelligence: `code_intel` tool (definition, references, symbols, diagnostics, hover) via VS Code providers over the bridge, one configurable headless LSP server (`agentHarness.languageServer`, `--language-server`; started only with an execution backend, through it), or AST/lexical fallback; document versions; stale-position `CONFLICT`; edits refused while the editor has unsaved changes to the file.
- `Executor.spawn/stop` for long-running sandboxed or trusted-local processes.
- Gap sprint (2026-12-09):
  - **Index:** JS/TS/TSX/JSX symbols and imports from Tree-sitter, replacing regular expressions (new dependencies `tree-sitter`, `tree-sitter-javascript`, `tree-sitter-typescript`; parser version 4 rebuilds the index); git's global excludes file; full reconciliation on git checkout.
  - **Fix:** an unreadable directory no longer breaks every sync or switches the index to polling.
  - **Benchmark:** I06 ranking evaluation (`benchmarks/ranking_eval.py@ecc712f`).
  - **VS Code:** real extension-host run (`tests/test_index.py::test_real_vscode_extension_host_uses_vscode_language_providers`, opt-in); `code_intel` diagnostics note for files not shown in an editor.
  - **Dependencies:** lock-time npm registry signature and PyPI PEP 740 attestation checks (optional extra `signatures`, `--no-verify-signatures`); `benchmarks/registry_provision.py@ecc712f`.
  - **CI:** actions pinned to commit SHAs.
- Prompt caching on official endpoints: OpenAI `prompt_cache_key` (run id), Anthropic top-level `cache_control`.
- `uv.lock`.

Changed:
- Enabling web search no longer requires `BRAVE_SEARCH_API_KEY`; Brave is an optional explicit provider. IDE checkbox and run confirmation now name Exa and Parallel.
- Capability catalogs may list only the approved public origins (pypi.org, files.pythonhosted.org, registry.npmjs.org) or loopback; downloads follow redirects only to listed https origins.
- Index database layout changed (parser version 3): existing index caches are rebuilt automatically.
- `run_capability` is offered with the `sandbox` backend too (was trusted-local only); catalogs that are world-writable or not owned by the operator are refused.
- Read observation path computed by string slice instead of `pathlib.relative_to` (read dispatch was +22–25 % vs v0.2, now p50 +10.3–10.9 %, p95 +8.5–9.8 %).
- Secret-redaction prefilter: read-path overhead now +5–7 % (was ~+10 %).

Fixed:
- Verifier/commands wrote `__pycache__` into the workspace; same-size same-second edits reused stale bytecode, so verification could evaluate pre-edit code.

<a id="gap-ledger"></a>

## Cumulative gap ledger (after ADR-0015, 2026-12-11)

Every requirement not yet PASSED, from ADR-0001 to ADR-0014, plan sections 3, 13, 15, 16 and 18, and `docs/requirement-ledger.json`. The ledger index (#n) refers to that JSON file.

Column "Next milestone" marks prerequisites for the next application-development increment: generate an original app from requirements, evaluate it on a real device, and measure a design skill against a matched baseline.

**Status counts** (`python -m agent_harness.ledger .`, computed from evidence). Before ADR-0012: 75 PASSED, 12 IN_PROGRESS, 8 BLOCKED, 8 NOT_STARTED. After ADR-0012: 79 PASSED, 12 IN_PROGRESS, 9 BLOCKED, 8 NOT_STARTED (108 entries). After ADR-0013: 84 PASSED, 15 IN_PROGRESS, 12 BLOCKED, 8 NOT_STARTED (119 entries). After ADR-0014 (including the live run): 95 PASSED, 14 IN_PROGRESS, 10 BLOCKED, 8 NOT_STARTED (127 entries; 0 demoted, 0 altered; 6 evidence manifests not committed). Release verdict: engineering preview (not production-ready). ADR-0013 PASSED items are offline (mock contract) evidence, not live endpoint evidence.

### ADR-0015: interactive CLI, physical-device audit, browser worker, app-delivery run

Evidence: `docs/evidence/adr0015.json`. Kinds: LIVE_API, LIVE_WEB, MOCK_PROVIDER, DETERMINISTIC, BLOCKED.

| ID | Origin | Implementation | Reproduce | Root cause / correction | Evidence (kind) | Status | Remaining |
|---|---|---|---|---|---|---|---|
| CLI-INTERACTIVE | directive §5, plan P5 | chat.py; Service continue/steer/runs/diff; Kernel.follow_up | `pytest tests/test_cli.py` | CLI was one task per process with no conversation; added the follow-up continuation of the same run | cli/pty-session-mock.txt, pytest-final.txt (MOCK_PROVIDER, real pty) | VERIFIED (mock) | live scenarios (CLI-LIVE) |
| CLI-LIVE | directive §5 scenarios 1-10 | benchmarks/cli_live_session.py@ecc712f | `PYTHONPATH=src .venv/bin/python benchmarks/cli_live_session.py@ecc712f docs/evidence/adr0015.json#live-cli @$HOME/.config/agent-harness/nvidia.args` with OPENAI_BASE_URL/OPENAI_API_KEY exported | — | — | BLOCKED | operator key file absent |
| CLI-INSTALL | directive §12 | pyproject, uv.lock, README.md#cli | see install/clean-install.txt | — | install/clean-install.txt (DETERMINISTIC) | VERIFIED | — |
| CANCEL-STATUS | found in ADR-0015 | ide.py `_run` | pty test (Ctrl-C) | the Service reported "cancelled" even when the kernel recorded recovery_required | pytest-final.txt | FIXED+VERIFIED | — |
| CANCEL-CONTINUE | found in ADR-0015 | kernel.py settle/recover/skip | pty test | a cancelled or incomplete batch left tool calls without results, so the history was not continuable | pytest-final.txt | FIXED+VERIFIED | — |
| RESUME-SKILLS | found in ADR-0015 | cli.py session() | — | `--resume` dropped `--skill`/`--no-skills`, so policy-checked resumes failed | pytest-final.txt | FIXED | — |
| Q07-BINDING | directive §2 | kernel.py, ide.py | test_follow_up_refuses… | decisions were batch-wide with no batch identity | pytest-final.txt (DETERMINISTIC) | VERIFIED | — |
| Q03-TESTS-REQUIRED | directive §2 | kernel.py, `--verify-tests` | test_q03_test_verifier_needs… | exit 0 with unrecognized output passed | pytest-final.txt | VERIFIED | plain `--verify` stays exit-status (labelled) |
| K07-ESTIMATE-ERROR | ADR-0014 §1a | kernel.py FIRST_CHARS_PER_TOKEN | test_k07_first_request_estimate… | chars/3 undercounted first requests by up to 1.43x; now chars/2 | replay of LIVE_API data | FIXED (measured margin) | not a guaranteed bound; guaranteed mode still refuses this endpoint |
| DEV-PHYSICAL / APP-AUDIT-PHYSICAL | ADR-0011/0013 | audit.py, audit_eval.py | `PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py@ecc712f NFJVSOAQ7SOFAAU4 notes.apk` | all-caps OEM buttons broke value tracing; a foreign app in front was recorded, screenshotted and sent Back; evaluator lost events to a 256 KiB logcat buffer and matched case-sensitively | phone-audit/ before 32/39-equivalent, after **39/39** (DETERMINISTIC, physical) | VERIFIED | third-party reference app not authorized (APP-REFAPP) |
| P4.3-BROWSER | plan P4.3 | browser.py, tools.py | `pytest tests/test_web.py` | missing real browser | pytest-final.txt, browser/example-com.json (DETERMINISTIC + LIVE_WEB) | VERIFIED | PDF rendering. DNS TOCTOU closed (ADR-0016 §15): the worker fetches each request at the validated address (`web.pinned_request`) and fulfils it to Chrome, which never resolves hosts; non-GET/HEAD requests are not executed (`test_chrome_never_resolves_hosts_itself`) |
| SKILL-APPROVAL | ADR-0012/0013 | skills.py catalog | `python -m agent_harness.skills list` | the UI/UX Pro Max package lacked its MIT notice; added and re-approved | `<state dir>/skills.json` (operator catalog, outside the repo) | VERIFIED | — |
| APP-GEN-LIVE | directive §8-9 | benchmarks/app_dev_live.py@ecc712f; docs/evaluation/adr0015 | `PYTHONPATH=src .venv/bin/python benchmarks/app_dev_live.py@ecc712f docs/evidence/adr0015.json#app-run @$HOME/.config/agent-harness/nvidia.args NFJVSOAQ7SOFAAU4 1500000` | — | FREEZE.md (frozen) | BLOCKED | operator key file absent |
| DESIGN-REVIEW | plan 16.1 | — | — | — | — | BLOCKED | independent reviewers |
| BENCH-PREREG-001 | ADR-0013/0014 | docs/evaluation | — | — | — | BLOCKED (deferred by operator) | reviewers; feasibility run is not a trial |
| P0.2-LINT | Phase 0 | — | — | ruff run denied again by the session permission policy | — | BLOCKED | operator permission for ruff/mypy |
| Rehearsal server | ADR-0014 | — | `ps` | not running at sprint start | process table | CLOSED | — |
| Native OpenAI/Anthropic live | M01-M09, P2.3 | providers.py | `AGENT_HARNESS_LIVE=1 pytest -m live` | — | — | BLOCKED | keys; NVIDIA compatibility is not evidence for them |
| General-purpose live tasks | directive §11 | — | — | — | — | BLOCKED | key (backend repair, refactor, dependency recovery, web research, RAG sync not run live) |
| DEPS-PROJECT | Phase 3 | — | — | target-project package installation still absent; the app run is SDK-only by choice | — | NOT_STARTED | egress policy for package registries |

### ADR-0014: live qualification attempt and execution-prerequisite slices

Evidence kinds: LIVE_API, MOCK_PROVIDER, DETERMINISTIC, BLOCKED. Evidence: `docs/evidence/adr0014.json`.

| ID | Origin | Source | Reproduce | Evidence (kind) | Severity | Status | Depends on | Next action |
|---|---|---|---|---|---|---|---|---|
| NV-LIVE-QUALIFICATION | ADR-0013/0014 | tests/test_providers.py | `AGENT_HARNESS_LIVE=1 … pytest -m live tests/test_providers.py` | live/live-results.jsonl (LIVE_API): 8/8 passed after fixes; first-run failure and block kept | — | PASSED | — | rotate the key that was pasted in chat |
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

### ADR-0013: selected compatible endpoint (thinkingmachines/inkling-2-small at integrate.api.nvidia.com), skills, device

Compatibility requirements within the existing architecture (ledger test ids in brackets). Contract: `docs/evidence/adr0013.json#endpoint-contract.md`.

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
| Skill packages [SKILL-PACKAGES] | three candidates prepared; Impeccable text-only package (`benchmarks/impeccable_native_package.py@ecc712f`) | `skills-check.json` | PASSED | ehmo MIT text not in upstream repo |
| Skill approval [SKILL-APPROVAL] | — | — | BLOCKED | operator runs `skills approve` after review |
| A/B 001 pre-registration [BENCH-PREREG-001] | `docs/evaluation/FREEZE.md#skill-ab-001` (draft) | — | IN_PROGRESS | requirement set, runs, rubric, decision rule, device, spend |
| Physical device [DEV-PHYSICAL] | existing adb/Maestro/grant | `device-attached.txt` (listing only) | BLOCKED | target package and permitted operations |

Budget terms kept apart: provider context capacity (1,048,576 documented; `--context-window`), per-request completion limit (131,072 including reasoning; the harness sends its own cap, default 8,192), cumulative harness usage (`--max-tokens`; 131,072 proposed for a pilot run, pending confirmation of the total-run budget), financial limit (none implemented: no price table, K07).

### Closed or narrowed by ADR-0012

| ID | Origin | What changed | Evidence |
|---|---|---|---|
| Q03 zero tests / skips / tampering | plan §15:398; ADR-0003 | Counts are parsed from runner output, and a run that exits 0 with zero tests, or with skips the operator did not allow, fails. Verifier argv directories are pinned. Operator `--protect` paths cannot be written by file tools, and any change blocks the run, with or without a verifier. | tests/test_core.py (real pytest) |
| Q04 pre-existing failure classification | §15:398 | A baseline verifier run happens before the first turn; remaining failures are classified as `pre_existing` or `introduced`. | test_q04 |
| Q05 screenshot provenance | §15:398 | `device_screen` journals the serial, device build, observation id, foreground app, screenshot digest and timestamp. | build-readiness.json actions |
| Q06 truthful outcome | §15:398 | The pass reason carries the parsed counts, or states "exit status only". | test_q01_q06 |
| Q08 release status from evidence | §15:396-398 | `python -m agent_harness.ledger` recomputes status from evidence digests. | test_q08; run on the real ledger: 0 demoted, 0 altered |
| P6.1 X01 lazy skill loading, X02 no escalation | §5:126, §13:362-364 | Agent Skills format; operator approval by digest; metadata, then instructions, then resources; a fixed context budget; the run policy is unchanged by loading. | tests/test_env.py; skills-eval.json |
| S07 untrusted instructions (skills part) | §9:258 | Skill text never grants tools; scope is enforced. | tests/test_env.py |
| V05 approval-gated install (#22 part) | §12.4 | `device_install` behind the grant's install flag; package checked. | build-readiness.json; test_install_refuses… |
| APP-PRD L4 / APP-FAULTS (#98, #99) | ADR-0011 | Settings persistence/reset, validation rules, occlusion, scrolling, input inference, cumulative budgets, resume identity. | after-audit-eval.json; tests/test_device.py |

### Open

| ID | Origin | Implementation | Deficiency | Next milestone | Status | Next action |
|---|---|---|---|---|---|---|
| M07 live providers (#19, #31, #33) | §7; ADR-0006 | providers.py | No live multi-turn run on either provider. Model selected by the operator (ADR-0013: inkling-2-small on a Chat Completions endpoint). | **yes**: generation needs a model | BLOCKED (local credentials; endpoint and budget authorization) | Operator: `AGENT_HARNESS_LIVE=1 … tests/test_providers.py` |
| C01–C04 live compaction / cache (#30, #36, #70) | §7; ADR-0007 | kernel.py, providers.py | Never run live; cache hit rate unmeasured. | yes: long sessions | BLOCKED (M07) | Live long-session test after M07 |
| V01 live native vision; V02/V03/V06/V07 (#21, #54) | §12.3 | providers.py, tools.read_image | No live image input; no decompression-bomb or visual-regression tests. | **yes**: design review from screenshots | BLOCKED (M07) for live; NOT_STARTED offline | Bomb test; live V01 after M07 |
| APP-REASON (#100) | ADR-0011 | audit.py reasoner | Reasoner exercised with a simulated model only (now called only when the error text states no format). | partly | BLOCKED (M07) | `--audit --provider --model` |
| APP-BASELINE (#101) | ADR-0011 | benchmarks/audit_eval.py@ecc712f | Model-driven baseline arm never run. | indirect | BLOCKED (M07) | ADR-0011 command |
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

### Document contradictions found (reconciled in ADR-0012, not by editing accepted ADRs)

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

## ADR-0019 (2026-12-16/17): context runtime, tool interface and independent design review

Offline-verified, not live-verified. Record: `docs/design.md#adr-0019`; per-requirement classification:
`docs/evidence/adr0019/implementation-status.json`; evidence bundle: `docs/evidence/adr0019.json`.

- Baseline `35ba9d2`: 352 passed, 18 skipped. The journal-measured waste of the last live run is 46.0 %, counting each request
  once.
- Built and tested with MOCK models and journal replay:
  - harness-owned file revisions;
  - batch-ordered read keys and evidence reuse after pruning;
  - a working-knowledge block (requirements, operator decisions, files, build, failed strategies);
  - an estimator anchor kept through pruning;
  - shell-read normalization and failure-output projection;
  - validate_prd, validate_design, device_capture_routes and screen_context;
  - the measured model profile;
  - the creative brief, structural directions, UX matrix and motion contract;
  - the independent review worker with bounded repair;
  - build-manifest stale-capture refusal.
- Not done: see the "Not built" and "Blocked on the operator" lists in the ADR record. No §37 target is measured.
