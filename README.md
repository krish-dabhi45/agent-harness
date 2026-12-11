# Agent Harness 0.2.0 — IDE engineering preview

> **Interactive CLI (ADR-0015):** run `agent-harness` without a task for a multi-turn terminal conversation with streaming output, approvals, cancellation, steering, resume, `/diff`, `/undo`, `/usage` and attachments. Install, credentials, profiles and commands: [`docs/cli.md`](docs/cli.md).

> **0.3.0.dev0 (in progress):** the CLI now runs through the same Service, policy and workspace lock as the IDE and is **read-only by default** (`--mode edit` to allow writes). New: providers from `OPENAI_BASE_URL`/`ANTHROPIC_BASE_URL` + keys with model discovery (`--list-models`; see `docs/providers.md`), `--max-tokens`, `--execution sandbox` (bubblewrap + seccomp + cgroup limits, no network; ADR-0005), action journal with `--recover`, `--undo` of agent-owned edits, `edit_file`, verifier pinning and repair limits, structured error codes, best-effort secret redaction, `--probe`. Migration notes: `docs/decisions/ADR-0002-shared-service-policy.md`; status and evidence: `PROGRESS.md`; changes: `CHANGELOG.md`. Sections below describe v0.2 unless noted.

Continuation of 0.1.0, not a replacement orchestration framework. Python owns the model loop, tools, persistence, indexing, execution policy and verification. The dependency-free JavaScript code is only a VS Code host/webview bridge. No TypeScript build step, LangChain or provider agent framework.

## Installation (Linux, local VS Code)

Python >=3.12, ripgrep and VS Code desktop are required. The Python test suite was run with Python 3.13.5 on Linux. The extension targets VS Code 1.90+, but the actual VS Code extension host and GUI have not been run in this environment.

```bash
cd agent-harness-v0.2
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[providers,test]'
python -m pytest -q
node --test ide/vscode/bridge.test.js
```

Start VS Code from a shell that has API credentials in its environment. Do not enter them in the webview, put them in settings, or store them in the target repository. Restart VS Code fully if it was already running with an old environment.

```bash
read -rsp 'OpenAI API key: ' OPENAI_API_KEY; echo; export OPENAI_API_KEY
read -rsp 'Anthropic API key: ' ANTHROPIC_API_KEY; echo; export ANTHROPIC_API_KEY
# Optional, only if enabling web search:
read -rsp 'Brave Search API key: ' BRAVE_SEARCH_API_KEY; echo; export BRAVE_SEARCH_API_KEY
mkdir -p "$HOME/agent-test-workspace"
code --extensionDevelopmentPath="$PWD/ide/vscode" "$HOME/agent-test-workspace"
```

In the Extension Development Host, open User Settings and set `agentHarness.python` to the absolute path of the installed Python virtualenv interpreter (run `printf '%s/.venv/bin/python\n' "$PWD"` from the harness directory; do not resolve the venv symlink to the system interpreter). Optional machine-scope settings `agentHarness.openaiModel` and `agentHarness.anthropicModel` prefill exact model IDs. The model ID can also be entered in the panel. No model name is assumed.

Open the Command Palette and select **Agent Harness: Open**. Select provider/model, enter a task, and leave execution disabled initially. Read-only is the default (workspace writes require opt-in). Save unsaved buffers before executing. A modal confirmation authorizes sending relevant workspace content to the provider and, if selected, workspace writes, external search and command execution. Selecting both providers means either can be selected per run; no cross-provider replay or automatic failover yet.

Suggested first task: `Inspect this repository and explain the implementation of its entry point. Do not modify files.` Next, on a disposable workspace, enable writes and ask for a small Python module. For verification enable a command backend and enter an operator-defined JSON argv such as `["python", "-m", "pytest", "-q"]` (ensure the selected execution environment has the dependencies). A pass certifies only the specified check, not total task correctness.

The extension is source, not a marketplace or VSIX release. Node syntax checks and a real Node→Python transport test passed. No GUI test has been run.

## Execution policy

- `disabled`: no command tool or verifier. File writes only if authorized. Completion without checks is `unverified`.
- `docker`: explicit pre-existing image, no pull, network disabled, read-only container root, limits and workspace bind mount. Docker backend retained from v0.1, not exercised in this environment. It is not a certified hostile-code sandbox.
- `trusted-local`: full host user permissions; explicit opt-in. Environment filtering is not isolation. Never enable for untrusted repositories. No automatic fallback from Docker.

File tools check relative paths, common secret paths, symlinks and expected SHA-256. These are best-effort guards, not an OS-level adversarial boundary. External processes can race file checks. Agent commands can bypass these Python file guards. State is stored outside the target workspace; transcripts and index contain potentially sensitive source. Do not index a repository containing data you cannot send to the chosen API. No generalized secret scanner, ignore-file policy, redaction, encryption-at-rest, or secure multi-tenant separation is implemented. Do not open the whole home directory as a workspace.

## Architecture and protocol

```
VS Code webview -> extension host -> private stdio JSON lines -> Python IDE service
    -> existing kernel -> OpenAI / Anthropic adapters -> model API
    -> tool registry -> code index / workspace / optional commands / Brave
    -> SQLite checkpoints and journal
```

