# ADR-0014: Live NVIDIA qualification and execution-prerequisite slices

- **Status:** accepted for the scope below (operator directive ADR-0014, 2026-12-10). It changes no earlier ADR. ADR-0013
  is not rewritten: it implemented the endpoint compatibility amendment only; it did not close T01, Q03, Q07, Q08, P5 or K07.
- **Baseline reproduced:** 242 passed, 9 skipped, exit 0; Node 4/4 (`docs/evidence/adr0014/baseline-*.txt`). An additive,
  behaviour-neutral sandbox edit (new parameter defaulting to empty) was saved while that run was in progress.
- **Final:** 254 passed, 17 skipped (live tests: run separately, see §1a), exit 0; Node 4/4.

## 1. Live qualification: first state BLOCKED (no credentials); executed later, see §1a

- **Credentials:** `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `AGENT_HARNESS_LIVE*` are not set in this agent's environment
  (presence checked, no values read). No key was requested in chat.
- **Authenticated NVIDIA requests executed: 0.** No inference, no token use, no spend.
- **CLI discovery** (`agent-harness --list-models --provider openai` with the NVIDIA base URL): exit 2, "OPENAI_API_KEY is
  not configured", before any request (`cli-list-models.txt`).
- **Listing investigated:** one unauthenticated `GET https://integrate.api.nvidia.com/v1/models` (no credentials, no
  data): HTTP 200, 33 models, `thinkingmachines/inkling-2-small` listed exactly, entry has no limit fields, response
  carries `x-request-id` (`models-probe.json`). The existing exact-id validation therefore works for this endpoint once
  authenticated; nothing was bypassed. The page docs still do not mention `/v1/models`.
- **Documentation re-read (2026-12-10):** API reference unchanged versus ADR-0013 (updated 2026-12-09). The
  `/modelcard` URL is a JavaScript shell; the `.md` overview, the Hugging Face card and thinkingmachines.ai card were read.
  Context: "up to 1M tokens" / "Context Length: 1,048,576 tokens" (advertised capacity). Completion limit: `max_tokens`
  ≤ 131,072 including reasoning (per request). No tokenizer, no per-image token cost, no rate limits, quotas or prices
  are stated anywhere; trial use is under the NVIDIA API Trial Terms (PDF not read). Whether `reasoning_tokens` is
  inside `completion_tokens` is not stated.

**Qualification suite** `tests/test_live_nvidia.py` (opt-in, marker `live`), using the existing kernel, Service,
tools, provider adapter, artifact store and context fitting. It requires an explicit aggregate ceiling
(`AGENT_HARNESS_LIVE_TOKEN_CEILING`; no default spend) and uses the proposed settings (completion cap 2,048, reasoning
medium) unless the operator overrides them. Tests, in priority order, each reserving its cap first:

| # | Test | Path | Cap |
|---|---|---|---|
| 1 | model discovery through the CLI, exact id | CLI + `models.list_models` | 0 |
| 2 | text, SSE, final usage chunk, first-token latency, reservation | kernel | 4,000 |
| 3 | guaranteed budget refuses without a bound (no request sent) | kernel | 0 |
| 4 | multi-turn coding task: pause after turn 1, resume refused for another model, resumed, sandboxed protected verifier | **Service** + kernel | 24,000 (14,000 before the §1a measurement) |
| 5 | tool calls, multi-call correlation (recorded as exercised or not), continuation | kernel | 6,000 |
| 6 | native images: five screenshots read, ≤4 outbound parts, a request with exactly 4, replacement, answer | kernel | 12,000 |
| 7 | structured output (`json_schema`), validated independently with jsonschema; endpoint capability, not harness | direct SDK | 2,548 |
| 8 | long session: local pruning, then continuation and correct answer | kernel | 10,000 |

Total caps 58,548: with the proposed 32,768 ceiling, tests 7–8 (and 6 if earlier tests use their full caps) will be
BLOCKED by the ceiling, not passed. Raising the ceiling is the operator's decision. Each test writes one JSON line
(LIVE_API / MOCK_PROVIDER / BLOCKED) with endpoint, requested and returned model, UTC times, run id, per-request HTTP
status, sanitized request id, SDK retries, first-token and total latency, usage, `max_tokens` and `reasoning_effort`
sent, image parts, estimate versus reported input, tool calls, verifier outcome and outcome. No credentials, headers,
prompts or reasoning text. Ordinary test runs write nothing.

