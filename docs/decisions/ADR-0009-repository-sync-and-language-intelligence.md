# ADR-0009: Repository synchronization, language intelligence, prompt caching

- Status: accepted (maintainer sprint directive "Phase 3 Review and Next Implementation Sprint", 2026-12-09).
- **Verified:** offline on Linux x86_64. A real headless language server was run (Dart SDK 3.13.5).
- **Not verified:** any live provider call.
- **Verified 2026-12-09 (gap sprint):** VS Code providers in a real extension host (VS Code 1.144.1); git checkout, edit-during-scan and permission-change scenarios; global excludes file; Tree-sitter JS/TS; I06 ranking evaluation.
- Code: `src/agent_harness/index.py` (rewritten in place, v0.2 API kept), `language.py` (new), `tools.py` (`workspace_path`, `code_intel`, `index_dependencies`, edit notification, unsaved-buffer guard), `ide.py` (shared index, host notifications, `ide_request`), `execution.py` (`spawn`/`stop`), `providers.py`/`kernel.py` (caching), `cli.py` (`--language-server`), `ide/vscode/{language.js,extension.js,package.json}`.
- Tests: `tests/test_index_sync.py` (10), `tests/test_language.py` (6), `tests/test_prompt_caching.py` (2), `ide/vscode/language.test.js` (3, mock VS Code API). Benchmark: `benchmarks/index_sync.py`.

## P2.4 Repository synchronization
- **Query path:** queries call `sync()`, which applies only queued paths in one transaction. They never enumerate or hash the tree; a test counts full walks to prove it.
- **Change sources:** Linux inotify via ctypes (no third-party watcher), VS Code `FileSystemWatcher` events (`fs_changed`), and direct notification after every successful agent write, edit or undo. Paths are coalesced into a set, and the watcher applies them after a 100 ms quiet period.
- **Watch setup:** each directory is watched before it is listed, so no event is lost between listing and watching. New and renamed-in directories are walked and watched; a renamed-away directory's watches are dropped.
- **Full reconciliation** happens on service start (restart), a rewritten `.git/HEAD` (checkout; the `.git` directory itself is watched, not indexed), watcher queue overflow, watcher failure or watch limit (which switches to poll mode), `.gitignore` changes, and periodically in poll mode (the default on macOS/Windows; 5 s). Size+mtime is a hint only: a file modified within 2 s of being indexed is re-hashed.
- **Eligibility:**
  - **Index rules:** the existing rules (extension, hidden and generated directories).
  - **Policy:** the shared file policy (`workspace_path`: denied names, keys, links, traversal).
  - **`.gitignore`:** root and nested files, `.git/info/exclude` and the user's global excludes file (`core.excludesFile` as `git config` resolves it, else `$XDG_CONFIG_HOME/git/ignore`), including negation, anchoring, dir-only and `**` patterns. Both are checked against `git check-ignore` in tests. Global and `info/exclude` rules are read at service start.
  - **Operator exclusions** that nothing can re-include.
  - **Purge:** newly ineligible rows are removed on the next sync.
- **Records:**
  - **Text:** FTS5, with rows addressed by rowid. The path column is unindexed, and path deletes scanned the whole table: 7.5 s for a 1,000-file burst before the fix.
  - **Symbols:** Python AST; JS/TS/TSX/JSX Tree-sitter (`tree-sitter` 0.27, grammars javascript 0.25 / typescript 0.23): functions, classes, methods, interfaces, types, enums, ambient declarations and module-level `const`/`let`/`var`. Comments, strings and locals are not symbols, and code before a syntax error is still indexed. Labelled `ast` (syntax-level) in `code_intel`.
  - **Imports:** Python `import`/`from` and JS/TS `import`/`import()`/`require`/`export from` (from the syntax tree). They are resolved against the index once per batch and re-resolved when target files appear or disappear. Absolute Python imports resolve from the workspace root only.
