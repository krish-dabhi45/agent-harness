# Interactive CLI (ADR-0015)

The `agent-harness` command is a terminal client of the same Service the VS Code extension uses: the same policy,
workspace lock, journal, approvals, budgets and state. Without a task argument on a terminal it starts an interactive
conversation. With a task argument it runs that one task and exits (unchanged one-shot behaviour).

## 1. Install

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
(`docs/evidence/adr0015/install/clean-install.txt`).

## 2. Configure the model (credentials stay local)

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

## 3. Start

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

## 4. Conversation, approvals, cancellation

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

## 5. Commands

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

## 6. Skills

Design skills are offered only after operator approval, which records the directory's tree digest; a changed file
invalidates it. Scripts in skills are never executed (`skill_read` returns text).

```bash
python -m agent_harness.skills approve ~/.local/share/agent-harness/skill-packages/ui-ux-pro-max
python -m agent_harness.skills list
```

## 7. Devices, audits, app development

- `/devices grant SERIAL PACKAGE [install]` (or `--device SERIAL --device-app PACKAGE [--device-install]`) gives the
  agent the `device_*` tools for exactly one app on one device: screen reads (Maestro), taps, typing, Back, launch,
  `device_audit` (autonomous exploration, state graph, screenshots, PRD) and, with `install`, `device_install` of a
  build of that package from the workspace. Put `device_install` under `--approve-tool` to confirm each install.
- Destructive, paid or external actions are not executed during audits unless their labels are allowed with
  `--device-allow REGEX`.
- One-shot audit without a model: `agent-harness --audit --device SERIAL --device-app PACKAGE --workspace DIR`.

## 8. Where things are

- State (per workspace): `~/.local/state/agent-harness/ide/<workspace-id>.sqlite3`, with runs, transcript, action journal
  and events; `<id>-blobs/` (pre-images for undo/diff); `<id>-artifacts/` (full tool outputs, images);
  `audits/<audit-id>/` (screenshots, state graph, PRD.md).
- Approved skills catalog: `~/.local/state/agent-harness/ide/skills.json`.
- Backup: copy the state directory while no agent-harness process runs. Recovery after a crash: `/resume` (paused or
  finished runs) or `agent-harness --recover RUN_ID` (a run interrupted while executing tools; reconciled by content
  hashes, never replayed). Retention: nothing is deleted automatically except artifacts beyond the store quota.

## 9. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `provider error: permission (HTTP 403)` | wrong, revoked or unauthorized key; the model list loads without a key on NVIDIA, so discovery succeeding does not prove the key works |
| `provider error: auth` | `OPENAI_API_KEY` not exported in this shell |
| `model ... is not offered by ...` | wrong `OPENAI_BASE_URL` or model ID; `/model list` |
| long silence after a message | the model is reasoning (not streamed); Ctrl-C cancels |
| `response cut off at the output limit` | raise `--max-output` (reasoning counts toward it) |
| `resume must preserve tool permissions` | start with the same profile/flags as the conversation, or `/new` |
| `workspace is in use by another agent-harness process` | one Service per workspace (CLI or IDE); close the other |

## 10. Security restrictions and known limits

Inspect mode (default) never writes or runs commands. Commands run only with an explicit backend; `sandbox` is the
recommended one (no network). `trusted-local` is unsandboxed and never a fallback. Protected verifier inputs (`--protect`,
verifier argv files) are read-only inside the sandbox and any change blocks the run. `--verify-tests` requires recognized
test results; a plain `--verify` exit status is reported as exit-status only. Not done: graphical IDE polish, Windows/macOS
interactive verification, native OpenAI Responses / Anthropic live qualification (no keys), browser worker (P4.3).