Without credentials: 8 skipped (`live-blocked.txt`). **Rehearsal (MOCK_PROVIDER, not qualification):** against a
scripted local server following the documented contract (SSE, empty-choices usage chunk, reasoning deltas, 422 above
four images; `rehearsal_server.py`), 8/8 passed after fixing three defects the rehearsal exposed in the suite itself
(state dir inside workspace; wrong database file; strict reservation refusing four images under its cap). The
rehearsal token numbers are the mock's and mean nothing.

## 1a. Live run (operator supplied the key in chat on 2026-12-10 and asked for the test)

The key was held only in a mode-600 scratch file outside the repository for the duration of the runs and then deleted;
evidence and repository were checked for it (none). The operator should rotate it (it is in the conversation history).

| Test | Result (LIVE_API) | Tokens | Notes |
|---|---|---|---|
| 1 discovery through the CLI | passed | 0 | exact id listed; authenticated CLI exit 0 |
| 2 text, SSE, final usage chunk | passed | 1,156 | answer "pong"; usage chunk with empty choices; first token 9.3 s |
| 3 guaranteed budget refusal | passed | 0 | blocked, no request sent |
| 4 coding via Service, pause/resume, protected verifier | failed, failed, **passed** | 12,563; 23,989; 10,115 | see below |
| 5 tool correlation | passed | 2,651 | two calls in one turn, answer 42 |
| 6 images | passed | 9,748 | outbound parts 0,1,2,3,4,4; 1 replacement; answer blue; no 422 |
| 7 structured output (endpoint, direct SDK) | passed | 323 | json_schema validated by jsonschema; 273 reasoning tokens |
| 8 pruning continuation | blocked (ceiling), then **passed** | 6,489 | pruned at turn 2, answered AMBER-17; 1,024 cached tokens reported |

Totals: 32 authenticated inference requests (26 through the harness, 1 structured output, 5 diagnosis), 71,899
tokens reported by the endpoint, all HTTP 200, 0 SDK retries, 0 unknown-usage requests, 0 budget overshoot. Four
pytest sessions were used (each with the 32,768 ceiling): the second to fourth re-ran only the failed or blocked test;
the coding test cap was raised from 14,000 to 24,000 after measuring ~3,000 input tokens per request with the write tool
set. First-token latency median 2.8 s (max 44.6 s); request total median 16.4 s (max 77.6 s).

**Coding failures and the fix (source change justified by provider behaviour).** Run 1 ran out of its 14,000 cap
after a no-op edit and an ambiguous edit the harness correctly refused (CONFLICT). Run 2 (24,000 cap): the model wrote
`calc.py` as a single line holding only `add`, three times, and the final response was cut by the remaining output
allowance (`incomplete`, nothing partial executed, budget not exceeded). Diagnosis
(`live-multiline-argument-diagnosis.txt`): asked to write a given 5-line file through `write_file`, the endpoint returned
`content` cut at the first newline, streaming and non-streaming; asked for the same text as a plain reply, it was exact;
the client received the whole call in one fragment, so stream assembly is not the cause. Whether the model or the
server's tool-call parser drops the text cannot be told from the client. With the content as an array of lines, both
modes were exact. Change: `write_file`, `edit_file` and `apply_patch` accept `content_lines` / `old_lines` / `new_lines`
(joined with newlines; `content_lines` end with one; items with line breaks refused); `--line-arguments`
(`line_arguments`, part of the policy) offers only the array form. Run 3 with it: passed in 3 turns (one `edit_file`
fixed both functions; verifier `checks_passed`, exit status only; resume under another model refused).

**Budget and usage, measured.** Reported usage is consistent: per run input + output = tokens used; reasoning ≤
completion; structured `total_tokens` = prompt + completion. Estimate versus reported input: unanchored first requests
n=7, actual/estimate median 1.40 (1.39–1.43): the chars/3 estimate **under-counts by about 40 %** on this endpoint, so
an estimate-based reservation can overshoot on a run's first request. Anchored requests (last reported usage + delta)
n=14, median 1.00 (0.90–1.01). Images: the 2,000-token per-image estimate against ~150 measured per 16×16 PNG; real
screenshot cost not measured. Not changed: the estimate constant applies to every provider; the measurement is
recorded for the operator's budget decision.

