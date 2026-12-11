# Changelog

## 0.3.0 (2026-12-11, engineering preview)

Breaking (CLI) — see `docs/decisions/ADR-0002-shared-service-policy.md`:
- CLI is a client of the IDE Service: read-only `inspect` mode by default (`--mode edit` for writes), runs stored in `--state-dir`, workspace-relative `--image`, service-format `--inspect` output.

Added:
- ADR-0013 (selected OpenAI-compatible endpoint, within the existing Chat Completions adapter):
  - `--max-images N` / `max_images`: per-request image-part cap including history; oldest tool images replaced by references to their stored originals; user-attached images never dropped.
  - `--reasoning-effort V` / `reasoning_effort`: sent only when set; saved with the run. Streamed `reasoning_content` is not kept or echoed back.
  - `--strict-tokens` / `strict_tokens` (with `--max-tokens`): pre-dispatch reservation of input plus output; input from the provider count API when the estimate does not fit, otherwise a labelled estimate (not a guarantee); `budget_overshoot` recorded.
  - `token_breakdown` (input, output, reasoning, cached, unreported) per run; Chat `total_tokens` above prompt+completion billed as the larger.
  - `benchmarks/impeccable_native_package.py` (text-only package for review); `docs/evaluation/skill-ab-001-preregistration.md` (draft).
- ADR-0012 (verification, skills, audit reliability, build readiness):
  - Protected verification: operator `--protect PATH` (file tools refuse writes; any change, by any means, blocks the run, also without a verifier); verifier argv directories pinned (tree digests); test counts parsed (pytest, unittest, node:test/TAP, Jest, Dart/Flutter) so exit-0 runs with zero tests or unallowed skips fail (`--allow-skips` to accept); baseline verifier run classifies remaining failures as pre-existing or introduced; device screenshot provenance journaled; `python -m agent_harness.ledger` computes release status from evidence digests.
  - Skills (P6.1): Agent Skills format, operator approval by tree digest (`python -m agent_harness.skills approve <dir>`), tools `skill_load`/`skill_read` (metadata in the tool description within a 2,000-char budget; instructions and resources paged and scoped), skills part of the resume policy; `--skill NAME`, `--no-skills`.
  - Audit reliability: occluded controls (tap at the visible band, fully covered = inaccessible), scrolling while content changes and scroll-aware navigation, input values derived from the app's own error text (model only when the text states no format, `max_model_calls`), cumulative time and action budgets across resume, resume refused for a different device build or app version, setting persistence/reset and validation rules in the PRD, repeated rows as one list, resource-id names never quoted.
  - `device_install` behind the grant's `install` flag (`--device-install`; package checked with aapt2, no permission grants); an uninstalled app can be leased for installing.
  - Evaluation: extended fixture (scrolling, occlusion, email validation) with ground truth written from source; `benchmarks/skills_eval.py`, `benchmarks/build_readiness.py`.