- **Consistency:** each batch is one SQLite transaction (WAL). A failed batch commits nothing and its paths are retried. Every result carries freshness: generation, mode, pending paths, whether a reconcile is required, and reconcile age.
- **Lifetime:** the service owns one index whose watcher persists across runs. The database is a cache: a schema or parser change rebuilds it.

## P2.5 Language intelligence
- **Model tool:** `code_intel` with `action` (`definition` | `references` | `symbols` | `diagnostics` | `hover`), `path`, `line`, `character` and an optional `version`. Positions are 1-based, with characters counted in code points (as in `read_file`). Sources are tried in this order:
  1. **VS Code providers** through the bridge: the service sends `ide_request`; the extension host runs `vscode.execute{Definition,Reference,DocumentSymbol,Hover}Provider` and `languages.getDiagnostics` on in-memory documents (unsaved edits included), converting code points to and from UTF-16. A 5 s timeout falls back to the next source.
  2. **One configured headless LSP server:** set with VS Code `agentHarness.languageServer` (machine scope) or CLI `--language-server`. It starts only when the execution backend is `sandbox` or `trusted-local`, because servers can run project code, and runs through the same backend (`Executor.spawn`). The client handles position-encoding negotiation (utf-8/utf-16), full-text sync with versions, `$/cancelRequest` on timeout, diagnostics notifications, shutdown/exit, and at most 3 restarts.
  3. **Fallback:** Python AST for symbols, definitions, hover and syntax diagnostics, and lexical word matches for references and other languages. Each result is labelled with its source and limits.
- **Stale positions:** results carry `document.version` (`ide:<n>` for an open editor document, `sha256:<prefix>` otherwise). A query passing an older version gets `CONFLICT`.
- **Unsaved edits:** `write_file`/`edit_file` return `CONFLICT` while the editor reports unsaved changes for that file. Edits stay text- and hash-based, never position-based.
- **Language servers:** none are installed by this sprint. The real-server test uses the Dart SDK already on this host. Python and TypeScript servers are not installed, so Python/JS-TS LSP coverage comes from VS Code providers (not run here) or the fallback.

## Prompt caching (bounded item)
SDK support checked in the installed versions: openai 2.54.0 `prompt_cache_key`; anthropic 0.125.0 top-level `cache_control`.
- **OpenAI Responses:** `prompt_cache_key` = run id.
- **Anthropic Messages:** `cache_control: {"type": "ephemeral"}`, which marks the last cacheable block, so system, tools and the conversation prefix are reused on the next turn.
- **Endpoints:** both are sent only to `api.openai.com` / `api.anthropic.com`, because compatible servers may reject unknown fields. The Chat Completions adapter sends neither.
- **Usage:** cached-token fields are kept as reported (Anthropic cache reads count in billed tokens).
- **Not used:** OpenAI `prompt_cache_options` / explicit breakpoints, documented only for specific models.
- **Not measured:** cache hit rates (live only).

## Maintainer decisions recorded
- **Public package origins:** `https://pypi.org`, `https://files.pythonhosted.org` and `https://registry.npmjs.org` are the only public origins a catalog may list (`APPROVED_ORIGINS`; loopback allowed for tests). Exact versions, a complete closure, digests and per-tool approval are still required. Redirects are followed only to listed https origins (at most 5). Terminal and browser network access are unchanged (none).
- **Read dispatch:** the p50 increase is accepted provisionally and the per-read output hash is kept.
- **Imaging libraries:** no imaging library is installed to repeat the crop demonstration.

## Measured (Linux x86_64, 4 CPUs, `docs/evidence/phase2-sync/bench-index-sync.json`)
| Corpus | Files | Cold build | Warm query p50/p95 | v0.2 warm query p50 | External edit visible p50/p95 (inotify) | Agent edit visible p50 | Rename visible p50 | 1,000-file burst converged | Restart reconcile |
|---|---|---|---|---|---|---|---|---|---|
| synthetic | 10,000 | 3.86 s | 0.83 / 0.95 ms | 1,422 ms | 1.9 / 2.1 ms | 2.1 ms | 10.5 ms | 0.61 s | 1.21 s |
| this repository (copy) | 50 | 0.23 s | 1.52 / 1.79 ms | 9.1 ms | 2.9 / 3.9 ms | 3.1 ms | 6.2 ms | 0.23 s (50 files) | 9 ms |
| CPython 3.12 stdlib (copy) | 689 | 3.10 s | 14.0 / 15.2 ms | 132 ms | 4.4 / 5.1 ms | 4.5 ms | 7.1 ms | 3.48 s (689 large files) | 104 ms |

