# Agent Harness 0.3.0.dev0

> **Interactive CLI (ADR-0015):** run `agent-harness` without a task for a multi-turn terminal conversation with streaming output, approvals, cancellation, steering, resume, `/diff`, `/undo`, `/usage` and attachments. Install, credentials, profiles and commands: [`README.md#cli`](README.md#cli).

> **0.3.0.dev0 (in progress):** the CLI now runs through the same Service, policy and workspace lock as the IDE and is **read-only by default** (`--mode edit` to allow writes). New: providers from `OPENAI_BASE_URL`/`ANTHROPIC_BASE_URL` + keys with model discovery (`--list-models`; see `README.md#providers`), `--max-tokens`, `--execution sandbox` (bubblewrap + seccomp + cgroup limits, no network; ADR-0005), action journal with `--recover`, `--undo` of agent-owned edits, `edit_file`, verifier pinning and repair limits, structured error codes, best-effort secret redaction, `--probe`. Migration notes: `docs/design.md#adr-0002`; status and evidence: `PROGRESS.md`; changes: `PROGRESS.md#changelog`. Sections below describe v0.2 unless noted.

Continuation of 0.1.0, not a replacement orchestration framework. Python owns the model loop, tools, persistence, indexing, execution policy and verification. The dependency-free JavaScript code is only a VS Code host/webview bridge. No TypeScript build step, LangChain or provider agent framework.

## Installation (Linux, local VS Code)

Python >=3.12, ripgrep and VS Code desktop are required. The Python test suite was run with Python 3.13.5 on Linux. The extension targets VS Code 1.90+, but the actual VS Code extension host and GUI have not been run in this environment.

```bash
cd agent-harness-v0.2
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[providers,test]'
python -m pytest -q
node --test ide/vscode/test.js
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

`index_search(query)` uses SQLite FTS5 lexical ranking across supported text/code file types. `find_symbol(name)` extracts Python function/class definitions using AST. Before each index lookup, enumerate eligible files and compare content SHA-256, rebuild rows only for changed files, and remove deleted or no-longer-eligible files transactionally. Full scan/hashing still happens; not a file-watch implementation. No LSP, cross-language symbol graph, embeddings or dependency ranking yet. Hidden directories, common build directories and symlinks are skipped. Gitignore is not honored by this index yet; don't assume ignored files are excluded. Limit 10,000 candidate files, 64 MB aggregate bytes, 1 MB/file; exceeding snapshot limits preserves prior index and returns error. Invalid/oversized text files are excluded and stale rows removed.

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
python -m pytest -q -rs
PYTHON=.venv/bin/python node --test ide/vscode/test.js
ruff check src tests benchmarks && mypy src/agent_harness --ignore-missing-imports
python -m agent_harness.ledger .   # release status computed from the evidence files the ledger cites
```

These are the commands CI runs (`.github/workflows/ci.yml`), plus the ledger check.

Current status, measured results and open gaps are in [`PROGRESS.md`](PROGRESS.md), [`PROGRESS.md#gap-ledger`](PROGRESS.md#gap-ledger) and [`docs/requirement-ledger.json`](docs/requirement-ledger.json); evidence files are under `docs/evidence/` (checksummed with `SHA256SUMS`).

<a id="cli"></a>

## Interactive CLI (ADR-0015)

The `agent-harness` command is a terminal client of the same Service the VS Code extension uses: the same policy,
workspace lock, journal, approvals, budgets and state. Without a task argument on a terminal it starts an interactive
conversation. With a task argument it runs that one task and exits (unchanged one-shot behaviour).

### 1. Install

Prerequisites: Linux, Python 3.12+, `uv` (or pip), `bubblewrap` (`bwrap`) for the command sandbox, `ripgrep`.
Optional: Android SDK (build-tools 35, platform 35), JDK 17 and `adb` for Android builds and devices; Maestro 2.11.0
for screen reads; `node` only for the VS Code extension tests.

```bash
cd agent-harness-v0.2
uv venv --python 3.12 .venv
uv export --frozen --no-dev --extra providers --extra web --no-emit-project > /tmp/req.txt
uv pip install --python .venv/bin/python --require-hashes -r /tmp/req.txt   # exact, hash-checked versions from uv.lock
uv pip install --python .venv/bin/python --no-deps .                         # the harness itself
.venv/bin/agent-harness --help
```

This exact sequence (wheel + locked hashes in a fresh virtualenv) is what the clean-install check ran
(`docs/evidence/adr0015.json#install/clean-install.txt`).

### 2. Configure the model (credentials stay local)

Keys are read only from the environment. Never paste them into the conversation, a profile or the repository.

```bash
mkdir -p ~/.config/agent-harness && chmod 700 ~/.config/agent-harness
install -m 600 /dev/null ~/.config/agent-harness/nvidia.key
nano ~/.config/agent-harness/nvidia.key        # paste the key, save
export OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
export OPENAI_API_KEY="$(cat ~/.config/agent-harness/nvidia.key)"
```

Settings that never contain secrets go into a profile: one argument per line, loaded with `@FILE`.
The qualified NVIDIA profile (`~/.config/agent-harness/nvidia.args`):

```
--provider
openai
--model
thinkingmachines/inkling-2-small
--context-window
1048576
--max-images
4
--reasoning-effort
medium
--max-output
8192
--max-tokens
131072
--strict-tokens
reserve
--line-arguments
```

`--line-arguments` is required on this endpoint: it cuts multi-line string tool arguments at the first newline
(ADR-0014), so file tools take text as arrays of lines. `--max-tokens 131072` is a per-message budget reserved before
each request from an estimate; it can overshoot slightly (recorded as `budget_overshoot`) and is not a guaranteed
ceiling. `--strict-tokens guaranteed` refuses to send on this endpoint because it offers no input-token count.

Other endpoints: `OPENAI_BASE_URL` unset = OpenAI Responses API; `ANTHROPIC_API_KEY` = Anthropic Messages
(`--provider anthropic`). Model IDs are never assumed: list them with `/model list` or `agent-harness --provider openai --list-models`.

### 3. Start

```bash
cd ~/my-project                                    # the workspace the agent may read (and, if allowed, change)
agent-harness @$HOME/.config/agent-harness/nvidia.args --workspace . --mode edit --approve-tool write_file --approve-tool edit_file --approve-tool apply_patch
```

(`@~/…` does not work: the shell expands `~` only at the start of a word; use `@$HOME/…`.)

Add `--execution sandbox --approve-tool run_command` to let the agent run commands in the bubblewrap sandbox (no
network; workspace writable; everything else read-only), and `--sandbox-read DIR` for toolchains outside the system
directories (e.g. `--sandbox-read $HOME/Android/Sdk --sandbox-read $HOME/.local/jdk-17`).

Then type. Example session:

```
you› Remember: my project codename is BLUEFIN-7.
you› What is my project codename?
you› calc.py has a bug that makes test_calc.py fail. Fix it and run the tests.
  allow edit_file? [y]es / [n]o / [s]how full arguments: y
```

### 4. Conversation, approvals, cancellation

- Each message after the first continues the same conversation (the same run): the model receives the whole earlier
  exchange, and the conversation is saved after every step. Turn, tool-call, time and token budgets apply per message;
  `/usage` shows the per-message and cumulative totals.
- **Approvals.** Tools named with `--approve-tool` stop before any effect and show the exact call. `y` runs exactly that call,
  `n` refuses it (the model is told it was denied). Decisions are per call and bound to an approval id for that one recorded
  batch: a stale decision, one for another batch, or one whose arguments changed is refused. An approval is never a
  standing grant: the next call of the same tool asks again.
- **Typing while the agent works** queues your message. The run pauses at the next safe checkpoint (after the current
  model response and its tool batch) and your message is sent then. Nothing you type is dropped: after a cancel, queued
  text is shown back to you rather than sent.
- **Ctrl-C** cancels the running task. Running sandboxed processes are killed. An interrupted command's effect is unknown;
  the conversation then reports `recovery_required`. Check `/diff` and the workspace. Your next message continues: the
  model is told the effect is unknown, and nothing is re-run.
- **Ctrl-D** or `/exit` quits. `/resume` (latest) or `/resume RUN_ID` continues a saved conversation after a restart; start
  with the same profile and permission flags (a conversation keeps the permissions it started with).

### 5. Commands

| Command | Effect |
|---|---|
| `/help` | list commands |
| `/new` | next message starts a new conversation (new settings apply) |
| `/resume [ID]`, `/history [N]` | continue / list saved conversations of this workspace |
| `/model`, `/model list`, `/model [PROVIDER] ID` | show, list (from the endpoint) or select the model; a new model starts a new conversation |
| `/status` | model, endpoint, permissions, conversation state and its exact policy |
| `/permissions [mode M \| execution E \| approve T1,T2 \| approve none]` | show or change permissions (next conversation) |
| `/devices [grant SERIAL PACKAGE [install] \| revoke]` | `adb devices -l` and the one-app device grant (next conversation) |
| `/skills [use A,B \| none \| all]` | approved skills and which are offered (next conversation) |
| `/attach PATH` | attach an image (png/jpg/webp/gif inside the workspace; sent as an image) or a UTF-8 text/PRD file (≤200 kB; sent as text) to the next message |
| `/diff` | unified diff of every file this conversation changed (recorded pre-image vs current) |
| `/undo` | restore those files, only where the content is still exactly what the agent wrote |
| `/context`, `/usage` | context window, reported vs estimated request sizes, compactions; tokens, breakdown, budgets |
| `/cancel` | cancel the running task (same as Ctrl-C) |
| `/artifacts` | stored artifacts of the conversation and the state directory |
| `/exit` | quit |

### 6. Skills

Design skills are offered only after operator approval, which records the directory's tree digest; a changed file
invalidates it. Scripts in skills are never executed (`skill_read` returns text).

```bash
python -m agent_harness.skills approve ~/.local/share/agent-harness/skill-packages/ui-ux-pro-max
python -m agent_harness.skills list
```

### 7. Devices, audits, app development

- `/devices grant SERIAL PACKAGE [install]` (or `--device SERIAL --device-app PACKAGE [--device-install]`) gives the
  agent the `device_*` tools for exactly one app on one device: screen reads (Maestro), taps, typing, Back, launch,
  `device_audit` (autonomous exploration, state graph, screenshots, PRD) and, with `install`, `device_install` of a
  build of that package from the workspace. Put `device_install` under `--approve-tool` to confirm each install.
- Destructive, paid or external actions are not executed during audits unless their labels are allowed with
  `--device-allow REGEX`.
- One-shot audit without a model: `agent-harness --audit --device SERIAL --device-app PACKAGE --workspace DIR`.

### 8. Where things are

- State (per workspace): `~/.local/state/agent-harness/ide/<workspace-id>.sqlite3`, with runs, transcript, action journal
  and events; `<id>-blobs/` (pre-images for undo/diff); `<id>-artifacts/` (full tool outputs, images);
  `audits/<audit-id>/` (screenshots, state graph, PRD.md).
- Approved skills catalog: `~/.local/state/agent-harness/ide/skills.json`.
- Backup: copy the state directory while no agent-harness process runs. Recovery after a crash: `/resume` (paused or
  finished runs) or `agent-harness --recover RUN_ID` (a run interrupted while executing tools; reconciled by content
  hashes, never replayed). Retention: nothing is deleted automatically except artifacts beyond the store quota.

### 9. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `provider error: permission (HTTP 403)` | wrong, revoked or unauthorized key; the model list loads without a key on NVIDIA, so discovery succeeding does not prove the key works |
| `provider error: auth` | `OPENAI_API_KEY` not exported in this shell |
| `model ... is not offered by ...` | wrong `OPENAI_BASE_URL` or model ID; `/model list` |
| long silence after a message | the model is reasoning (not streamed); Ctrl-C cancels |
| `response cut off at the output limit` | raise `--max-output` (reasoning counts toward it) |
| `resume must preserve tool permissions` | start with the same profile/flags as the conversation, or `/new` |
| `workspace is in use by another agent-harness process` | one Service per workspace (CLI or IDE); close the other |

### 10. Security restrictions and known limits

Inspect mode (default) never writes or runs commands. Commands run only with an explicit backend; `sandbox` is the
recommended one (no network). `trusted-local` is unsandboxed and never a fallback. Protected verifier inputs (`--protect`,
verifier argv files) are read-only inside the sandbox and any change blocks the run. `--verify-tests` requires recognized
test results; a plain `--verify` exit status is reported as exit-status only. Not done: graphical IDE polish, Windows/macOS
interactive verification, native OpenAI Responses / Anthropic live qualification (no keys), browser worker (P4.3).

### Persistent objectives (ADR-0016)

`--objective` makes the task a persistent objective. Ordinary runs and conversations are unchanged without it.

```
agent-harness -i @~/.config/agent-harness/nvidia.args --workspace WS --mode execute --execution sandbox \
  --verify "python -m pytest -q" --objective --objective-tokens 2000000 --objective-segments 8 \
  --objective-constraint "no network access in the app"
```

- **Segments:** each segment is one run up to the per-message budgets (`--max-turns`, `--max-tokens`).
- **Automatic continuation:** after a segment stops on a budget or an output-limit cut, the harness continues only if
  all of these hold:
  - cumulative objective budget remains;
  - nothing needs you (approval, unknown effect, locked device, changed check);
  - the segment changed files or improved the check.
- **Replanning:** one segment without progress gets one replanning prompt; a second blocks the objective.
- **Completion:**
  - **verified** only when the `--verify` check passes;
  - **complete_unverified** if no check exists.

New lines in the session:

| Line | Meaning |
|---|---|
| `· provider server (HTTP 503): retry 2 in 4s (backoff)` | The kernel's retry policy. The SDK makes no retries of its own. |
| `· still waiting (model request, 40s)` | Heartbeat every 20 s while waiting on the model or a backoff. |
| `· reply cut off at the output limit; asked to continue in parts (1)` | A reply hit the output limit. The run continues at most twice, then stops as `incomplete`. |
| `! blocked: …` | The run needs you: no progress twice, a locked or disconnected device, an unknown effect, or approval. |
| `◆ objective active: segment 2 (…), N tokens, M API attempt(s)` | One line per finished segment. |

<a id="providers"></a>

### Providers

The harness talks to two provider kinds through their official Python SDKs. It has no built-in model IDs.

| `--provider` | Endpoint | API used | Key variable | Base URL variable |
|---|---|---|---|---|
| `openai` | `api.openai.com` (default) | Responses | `OPENAI_API_KEY` | `OPENAI_BASE_URL` |
| `openai` | any OpenAI-compatible server (vLLM, Ollama, LiteLLM, OpenRouter, a gateway, …) | Chat Completions | `OPENAI_API_KEY` | `OPENAI_BASE_URL` |
| `anthropic` | `api.anthropic.com` (default) or compatible | Messages | `ANTHROPIC_API_KEY` | `ANTHROPIC_BASE_URL` |

Override the OpenAI API flavour with `AGENT_HARNESS_OPENAI_API=openai-responses` or `openai-chat`.

#### Setup (local shell; never paste keys into chat or the IDE panel)

Linux/macOS:
```bash
read -rsp 'API key: ' OPENAI_API_KEY; echo; export OPENAI_API_KEY
export OPENAI_BASE_URL=https://your-gateway.example.com/v1   # optional; omit for api.openai.com
agent-harness --list-models --provider openai
agent-harness "Explain the entry point" --provider openai --model <id from the list>
```
Windows (PowerShell 7+):
```powershell
$env:OPENAI_API_KEY = Read-Host -MaskInput 'API key'
$env:OPENAI_BASE_URL = 'https://your-gateway.example.com/v1'
agent-harness --list-models --provider openai
```
Start VS Code from that same shell so the extension's Python service inherits the variables, then use **Load models from endpoint** in the panel.

#### Rules enforced
- Base URL must be `https` (plain `http` only on localhost); no credentials or query string in the URL.
- The model must appear in the endpoint's `/models` list, or the run is refused.
- A run is pinned to its endpoint; resuming against another endpoint is refused.
- SDK retries: 2 (429, 5xx, connection; `Retry-After` honoured). Errors are reported by category + HTTP status only.
- `--max-tokens N` stops the run at N tokens of reported usage; if the endpoint returns no usage, the run stops instead of guessing.
- Tested here only against mock HTTP transports with the real SDKs; live runs: `tests/test_providers.py` (see its docstring).

#### Prompt caching
- **OpenAI Responses:** caching is automatic. The harness adds `prompt_cache_key` = run id, only when the base URL is `api.openai.com`.
- **Anthropic Messages:** the harness adds top-level `cache_control: {"type": "ephemeral"}`, only when the base URL is `api.anthropic.com`.
- **Other endpoints:** other base URLs and the Chat Completions adapter get no caching parameters.
- **Usage:** cached-token usage fields are recorded as reported.
- **Not measured:** hit rates have not been measured; they need live runs. Details: ADR-0009.

#### Context window and max output (how they are found)

Resolved once per run, in this order; the source is shown in the run reply and stored in the run:
1. `--context-window N` / `--max-output N` (IDE protocol `context_window` / `max_output`) — `source: operator`.
2. The endpoint's own model list (one `GET /models` call, cached per service): `max_input_tokens` (Anthropic),
   `context_window` (DeepSeek, Groq), `context_length` (OpenRouter), `max_model_len` (vLLM), `max_context_length` (Mistral),
   `inputTokenLimit` (Gemini native); output from `max_output_tokens`, `max_completion_tokens`, `max_tokens`,
   `outputTokenLimit`, `top_provider.max_completion_tokens` — `source: endpoint:<field>`.
3. Otherwise 128,000 tokens — `source: assumed_default`. OpenAI's `/v1/models` publishes no limits, so OpenAI models land here unless overridden.

During the run, see `docs/design.md#adr-0007`: input budget = window − max output − 5 % safety;
above 75 % of it the harness uses provider-native compaction where available, otherwise provider-validated pruning of
earlier tool outputs; originals stay in the append-only transcript and are retrievable with `history_list`,
`history_get` and `history_read`. If the request still cannot fit, the run pauses with `CONTEXT_BUDGET_EXHAUSTED`.

Known limit: Ollama's OpenAI-compatible endpoint publishes no limit and silently truncates long prompts instead of
rejecting them (its runtime window defaults to a few thousand tokens). Set `--context-window` to the server's `num_ctx`.

#### Endpoint request limits, reasoning and strict token reservation (ADR-0013)

Operator settings for limits a model list does not publish; saved with the run and refused on resume:
- `--max-images N` (`max_images`, openai-chat only): at most N image parts per request, history included. Before each
  request the oldest harness-made tool images are replaced by a reference to their stored original (transcript seq,
  `history_get`); user-attached images are never replaced, and a task with more attached images than N is refused.
- `--reasoning-effort V` (`reasoning_effort`, openai-chat only): sent as `reasoning_effort` on every request; values are
  endpoint-specific. Not set = not sent (server default). Streamed `reasoning_content` is not kept or sent back.
- `--strict-tokens` (with `--max-tokens`): before each request the harness reserves its input plus its output allowance;
  a request that cannot fit is not sent (`budget_exhausted`). The input is the provider's count API when the cheap
  estimate does not fit; Chat Completions servers have no count API, so their reservation is a character estimate,
  labelled `input_basis: estimate`, and is **not** a guaranteed bound. Any overshoot is recorded as `budget_overshoot`.
- Usage per kind is summed in `token_breakdown` (`input`, `output`, `reasoning` ⊂ output, `cached` ⊂ input for
  Chat/Responses; Anthropic cache reads/writes added to input). Kinds a response does not report are counted under
  `unreported`, never as 0. Chat `total_tokens` above `prompt_tokens + completion_tokens` is billed as the larger.

NVIDIA-hosted `thinkingmachines/inkling-2-small` (API reference read 2026-12-10; nothing run live): Chat Completions at
`https://integrate.api.nvidia.com/v1`, `max_tokens` 1–131072 including reasoning, `reasoning_effort`
none/minimal/low/medium/high/xhigh/max (server default high), at most four image parts per request including previous
messages (HTTP 422 above), context length 1,048,576 tokens, `/v1/models` not documented. Pilot command (operator, local
shell, after authorizing endpoint use and budget):
```bash
read -rsp 'API key: ' OPENAI_API_KEY; echo; export OPENAI_API_KEY
export OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1
agent-harness --list-models --provider openai          # step 1: is the exact id listed?
agent-harness "<task>" --provider openai --model thinkingmachines/inkling-2-small \
  --context-window 1048576 --max-images 4 --max-tokens 131072 --strict-tokens [--reasoning-effort <value>] [--max-output N]
```

<a id="dependencies"></a>

### Dependency provisioning (operator guide)

Design and rationale: `docs/design.md#adr-0008`. Everything here is operator-controlled; the model can only choose a catalog capability and pass arguments.

#### Where things live
- **Catalog:** `<state-dir>/capabilities.json` (IDE service). It must be outside the workspace, owned by you, and not world-writable. It is loaded when a run starts in `edit`/`execute` mode with the `sandbox` or `trusted-local` backend.
- **Cache:** `<state-dir>/<workspace-id>-tools/<key>/`. Each entry holds `tool/` (venv, `node_modules` prefix or extracted archive) and `ready.json`, the manifest of every installed file with its sha256.

#### Catalog format (version 2)
```json
{
  "version": 2,
  "policy": {"online": false, "origins": ["https://files.pythonhosted.org"]},
  "capabilities": {"image.crop": ["pngcrop", "system-convert"]},
  "tools": {
    "pngcrop": {
      "install": "wheel", "executable": "pngcrop",
      "package": {"ecosystem": "pypi", "name": "pngcrop", "version": "1.0"},
      "artifacts": [{"source": "/opt/approved-wheels/pngcrop-1.0-py3-none-any.whl", "sha256": "<64 hex>"}],
      "platforms": ["any"], "smoke": {"argv": ["--self-test"], "exit": 0, "output": "self-test ok"},
      "license": "MIT"
    },
    "system-convert": {"install": "installed", "executable": "convert", "smoke": {"argv": ["-version"], "output": "ImageMagick"}}
  }
}
```

**Tool fields:**
- `install`: `installed` | `wheel` | `npm` | `archive`.
- `package.ecosystem`: `pypi` | `npm` | `archive`, matching `install`.
- `artifacts`: the complete closure. Each needs `source` (an absolute local path outside the workspace, or an https URL) and `sha256` or `sha512` (hex). `file` is optional and defaults to the URL or path basename.
- `platforms`: `any` or tags such as `linux-x86_64`, `darwin-arm64`, `win32-amd64`.
- `smoke`: `argv` (defaults to `["--version"]`), `exit`, and optional `output` text that must appear.
- `path`: archives only; the executable's path inside the archive.
- `approved`: required `true` for remote artifacts.

**Policy:**
- `online`: allows downloads at all.
- `origins`: exact `scheme://host[:port]` origins allowed for downloads. Only the maintainer-approved public origins `https://pypi.org`, `https://files.pythonhosted.org` and `https://registry.npmjs.org` (plus loopback test servers) are accepted. Redirects are followed only to listed https origins (at most 5); anything else is `NETWORK_BLOCKED`.

v0.2 catalogs (`{"name": {"entrypoint", "wheels": [{"path", "sha256"}]}}`) are still accepted.

#### Commands (operator only, never exposed to the model)
```bash
# Resolve an exact, hash-pinned closure from an index you approve; prints a tool entry with "approved": false for review.
python -m agent_harness.capabilities lock-pypi --registry https://pypi.org/simple --executable <exe> '<name>==<version>'
python -m agent_harness.capabilities lock-npm  --registry https://registry.npmjs.org --executable <exe> '<name>@<version>'
# Remove cache entries no catalog tool uses and unpublished leftovers (entries in use are skipped).
python -m agent_harness.capabilities gc --catalog <catalog> --cache <cache dir> --workspace <workspace>
```
`lock-*` contacts the registry you name, from your machine. Signatures are verified before the entry is printed. This needs `pip install "agent-harness[signatures]"`; without it, the command fails unless you pass `--no-verify-signatures`, which is recorded in the entry.
- **npm:** every artifact's registry signature must verify with a registry key valid at publish time, or the command fails (`VERIFICATION_FAILED`). The result is recorded as `"signature": {"type": "npm-registry", "keyid": …}`.
- **PyPI:** for each wheel, the index's PEP 691 JSON must list the locked sha256. If it publishes PEP 740 provenance, every attestation must verify (Sigstore) for this file, and the publisher identity is recorded for your review, e.g. `{"kind": "GitHub", "repository": "pypa/sampleproject", "workflow": "release.yml"}`. Wheels with no provenance are marked `"status": "none published"`; decide whether that is acceptable before setting `approved`. Verification fetches Sigstore's trust root over the network.

#### What the model sees
- `run_capability(capability, argv)`: resolves the capability (installed tool, verified cache, approved alternative, then provisioning) and runs it.
- `run_command(argv)`: if `argv[0]` cannot be executed and exactly matches a catalog `executable`, that tool is provisioned and the command runs once more. No other failure triggers provisioning.

| Code | Meaning |
|---|---|
| `INSTALL_REQUIRED` | Remote artifacts need approval; the error carries the proposal (source, version, digests, license) |
| `NETWORK_BLOCKED` | Origin not in `policy.origins`; nothing was downloaded |
| `NETWORK_ERROR` | Download failed or exceeded its deadline; staging removed |
| `PACKAGE_UNAVAILABLE` | Artifact missing (404/410 or missing local file) |
| `INCOMPATIBLE_PLATFORM` | Tool or wheel tags do not match this host/interpreter |
| `VERIFICATION_FAILED` | Digest mismatch, incomplete closure, unsafe archive, wrong package identity or failed smoke test |
| `DENIED` | Backend `disabled`/`docker`, or an artifact path outside approved locations |
| `TIMEOUT` | Install step or lock wait exceeded its limit |

#### Tested scope
Linux x86_64: wheels, npm tarballs and tar archives with the trusted-local and sandbox backends; lock/download against local HTTP registries.
Public registries (2026-12-09, `docs/evidence/phase3-registry.json`):
- `sampleproject==4.0.0` plus `peppercorn` 0.6 from PyPI. PEP 740 verified for sampleproject; none published for peppercorn.
- `semver@7.6.3` from npm, with the registry signature verified.
Both were provisioned and run in the bubblewrap sandbox; the second run came from the verified cache.
macOS and Windows: the CI matrix passes (run 48305849304). The sandbox backend is Linux-only, so there, provisioning was exercised with trusted-local and POSIX-shell fixtures were skipped.

**Known limitations:**
- **Provenance:** npm provenance attestations are not verified.
- **Project dependencies:** installing the target project's own dependencies is not implemented. By maintainer decision, it waits for the Phase 4 egress policy.
