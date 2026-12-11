# Providers

The harness talks to two provider kinds through their official Python SDKs. It has no built-in model IDs.

| `--provider` | Endpoint | API used | Key variable | Base URL variable |
|---|---|---|---|---|
| `openai` | `api.openai.com` (default) | Responses | `OPENAI_API_KEY` | `OPENAI_BASE_URL` |
| `openai` | any OpenAI-compatible server (vLLM, Ollama, LiteLLM, OpenRouter, a gateway, …) | Chat Completions | `OPENAI_API_KEY` | `OPENAI_BASE_URL` |
| `anthropic` | `api.anthropic.com` (default) or compatible | Messages | `ANTHROPIC_API_KEY` | `ANTHROPIC_BASE_URL` |

Override the OpenAI API flavour with `AGENT_HARNESS_OPENAI_API=openai-responses` or `openai-chat`.

## Setup (local shell; never paste keys into chat or the IDE panel)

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

## Rules enforced
- Base URL must be `https` (plain `http` only on localhost); no credentials or query string in the URL.
- The model must appear in the endpoint's `/models` list, or the run is refused.
- A run is pinned to its endpoint; resuming against another endpoint is refused.
- SDK retries: 2 (429, 5xx, connection; `Retry-After` honoured). Errors are reported by category + HTTP status only.
- `--max-tokens N` stops the run at N tokens of reported usage; if the endpoint returns no usage, the run stops instead of guessing.
- Tested here only against mock HTTP transports with the real SDKs; live runs: `tests/test_live_providers.py` (see its docstring).

## Prompt caching
- **OpenAI Responses:** caching is automatic. The harness adds `prompt_cache_key` = run id, only when the base URL is `api.openai.com`.
- **Anthropic Messages:** the harness adds top-level `cache_control: {"type": "ephemeral"}`, only when the base URL is `api.anthropic.com`.
- **Other endpoints:** other base URLs and the Chat Completions adapter get no caching parameters.
- **Usage:** cached-token usage fields are recorded as reported.
- **Not measured:** hit rates have not been measured; they need live runs. Details: ADR-0009.

## Context window and max output (how they are found)

Resolved once per run, in this order; the source is shown in the run reply and stored in the run:
1. `--context-window N` / `--max-output N` (IDE protocol `context_window` / `max_output`) — `source: operator`.
2. The endpoint's own model list (one `GET /models` call, cached per service): `max_input_tokens` (Anthropic),
   `context_window` (DeepSeek, Groq), `context_length` (OpenRouter), `max_model_len` (vLLM), `max_context_length` (Mistral),
   `inputTokenLimit` (Gemini native); output from `max_output_tokens`, `max_completion_tokens`, `max_tokens`,
   `outputTokenLimit`, `top_provider.max_completion_tokens` — `source: endpoint:<field>`.
3. Otherwise 128,000 tokens — `source: assumed_default`. OpenAI's `/v1/models` publishes no limits, so OpenAI models land here unless overridden.

During the run, see `docs/decisions/ADR-0007-session-compaction.md`: input budget = window − max output − 5 % safety;
above 75 % of it the harness uses provider-native compaction where available, otherwise provider-validated pruning of
earlier tool outputs; originals stay in the append-only transcript and are retrievable with `history_list`,
`history_get` and `history_read`. If the request still cannot fit, the run pauses with `CONTEXT_BUDGET_EXHAUSTED`.

Known limit: Ollama's OpenAI-compatible endpoint publishes no limit and silently truncates long prompts instead of
rejecting them (its runtime window defaults to a few thousand tokens). Set `--context-window` to the server's `num_ctx`.

## Endpoint request limits, reasoning and strict token reservation (ADR-0013)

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
