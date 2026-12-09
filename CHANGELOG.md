# Changelog

## 0.3.0.dev0 (unreleased, engineering preview)

Breaking (CLI) — see `docs/decisions/ADR-0002-shared-service-policy.md`:
- CLI is a client of the IDE Service: read-only `inspect` mode by default (`--mode edit` for writes), runs stored in `--state-dir`, workspace-relative `--image`, service-format `--inspect` output.

Added:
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
- Capability catalogs may list only the approved public origins (pypi.org, files.pythonhosted.org, registry.npmjs.org) or loopback; downloads follow redirects only to listed https origins.
- Index database layout changed (parser version 3): existing index caches are rebuilt automatically.
- `run_capability` is offered with the `sandbox` backend too (was trusted-local only); catalogs that are world-writable or not owned by the operator are refused.
- Read observation path computed by string slice instead of `pathlib.relative_to` (read dispatch was +22–25 % vs v0.2, now p50 +10.3–10.9 %, p95 +8.5–9.8 %).
- Secret-redaction prefilter: read-path overhead now +5–7 % (was ~+10 %).

Fixed:
- Verifier/commands wrote `__pycache__` into the workspace; same-size same-second edits reused stale bytecode, so verification could evaluate pre-edit code.
