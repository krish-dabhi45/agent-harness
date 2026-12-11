# ADR-0013: Selected compatible endpoint, image cap, strict token reservation, skill packages, device

- **Status:** accepted for the scope below (operator decisions of 2026-12-10). No ADR-0013 existed in the repository before
  this one; its scope is the operator's ADR-0013 message. It extends ADR-0006 (token budget), ADR-0007 (context fitting)
  and ADR-0012 (skills) and changes no earlier ADR.
- **Out of scope / not authorized:** paid inference, live qualification, application generation, skill approval into the
  operator catalog, any operation on the attached physical device, new package origins or build egress.
- **Baseline reproduced:** 235 passed, 9 skipped (6 live provider, 3 live web), exit 0. Uncommitted since `d2fd3dc`.
- **Final:** 242 passed, 9 skipped (the same live tests), exit 0; Node 4/4 (`docs/evidence/adr0013/pytest.txt`, `node.txt`).

## 1. Endpoint contract versus the existing adapter

Source: the model overview and the API reference on build.nvidia.com, read 2026-12-10. The model-card page did not
render (JavaScript), so its content was not read. Table: `docs/evidence/adr0013/endpoint-contract.md`.

The existing `openai` provider already selects Chat Completions for any host other than `api.openai.com`, sends
`stream: true` with `stream_options.include_usage`, joins tool-call fragments by index, accepts a final usage chunk with
empty `choices`, returns tool results as `role: tool` messages, and treats `length`/missing finish reasons as incomplete
(no tool runs). No new SDK, runtime or adapter was added. Changes:

| Gap | Change |
|---|---|
| `reasoning_effort` not sendable | `--reasoning-effort V` (protocol `reasoning_effort`, 1–16 lowercase letters, value passed through; the endpoint validates it). Saved in the run's context, applied by the kernel per request, refused on resume and for adapters without it. Not set = not sent. |
| `delta.reasoning_content` | Not kept and not sent back: the documented request message schema has no such field. Reasoning is accounted through usage. |
| Image cap (four parts per request, history included, HTTP 422 above) | `--max-images N` (§3). |
| Usage kinds | `token_breakdown` (§2). Chat `total_tokens` above `prompt_tokens + completion_tokens` is billed as the larger, so reasoning counted outside `completion_tokens` would not be under-billed. |
| Native compaction | Not assumed: `native` is false for `openai-chat` (tested). ADR-0007 local pruning applies. |
| Model discovery | Unchanged: the exact id must be in the endpoint's `/models` list (prefix and case variants refused, tested). `/v1/models` is not documented for this endpoint; if it is absent, runs are refused. This is checked live first. |
| Rate limits / quota | Unchanged: SDK retries 2 (429/5xx, `Retry-After` honoured if sent), then a categorized failure without secrets. No rate numbers are documented. A 429 after retries ends the run (`failed`, not resumable); not changed here (existing test, no evidence yet that it is needed). |

## 2. Token budgeting

Four quantities, kept separate:

| Quantity | Value | Where |
|---|---|---|
| Provider context capacity | 1,048,576 tokens (documented) | `--context-window 1048576` (no documented listing publishes it) |
| Per-request completion limit | 1–131,072, including reasoning (documented) | the harness sends its own cap: adapter default 8,192 or `--max-output`, lowered to what the budget leaves; never 131,072 by default |
| Cumulative harness usage | 131,072 tokens per pilot run: proposed, pending the operator's confirmation of the total-run budget | `--max-tokens 131072` |
| Financial limit | none; no price table exists (K07 cost remains open) | — |

**Strict reservation (K07).** ADR-0006 lowered only the output cap; one request's input could overshoot. With
`--strict-tokens` (protocol `strict_tokens`, requires `max_tokens`, saved in the budgets) the kernel reserves, before each
request: input = the context estimate; if that does not fit the remaining budget, the provider's count API (Responses,
Anthropic); output cap = remaining − input. A request that cannot fit is not sent (`budget_exhausted`, "not sent").
`data.reservation` records `input`, `input_basis` (`exact` | `estimate`), `output`, `remaining`. Chat Completions servers
have no count API, so on this endpoint the basis is a character estimate (~3 chars/token, images 2,000 each), which is
**not a guaranteed bound**; any excess is recorded as `budget_overshoot`. Strict mode is opt-in so the accepted ADR-0006
behaviour and its test are unchanged.