- Reference-app audit (ADR-0011): Android device backend (`device.py`: Maestro 2.11.0 `maestro mcp` over the pinned MCP SDK for screen reads, adb for actions; machine-wide device lease; stale-screen/element/target checks; bounded driver recovery; never stops foreign automation), autonomous exploration (`audit.py`: DroidBot-style greedy search, authorization-gated actions, resumable, persisted in state schema v5 + artifact store; optional one-turn model reasoning for rejected inputs) and structured PRD generation + validation (`prd.py`, App Factory checks adapted to independent redesign). Tools `device_screen`, `device_tap`, `device_type`, `device_back`, `device_launch`, `device_audit` behind the operator grant `--device SERIAL --device-app PKG [--device-allow REGEX]`; operator op `--audit` (protocol `audit`). Fixture app `tests/fixtures/android/notes` (SDK build tools only) with independent ground truth; `benchmarks/device_backends.py`, `benchmarks/audit_eval.py`.
- State schema v5 (tables `audits`, `audit_states`, `audit_events`, `audit_steps`).
- Web intelligence (ADR-0010): `web_search` over Exa and Parallel hosted MCP via the official MCP SDK (anonymous by default; purposes; auto Exa→Parallel deterministic fallback; per-run budget; cooldown; 10-minute cache; provenance with raw-response artifacts) and `web_fetch` (direct SSRF-safe HTTP with address pinning and re-validated redirects; provider extraction behind the same URL policy). Optional extra `web` (`mcp==2.3.0`). Env: `AGENT_HARNESS_WEB_AUTH`, `AGENT_HARNESS_WEB_BUDGET`, `EXA_API_KEY`, `PARALLEL_API_KEY`.
- `benchmarks/web_eval.py` (20-query search-quality evaluation), `tests/test_web_live.py` (opt-in `AGENT_HARNESS_LIVE_WEB=1`).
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
- `benchmarks/ab_read_dispatch.py` (same-process A/B vs v0.2).
- Context-window handling (superseded in part by ADR-0007): limits read from the endpoint's model list (Anthropic, OpenRouter, vLLM, DeepSeek, Groq, Mistral, Gemini fields), operator overrides `--context-window`/`--max-output`, labelled 128k default; compaction of earlier tool outputs at 75 % of the input budget; one compact-and-retry when the provider rejects a request as too long, learned window remembered per model. See `docs/providers.md`.
- Session compaction foundation (ADR-0007): state schema v3 with append-only transcript, generation-based active context and content-addressed artifacts; full tool output stored before a 30,000-char preview; original images stored; `history_list`/`history_get`/`history_read` tools; provider-specific pruning with protocol validation; Anthropic `compact_20260112` and OpenAI `responses.compact` native compaction with fallback; exact token counting via provider APIs; typed file-read deduplication; `CONTEXT_BUDGET_EXHAUSTED` pause; command output capture limit 4 MB (was a 32 KB tail).
- `benchmarks/compaction.py`.
- Dependency provisioning (ADR-0008, `docs/dependencies.md`): catalog v2 separating capability, executable, package and installation mechanism (`installed`, `wheel`, `npm`, `archive`); resolution order installed → verified cache → approved alternative → approved download; offline installs through the execution backend (sandbox supported); content-addressed cache with cross-process lock, manifest re-verification, `gc`; schema v4 `provisioning` journal used by crash recovery; `run_command` provisions a missing catalog executable and retries once; error codes `PACKAGE_UNAVAILABLE`, `INCOMPATIBLE_PLATFORM`, `NETWORK_ERROR`, `VERIFICATION_FAILED`; operator commands `python -m agent_harness.capabilities lock-pypi|lock-npm|gc`.
- `benchmarks/dependencies.py`.
- Incremental repository synchronization (ADR-0009): queries no longer walk/hash the tree; Linux inotify watcher (ctypes), VS Code file events, direct notification after agent edits; `.gitignore` (root, nested, `info/exclude`) and operator exclusions; reconciliation on restart, overflow, ignore changes, poll mode elsewhere; FTS rows keyed by rowid; JS/TS lexical symbols; import dependency records; freshness in results; `index_dependencies` tool; one index per service.
- Language intelligence: `code_intel` tool (definition, references, symbols, diagnostics, hover) via VS Code providers over the bridge, one configurable headless LSP server (`agentHarness.languageServer`, `--language-server`; started only with an execution backend, through it), or AST/lexical fallback; document versions; stale-position `CONFLICT`; edits refused while the editor has unsaved changes to the file.
- `Executor.spawn/stop` for long-running sandboxed or trusted-local processes.
- Gap sprint (2026-12-09):
  - **Index:** JS/TS/TSX/JSX symbols and imports from Tree-sitter, replacing regular expressions (new dependencies `tree-sitter`, `tree-sitter-javascript`, `tree-sitter-typescript`; parser version 4 rebuilds the index); git's global excludes file; full reconciliation on git checkout.
  - **Fix:** an unreadable directory no longer breaks every sync or switches the index to polling.
  - **Benchmark:** I06 ranking evaluation (`benchmarks/ranking_eval.py`).
  - **VS Code:** real extension-host run (`ide/vscode/host/`); `code_intel` diagnostics note for files not shown in an editor.
  - **Dependencies:** lock-time npm registry signature and PyPI PEP 740 attestation checks (optional extra `signatures`, `--no-verify-signatures`); `benchmarks/registry_provision.py`.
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