No listening server, shared HTTP token or open port. Linux `flock` prevents a second service using the same workspace/state path. It does not lock external editors, CLI invocations, other state directories, or all host processes. One active run per service. Service is single-workspace and Linux/POSIX-oriented. Every input is a JSON object with `id` and `op`; replies echo `id`. Example:

```json
{"id":1,"op":"hello"}
{"id":2,"op":"start","provider":"openai","model":"YOUR_MODEL_ID","task":"Inspect repository","allow_write":false,"execution":"disabled"}
{"id":3,"op":"cancel"}
{"id":4,"op":"inspect","run_id":"RUN_ID"}
```

`start` also accepts `images` (one workspace-relative PNG/JPEG/WebP file), `web_search`, `docker_image`, `confirm_execution`, `verify` (argv), `pause_after_turns`. `resume` accepts the paused `run_id`, identical provider/model/backend/image/write/web policy, and optional new pause limit; task/verifier/images come from checkpoint. Replies include run ID, then `run_event` messages (text deltas, tool completion, timings, verification), then `finished`. Only safe paused checkpoints are resumable; crashed mid-mutation runs need workspace inspection. This preview does not continue a completed conversation across runs. No diff approval UI, editor-buffer integration or inline completions.

Manual protocol invocation:

```bash
agent-harness-ide --workspace "$HOME/agent-test-workspace"
```

`agent-harness --help` lists the CLI. Since 0.3.0.dev0 the CLI uses the IDE Service, so both expose the same tools (including index tools) under the same policy.

## Incremental context index

`index_search(query)` uses SQLite FTS5 lexical ranking across supported text/code file types. `find_symbol(name)` extracts Python function/class definitions using AST. Before each index lookup, enumerate eligible files and compare content SHA-256, rebuild rows only for changed files, and remove deleted or no-longer-eligible files transactionally. Full scan/hashing still happens; not a file-watch implementation. No LSP, cross-language symbol graph, embeddings or dependency ranking yet. Hidden directories, common build directories and symlinks are skipped. Gitignore is not honored by this index yet; don't assume ignored files are excluded. Limit 10,000 candidate files, 64 MB aggregate bytes, 1 MB/file; exceeding snapshot limits preserves prior index and returns error. Invalid/oversized text files are excluded and stale rows removed. Synthetic benchmarks in `index-benchmark-results.json`.

## Dependency recovery (operator-approved offline wheels)

The default is no installation. For a disposable trusted-local environment only, create `capabilities.json` in the extension global storage directory (typically `~/.config/Code/User/globalStorage/local-harness.agent-harness-preview`; actual path depends on VS Code distribution/profile). For manual service use it is the `--state-dir` directory. Example **template**, not an approved dependency:

```json
{
  "image_tool": {
    "entrypoint": "some-tool",
    "smoke_args": ["--version"],
    "wheels": [
      {"path": "/absolute/operator/wheelhouse/some_tool-1.0-py3-none-any.whl", "sha256": "REPLACE_WITH_VERIFIED_64_HEX_DIGEST"}
    ]
  }
}
```

The operator must select and review all wheels including transitive dependencies and verify their hashes against a trusted source. `sha256sum` can compute a local digest but is not proof of provenance. Every wheel must live outside the target workspace. When `run_capability(capability, argv)` is selected, the resolver copies and hashes wheels, creates a separate venv, uses pip with no index/no deps/hash requirements, checks dependency closure, smoke-tests the approved entrypoint and executes the requested command. Later calls reuse the environment. This is a recovery route, not automatic interception of arbitrary missing terminal commands. Cache is operator-trusted; it is not re-attested against malicious host modification each run. Wheels may execute arbitrary code and the venv is not an OS sandbox. Network is not OS-blocked in trusted-local mode. No online discovery/download, apt/npm acquisition, Docker installation, dependency policy approval UI, or Windows support yet. The actual test uses a generated local fixture wheel, not a real external imaging package.

## Validation and next gates

```bash
PYTHONPATH=src python -m pytest -q
node --test ide/vscode/bridge.test.js
PYTHONPATH=src python benchmarks/local_dispatch.py
PYTHONPATH=src python benchmarks/index_refresh.py
```

See `test-results.txt`, `ide-test-results.txt`, `benchmark-results.json`, and `index-benchmark-results.json`. Offline fixture model responses are scripted; local file operations, SQLite updates, subprocesses, verification, actual wheel installation and stdio transport are real. Both providers' wire-shape tests use mocks, not a live API. Brave search mock and multimodal byte transport are preserved, not live tested. No browser fetch/automation, Android perception, agent-generated app, context compaction, or competitor benchmark is implemented/verified. Docker, actual VS Code host, live models, Brave credentials and model IDs are missing in the test environment. No production readiness or competitive superiority claim.

Next milestones: live multi-turn provider runs; actual VS Code extension-host smoke test; OS-level sandbox and isolation tests; web fetch and browser tools; file-watcher-driven indexing and LSP; context compaction with provider-safe history; application capability and comparative evaluation.