## 2. Budget enforcement (K07)

- **Guaranteed mode** (`--strict-tokens guaranteed`, protocol `strict_tokens: "guaranteed"`): a request is sent only
  when the provider counts its input (OpenAI Responses, Anthropic count APIs); otherwise the run stops `blocked`, not
  sent. No tokenizer is assumed for any model. The output side relies on the server enforcing `max_tokens`. On this
  endpoint guaranteed mode always refuses (no count API); `--strict-tokens` (estimate reservation, ADR-0013) remains,
  labelled, and can overshoot.
- **Measurement:** every request records `estimate` (what fitting/reservation used), `chars_estimate` (pure heuristic),
  reported `input`, `tokens`, `image_parts`, HTTP status, request id, retries, latencies. Estimate error is BLOCKED on
  live data; the 2,000-token-per-image estimate is an assumption, not a measurement.
- **Unknown usage:** a request in flight when the run fails, times out or is cancelled is counted in
  `tokens_unknown_requests` (never 0 tokens). SDK retries are recorded per successful request (`retries`); failed
  attempts report no usage (whether the endpoint bills them is not documented). Chat endpoints make no
  context-management requests (no native compaction).
- K07 financial cost stays open: no enforceable pricing or spend authorization exists.

## 3. Execution prerequisites (next slices, original dependency order)

| Item | Before | Slice implemented | Remaining |
|---|---|---|---|
| T01 | single-file guarded edits; per-action undo | `apply_patch`: all preconditions (paths, protection, SHA-256, exact single match) checked before any write; in-memory rollback if a write fails; manifest journaled (effect `file_patch`, JSON in the existing `path` column, no schema change); reconcile NOT_APPLIED/APPLIED/UNKNOWN; undo of the whole manifest. Excluded from the policy fingerprint (grants nothing beyond `write_file`). | regex search, process tools, IDE WorkspaceEdit |
| Q03 | detection at finish only | digest check after every tool batch; protected and pinned verifier paths re-mounted read-only inside sandboxed commands (bubblewrap) | trusted-local/docker: detection only; absent paths cannot be bind-mounted |
| Q07 / P5.3 back end | no approval flow | `--approve-tool TOOL` (policy); the kernel pauses before journaling or executing a gated batch (`APPROVAL_REQUIRED`); decision only via Service `resume` with `approval` (CLI `--resume ID --approve/--deny`); durable across Service restarts; denied calls return DENIED to the model | IDE webview UI (P5.3), per-call decisions |
| Q08 | digests vs SHA256SUMS only | finalizer reports manifest ownership from git (committed / modified / untracked) in the verdict | 5 evidence manifests uncommitted; commit needs operator authorization |
| K07 | §2 | §2 | cost |

## 4. Other

- **Impeccable licence:** ehmo/platform-design-skills MIT licence fetched at commit `38dad6e1…`, vendored unmodified
  (`benchmarks/third_party/platform-design-skills-LICENSE`, sha256 `1126322e…`) and included in the package; its
  copyright line has no holder name. New package digest `tree:6896c549…42e0` (two identical builds); supersedes ADR-0013.
  The operator catalog was not changed.
- **A/B 001:** pre-registration completed as a draft with the plan §16.1 rubric; not registered (OPEN: reviewers,
  verifier author, package name, physical device, spend; PROPOSED values need acceptance).
- **Device:** CPH2471 untouched. Build readiness reproduced on the fixture emulator: exit 0, checks_passed (exit status only), screens 7/7, transitions 100 %, all ground-truth rules, lifecycle and app effects (`build-readiness.json`; scripted model, pre-existing project).
- **Process note:** the local rehearsal server (127.0.0.1:18765) was started detached and could not be stopped from this
  session (process-kill commands are blocked by a hook); the operator can stop it with `pkill -f rehearsal_server.py`.

## 5. Gate for application generation: NOT MET

Missing: IDE approval UI (P5.3; CLI path exists); remaining T01 items
are not required for generation, but project-dependency installation (DEPS-PROJECT, P1.6 egress) limits stacks to
SDK-only; budget policy is estimate-only on this endpoint (accepted or not by the operator); protected functional grader
for the A/B task not written; target environment (emulator proposed; physical device not authorized); A/B 001 not
registered.
