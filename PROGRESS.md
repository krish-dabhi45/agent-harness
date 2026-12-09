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
| ADR-0004 | File policy, error codes, redaction | accepted | ~10% local read overhead |
| D02 / ADR-0005 | Execution backend | **decided by maintainer**: same model as Claude Code / Codex (bubblewrap + seccomp), exact spec in ADR-0005 | `--execution sandbox` available; default stays `disabled` |
| D03 / ADR-0006 | Models, credentials, live ceiling | **decided by maintainer**: endpoint `/models` list, env-only base URL + key, 1M tokens/provider/session for live tests | live runs need local keys + model env |
| Platforms / ADR-0006 | Linux, macOS, Windows | **decided by maintainer** | sandbox only on Linux; macOS Seatbelt pending a Mac |
| D10 / ADR-0006 | Redaction overhead | **resolved by optimization** (< 10 %, measured) | none |
| ADR-0007 | Session compaction | accepted (maintainer) | schema v3 |
| ADR-0008 | Capability registry and dependency provisioning | accepted (maintainer Phase 3 directive) | schema v4 `provisioning`; `run_capability` also with `sandbox`; `run_command` recovers catalog executables once |
| Pending | External package sources (PyPI / npm registry) | **operator decision required** | real-package provisioning blocked until approved |
| Pending | Read dispatch p50 +10.3–10.9 % vs v0.2 (p95 +8.5–9.8 %, criterion met) | operator decision | accept, or drop the per-read output hash from the compaction dedup identity |

## Blocker records

1. ~~P0.2-LOCK~~ resolved (`uv.lock`). P0.2-LINT — `uv lock` and `uvx ruff check` were denied by the Claude Code permission classifier in this session. No alternative attempted (would circumvent the denial). Operator input: run `uv lock` and `uvx ruff check --select F,B src tests` yourself, or allow these commands. Independent work continued.
2. ~~REQ-EXEC / D02~~ — resolved by ADR-0005. Remaining: network allowlist proxy (Phase 4), aarch64/macOS backends.
3. ~~REQ-PERF / D10~~ — resolved (ADR-0006).
4. M07 live — operator-run (decision 2026-12-09). In your own terminal: export `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (+ optional base URLs). Pick model IDs from `PYTHONPATH=src .venv/bin/python -m agent_harness.cli --list-models --provider openai` (and `anthropic`), then export `AGENT_HARNESS_LIVE_OPENAI_MODEL` / `AGENT_HARNESS_LIVE_ANTHROPIC_MODEL`. Run `AGENT_HARNESS_LIVE=1 PYTHONPATH=src .venv/bin/python -m pytest -m live -rs -s tests/test_live_providers.py` and record the summary here.
5. ~~macOS/Windows execution~~ — CI matrix green (run 48305849304). Remaining: the macOS Seatbelt sandbox still needs design + a Mac; on macOS/Windows the index runs in poll mode. Formerly: no host here. Operator: a remote with Actions (matrix ready) or local runs on a Mac and a Windows PC. macOS Seatbelt sandbox needs a Mac to verify before it can be enabled.
6. ~~DEPS-REAL-REGISTRY authorization~~ — origins approved 2026-12-09; no real package provisioned (not needed). Formerly: external package sources not authorized. Operator: approve (or not) `https://pypi.org/simple` + `https://files.pythonhosted.org` and `https://registry.npmjs.org` as origins; then `python -m agent_harness.capabilities lock-pypi …`, review, set `approved`/`policy.online` in the catalog.
7. REQ-PERF — p50 accepted provisionally. p95 median +9.05 % but 2 of 8 runs above 10 %: maintainer to state whether the rule applies to the median of runs.
8. ~~LSP-VSCODE~~ — resolved: `PYTHONPATH=src .venv/bin/python ide/vscode/host/run_host.py` (real extension host). Remaining manual check: the webview panel's Run flow with a real provider.

## Phase summary

- Files changed (vs `950840c`): `src/agent_harness/{types,security(new),tools,kernel,state,execution,providers,ide,cli}.py`, `tests/{conftest,test_phase1}.py` (new; v0.2 tests untouched), `pyproject.toml` (0.3.0.dev0), docs (`CLAUDE.md`, `PROGRESS.md`, `CHANGELOG.md`, `README.md`, `docs/**`), `.github/workflows/ci.yml`.
- Verified behavior: see test log; every PASSED item maps to a named test in `pytest.txt`.
- Security review: `docs/security/threat-model.md` (residual risks listed). No secrets read; canaries are synthetic.
- Latency: measured, local, n=250 per sample set, warm; not end-to-end; no model/network.
- Unverified: live providers, real VS Code host, isolation, CI execution.
- Sprint 2026-12-09 (ADR-0009): files `src/agent_harness/{index (rewritten),language (new),tools,ide,execution,providers,kernel,cli,capabilities}.py`, `ide/vscode/{language.js,language.test.js (new),extension.js,package.json}`, `tests/{test_index_sync,test_language,test_prompt_caching}.py` (new), `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/index_sync.py`, `uv.lock`. 141 passed / 6 live skipped; Node 4/4. Next: maintainer decisions above, real VS Code host run, live keys; then Phase 4 (bounded, per the image-handling requirements recorded in the sprint directive).
- Phase 3 (ADR-0008): capability registry + provisioning (`capabilities.py` extended in place; v0.2 catalog still loads), schema v4 provisioning journal, structured missing-dependency detection with one safe retry, wheel/npm/archive mechanisms, sandboxed offline installs, content-addressed cache with cross-process lock and manifest verification, lock-pypi/lock-npm/gc operator commands. 30 new tests; full suite 122 passed, 6 live skipped. Files: `src/agent_harness/{capabilities,tools,execution,state,types,kernel,ide}.py`, `tests/{test_dependencies,dep_fixtures}.py`, `benchmarks/dependencies.py`, `docs/{dependencies.md,decisions/ADR-0008-dependency-acquisition.md}`. Security: installs never get network (sandbox) or credentials, scripts disabled, archives filtered; trusted-local remains host-trust (orphaned installer after SIGKILL documented). Next: operator decisions above; then backlog P2.4/P2.5 or Phase 4 as directed (Phase 3 gaps DEPS-PROJECT needs Phase 4 egress policy).
- Session compaction foundation done offline (ADR-0007; 92 passed, 6 live skipped; `docs/evidence/compaction/`). Live validation blocked on keys. Context-window handling done (C01 partial; `docs/providers.md` § Context window). Next work item: Phase 2 slice 2 — P2.4 shared ignore/discovery + incremental watcher index (I01–I03), P2.6 token counting/compaction at action boundaries (C01–C02); P2.5 LSP after. Remaining Phase 1 gaps (multi-file patch manifest, zero-test detection, resource-key scheduler) tracked in the ledger.
