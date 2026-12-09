# ADR-0007: Durable, provider-aware session compaction

- Status: accepted (maintainer approval "Revised compaction implementation approval", 2026-12-09). Implemented offline; no live provider validation.
- Code: `state.py` (schema v3), `tools.py` (artifacts, previews, observations, history tools), `providers.py` (per-provider pruning, validation, native compaction, token counting), `kernel.py` (`_fit`, `_prune`, `_redundant_reads`), `models.py`/`ide.py` (capability). Tests: `tests/test_compaction.py`, `tests/test_context_limits.py`. Benchmark: `benchmarks/compaction.py`.

## Storage (three separate records)
| Record | Table / store | Mutability |
|---|---|---|
| Original transcript | `transcript(run_id, seq, kind, item)` — every provider-native item once; native compaction outputs as `kind='compaction_output'` | insert only |
| Active provider context | `context(run_id, gen, pos, seq, item)` — rows reference transcript seqs; `item` only for a pruned variant | new generation per compaction, published atomically with compare-and-swap on `gen` (`StaleContext` otherwise) |
| Execution journal | `actions` + new columns `observation` (typed file-read identity) and `artifact` | as before (ADR-0003) |
| Artifacts | files `<db>-artifacts/<sha[:2]>/<sha256>` + `artifacts` / `run_artifacts` rows | content-addressed; temp → fsync → rename → dir fsync, then row |

`runs.data` no longer contains the history; each checkpoint appends only new items. v2 databases are migrated in place (history moved to transcript generation 0).
Images in provider items are stored once as artifacts and referenced (`ah-artifact:<sha>`), rehydrated when the context is loaded.

## Limits (explicit)
Command capture 4,000,000 bytes (tail kept, discarded byte count reported); file read 1 MB; image 5 MB; model-visible tool output 32,000 chars (preview 24,000 head + 6,000 tail with artifact reference); artifact 16 MiB each; artifact quota 1 GiB per state database (new artifacts refused and reported, never silently evicted). Retention: everything is kept; no automatic deletion exists yet.

## Redaction
Tool output is redacted before it is persisted (transcript, artifact) or delivered. Provider-native items (signatures, encrypted content) are not rewritten.

## Budget and order of operations (each model request)
1. budget = window − max output − 5 % of window; trigger = 75 % of budget; local pruning target = 55 %.
2. Estimate (last provider-measured request + appended chars/3, images 2,000 tokens); above trigger use the provider count API (`responses.input_tokens.count`, `messages.count_tokens`); Chat Completions servers have none (estimate, labelled).
3. Native: Anthropic `compact_20260112` with beta `compact-2026-01-12`, `pause_after_compaction: true`, trigger = 75 % of budget only when ≥ 50,000 (documented minimum) and the model list reports `capabilities.context_management.compact_20260112.supported`. OpenAI Responses: `responses.compact(model, input)` without `instructions`; returned window used verbatim (raw JSON) as the new context head; never pruned (`ctx.floor`). A 4xx or malformed result disables native compaction for the run; any failure falls back to pruning.
4. Pruning (provider policy): only tool outputs and harness-made tool-image messages, after the compacted head / latest Anthropic summary, before the latest model turn. Redundant file reads first (same path + revision, covered range; identical range also needs the same output hash), then oldest. Anthropic: disabled when any thinking/redacted_thinking block exists. Result must change only selected items and keep tool call/result pairing.
5. If the request still exceeds the budget: checkpoint and pause, `code=CONTEXT_BUDGET_EXHAUSTED`. Never sent, nothing protected dropped. Compaction is refused while journal intents are unresolved.
6. Provider "too long" rejection: window lowered to the rejected size, compact, retry once; second rejection → same pause.

## Protected context
Never pruned locally: the task and every user-authored or operator message; assistant turns; the latest tool results. After provider-side compaction can hide earlier messages (Anthropic: everything before a non-null summary; OpenAI: whatever the compacted window omits), the task and latest operator message are restated verbatim in the system prompt/instructions (`<protected_context>`). Messages retained before an Anthropic compaction block are kept in storage but are **not** visible to the model.

## Deferred
Model-written portable summaries, semantic history search, asynchronous compaction, cross-provider continuation, Anthropic on-demand compaction (`compact-2026-09-04`), retention eviction, OpenAI server-side `context_management` threshold mode.

## Known gaps / risks
- No live validation of either native path (M07 blocked: no keys). Shapes follow the docs and pinned SDKs (openai 2.54.0, anthropic 0.125.0) and are tested with real SDK parsing over mock HTTP.
- Anthropic threshold docs specifics (block `encrypted_content`, `compaction_delta`) were only partly confirmed verbatim; the client keeps whatever the API returns except SDK-default nulls.
- The kernel takes no user messages mid-run, so "concurrent messages" is covered as concurrent context writers (compare-and-swap) and messages appended after a compaction boundary.