- **Bursts:** the 1,000-file burst modified all `.py` files when a corpus had fewer than 1,000.
- **stdlib speed:** stdlib timings are dominated by FTS indexing of large files.
- **Before the fixes:** synthetic cold build 68 s, burst 7.5 s (evidence kept in `bench-index-sync-before-fix.json`).

## Gap sprint (2026-12-09)
- **Unreadable files and directories:** a file or directory that becomes unreadable is removed from the index on its attribute event. Restoring permissions re-indexes and re-watches it. Before the fix, one unreadable directory made every later sync raise `PermissionError`, and a failed watch on it switched the whole index to polling.
- **Real VS Code host** (`ide/vscode/host/run_host.py`, evidence `docs/evidence/phase2-sync/vscode-host.json`):
  - **Setup:** the installed VS Code 1.144.1 runs under Xvfb with a fresh profile, using its built-in TypeScript providers.
  - **Checks:** cross-file definition from a line with astral characters (code points ↔ UTF-16) and references across two files; symbols from an unsaved editor change, reported dirty; diagnostics.
  - **Agent run:** a run through the real Python service in which the scripted MOCK model calls `code_intel`, the service sends `ide_request`, and the stored tool result has `source: vscode`.
  - **Found in the real host:** TypeScript answers in-file only until its project loads. It reports diagnostics only for files shown in an editor, so `language.js` now adds a note saying an empty list is not proof of no errors.
  - **Not driven:** the webview panel and its modal "Authorize run" dialog.
- **I06 ranking** (`benchmarks/ranking_eval.py`, 40 hand-annotated queries in `benchmarks/ranking_queries.json`, corpus = CPython 3.12.16 stdlib, 626 files; evidence `docs/evidence/phase2-ranking/ranking-eval.json`):

| Method | recall@1 | recall@5 | recall@10 | MRR | top-10 payload tokens (chars/4) | p50 ms |
|---|---|---|---|---|---|---|
| index BM25 (`index_search`), all 40 | 0.863 | 0.975 | 1.000 | 0.944 | 431 | 16.4 |
| rg-only (word matches ranked by count), all 40 | 0.388 | 0.600 | 0.725 | 0.499 | 684 | 19.3 |
| index BM25, 22 identifier queries | 0.886 | 0.977 | 1.000 | 0.943 | 370 | 3.8 |
| rg-only, 22 identifier queries | 0.682 | 0.932 | 1.000 | 0.798 | 439 | 14.8 |
| index BM25, 18 natural-language queries | 0.833 | 0.972 | 1.000 | 0.944 | 506 | 74.2 |
| rg-only, 18 natural-language queries | 0.028 | 0.194 | 0.389 | 0.133 | 984 | 33.4 |

  - **Caveats:** the queries were written by the same agent that annotated them, so annotation bias is possible; one corpus only. The query set was fixed before measuring. It is not a product-wide claim.
  - **Not done:** no rank fusion (symbols, imports, open files) is built yet (§10.3). No embedding retrieval exists, so none is enabled by default.

## Gaps
- macOS/Windows: the full suite passes on the CI matrix (run 48305849304), including poll mode. Native notifications (FSEvents/ReadDirectoryChangesW) are not implemented; poll mode plus VS Code file events is used.
- Live cache-hit measurement (live provider runs are operator-run).
- Python and JS/TS headless LSP servers are not installed. The VS Code path covers JS/TS, and Python providers need a Python language extension in VS Code.
- Retrieval rank fusion (§10.3).