**Accounting.** Per response, `breakdown()` maps usage to `input`, `output`, `reasoning`, `cached` in each API's own
terms: reasoning is part of output and cached is part of input (Chat, Responses), so neither is added again; Anthropic
cache reads and writes are separate from `input_tokens` and are added to input. Sums are kept in
`data.token_breakdown`; a kind a response did not report is counted in `unreported`, never as 0. Whether this endpoint
counts reasoning inside `completion_tokens` is not documented; the first live response will show it.

## 3. Image cap (ADR-0007 extension)

`max_images` is saved in the run's context (the existing provider profile). Before each request, `Kernel._limit_images`
counts image parts in the request (`OpenAIChatProvider.images`). Above the cap it replaces the oldest harness-made tool
image messages with a placeholder naming the transcript seq (`history_get`), through the same publish path and contract
check as pruning (only chosen positions change, tool call/result pairing intact). The original stays in the append-only
transcript and artifact store. User-attached images are never replaced; a task with more attachments than the cap is
refused at start, and if user images alone exceeded it the request would not be sent (paused). Tested with a mock
server that rejects more than four parts with HTTP 422: all six requests had at most four, the attached image and the
three newest screenshots were kept, and the original bytes were read back from the artifact store. The same test without
the cap fails with HTTP 422.

## 4. Skills

Reused: the ADR-0012 loader and digest approval. Nothing was written to the operator catalog.

| Package | Upstream revision | Digest | First load |
|---|---|---|---|
| ui-ux-pro-max | `95b29e8302d486bb41278b3e0d3602637d7e059a` | `tree:965dc041…78be6` (same as ADR-0012) | 18,401 chars |
| frontend-design | `c82f95bc9d46711013adb11f692bcd915f559ce0` | `tree:4a084a28…212aa` (same as ADR-0012) | 9,335 chars |
| impeccable-native-references (new, text only) | `ea6c368455ab63a77ae59aabe933fa560691c019` | `tree:9667d37d…1eb222b` | 1,069 chars |

The Impeccable package is built by `benchmarks/impeccable_native_package.py` from a clean clone at the pinned revision:
`reference/android.md`, `ios.md` and `adapt.native.md` copied unmodified, upstream `LICENSE` (Apache-2.0) and `NOTICE.md`
unmodified, plus `SKILL.md`, `ATTRIBUTION.md` and `PROVENANCE.json` written for the package (source sha256 per file,
exclusions with reasons). Excluded: the upstream `SKILL.md` (routes to the engine launcher, which downloads an executable),
`scripts/`, hooks, browser/live mode, web commands, and `audit.native.md` (its report step runs the engine). Two builds
produced the same digest. Open review item: ios.md/android.md derive from ehmo's platform-design-skills (MIT, per the
upstream NOTICE); the MIT text is not in the Impeccable repository.

UI/UX Pro Max is approved as a whole directory (89 files, scripts included) when the operator approves it; its scripts
are never executed by the skill system, and a run executes them only if its own command permission and sandbox read
paths allow it. The first matched evaluation is drafted in `docs/evaluation/skill-ab-001-preregistration.md`
(no skills versus UI/UX Pro Max); it is not registered until its open items are filled.

## 5. Device

Reused: ADB, Maestro, the device grant, audit and PRD. `adb devices -l` (read-only) shows one physical device over USB
(model CPH2471). No target package or operation is authorized, so nothing else was run on it. The emulator-based
regression suite is unchanged (its device tests are simulated).

## 6. Before live qualification (operator)

1. Configure credentials locally (`OPENAI_API_KEY`, `OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1`) and authorize
   endpoint use and a spend/token budget.
2. `agent-harness --list-models --provider openai`: is `thinkingmachines/inkling-2-small` listed exactly?
3. `AGENT_HARNESS_LIVE=1 … tests/test_live_providers.py` (see its docstring), then one budgeted run with
   `--max-images 4 --max-tokens <confirmed> --strict-tokens`, recording `token_breakdown` and `budget_overshoot`.
4. Review and approve skill directories; complete the A/B pre-registration; name the device's target package and
   permitted operations.

Application generation does not start from this ADR.
