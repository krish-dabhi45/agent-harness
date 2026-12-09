# ADR-0006: Provider endpoints, model discovery, token budget, D10 result, platform support

- Status: accepted. Maintainer direction (2026-12-09): providers are OpenAI-compatible or Anthropic; the operator supplies base URL and API key locally; the agent fetches the endpoint's models; live tests capped at 1M tokens per provider; target Linux, macOS and Windows.

## D03 — models and credentials (resolved: no IDs in the repository)
- Configuration only through the process environment (never chat, settings files or the repo): `OPENAI_API_KEY` + optional `OPENAI_BASE_URL`; `ANTHROPIC_API_KEY` + optional `ANTHROPIC_BASE_URL` (the official SDKs' own variables).
- Base URL rules: `https` required; plain `http` only for `localhost`/`127.0.0.1`/`::1`; credentials or query strings in the URL are rejected. Stored/displayed form strips both.
- API flavour for `openai`: Responses API when the host is `api.openai.com`, Chat Completions for any other host (what OpenAI-compatible servers implement). Override: `AGENT_HARNESS_OPENAI_API=openai-responses|openai-chat`.
- Model discovery: `GET {base}/models` via the SDK (`client.models.list()`, auto-paginated). Exposed as Service op `models`, CLI `--list-models --provider P`, VS Code "Load models from endpoint". A run is refused unless its model id is in that list. Recorded per model: `id`, plus `display_name`/`max_input_tokens`/`max_tokens` (Anthropic) or `owned_by` (OpenAI) when the endpoint returns them. Nothing else is assumed (no context sizes, prices or capability flags invented).
- Endpoint pinning: each run stores its endpoint; resume against a different endpoint is refused.
- Retries: SDK `max_retries=2` (429/5xx/connection, honours `Retry-After`); the harness adds none. Errors are reported as categories (`auth`, `permission`, `not_found`, `bad_request`, `request_too_large`, `rate_limited`, `overloaded`, `server`, `timeout`, `connection`) with HTTP status, never the provider message.

## Token budget
- `max_tokens` run budget (Service/CLI `--max-tokens`): counted from provider usage (OpenAI Responses `input_tokens+output_tokens`; Chat `prompt_tokens+completion_tokens`; Anthropic `input_tokens+output_tokens+cache_creation_input_tokens+cache_read_input_tokens`).
- Before each call the output cap is lowered to the remaining budget; the run stops at the budget. A single request's input can overshoot by at most that request's input size (reported).
- Usage missing from a response is recorded as unknown (never 0); with a budget set the run stops `blocked`.
- Live smoke tests (`tests/test_live_providers.py`, marker `live`, opt-in `AGENT_HARNESS_LIVE=1`, model via `AGENT_HARNESS_LIVE_<P>_MODEL`): ceiling 1,000,000 tokens per provider per pytest session, ≤200,000 per run.

## D10 — redaction overhead (resolved by measurement, no approval needed)
Redaction prefilters were reduced to six gate substrings per text (specific hints only when a gate occurs). Same-process interleaved A/B (`benchmarks/ab_read_dispatch.py`, 3×5,000 samples, warm 100-line read): p50 +5.9 to +6.8 %, p95 +4.7 to +6.0 % vs v0.2 — under the 10 % threshold. Evidence: `docs/evidence/phase2/d10-ab-read-dispatch.jsonl`. Separate-process runs on this host vary by >2× between runs and are not used for regression decisions.

## Platform support
| Capability | Linux | macOS | Windows |
|---|---|---|---|
| Kernel, providers, file tools, journal, CLI, IDE service | yes (tested here) | code paths portable, **not executed** | code paths portable, **not executed** |
| Workspace lock | `fcntl.flock` | `fcntl.flock` | `msvcrt.locking` |
| State dir default | `$XDG_STATE_HOME` or `~/.local/state/agent-harness` | `~/Library/Application Support/agent-harness` | `%LOCALAPPDATA%\agent-harness` |
| Command execution: `sandbox` | bubblewrap+seccomp+cgroup (verified) | refused: not implemented (Seatbelt backend pending, needs a Mac to verify) | refused: no sandbox |
| Command execution: `trusted-local` | yes (not isolation) | yes (not isolation) | yes (not isolation); tree kill via `taskkill /T /F` |

Portability changes: `O_BINARY` on Windows reads (text mode would corrupt content hashes), `O_NOFOLLOW` where available plus symlink **and junction** refusal, drive/root-relative Windows paths rejected, process-tree kill per OS, Windows startup environment variables (`SYSTEMROOT`, `PATHEXT`, …; no credentials) in allowlists, venv `Scripts\*.exe` for the capability resolver.

Verification status: only Linux was executed. `.github/workflows/ci.yml` runs Ubuntu/macOS/Windows × Python 3.12/3.13 once a remote exists. Known: the protected v0.2 test `test_path_validation_and_conflict` creates a POSIX symlink to `/etc/passwd`; on Windows without Developer Mode symlink creation fails — reported, not modified.
