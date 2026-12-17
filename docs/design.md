# Design

Three parts: the implementation plan, the threat model, and the architecture decision records (`#adr-NNNN`).

<a id="plan"></a>

## Agent Harness — production engineering implementation specification

**Revision:** 1.0 · 2026-12-09  
**Audience:** An autonomous coding agent implementing the product; human maintainer approving decisions and releases.  
**Starting point:** supplied `agent-harness-v0.2.0.zip`, Python package `agent_harness`.  
**Status:** requirements and engineering plan, not a claim that the described future system has been implemented.  
**Normative language:** MUST = release requirement; SHOULD = default unless a documented trade-off is approved; MAY = optional extension. All numeric targets below are proposed engineering acceptance thresholds unless explicitly marked measured. The maintainer can revise targets through a recorded decision, not by silently weakening tests.

### 0. Read this first: instructions to the implementing agent

1. Read this entire specification and the repository's existing instructions. Inspect the actual source, tests, dependency metadata and working tree before editing. Never infer a feature exists from a README, file name, generated diagram or prior assistant report.
2. Preserve the v0.2 implementation and migrate incrementally. Do not overwrite user modifications, replace the project with a demo, or use Claude Code, OpenAI Agents SDK, LangGraph, LangChain, or a shell wrapper as the product's execution engine. You may use Claude Code itself to develop this product. The product must run without Claude Code installed.
3. At the beginning of each phase, write a short implementation record containing requirement IDs, files to change, risks, test commands and expected outputs. Execute the work, run tests, inspect the resulting diff and update the requirement ledger. Keep working on independent tasks if a live credential or device is missing; do not manufacture evidence or silently drop that requirement.
4. Ask the maintainer only for decisions that cannot be safely made from evidence (section 3). For safe, reversible details, choose the stated default and record it. Never request secret values in chat; configure them locally. Do not repeatedly ask questions already answered.
5. No fabricated API responses, screenshots, performance numbers, package installations, benchmark scores, or successful build claims. Mock tests must be explicitly identified. Do not weaken existing tests, hardcode a benchmark answer, modify protected verifier files, or claim full functionality from a scaffold. When a command fails, classify it, inspect evidence, attempt permitted recovery, and report remaining blockers with exact commands and sanitized output.
6. Each change is complete only when implementation, tests, documentation, security review and evidence are linked. Implement phase by phase; do not claim production release until section 19 passes. No automatic git push, publication, production deployment, payment, ad click, or destructive operation without authorization.

### 1. Product definition and scope

Build an IDE-first, general-purpose software engineering agent with a low-latency Python orchestration kernel, independent model and tool adapters, safe execution, incremental repository intelligence, web research, native vision and evidence-driven verification. It must create applications from requirements or reference applications, but app creation is a capability pack, not the sole workflow. It must also inspect, debug, refactor, test, optimize, migrate and document existing software; research current SDKs; perform terminal tasks; develop backend, data and RAG systems; and assist with automation and other authorized engineering work.

The agent must infer a suitable workflow from a user task and repository state. It should use deterministic code/search/edit/test tools wherever possible rather than spend model calls doing mechanical work. It must be able to discover a missing capability, provision an approved dependency, verify it and continue the original operation. It must never pretend to have run inaccessible tooling. For design tasks, it must produce original high-quality interfaces and functional parity where required, not just recolor or clone a reference, and demonstrate the result in the real application.

**Primary UX:** VS Code extension first (reversible editor choice; user selected IDE, not a specific vendor). A shared CLI and a documented local service protocol must use the same kernel and policy. Other IDEs and remote service interfaces can be added without rewriting the runtime. Do not ship a network-listening service in the first release without a threat model and approval.

**Non-goals:** building or training a foundation model; implementing a full compiler, browser, OS sandbox or language server from scratch; always spawning multiple autonomous agents; mandatory vector database; exact recreation of proprietary coding-agent internals; copying proprietary reference-app assets or bypassing access controls; remote multi-tenant SaaS as a prerequisite; unsupported declarations of beating competitors.

### 2. Verified baseline and migration audit

The supplied v0.2 working directory was inspected on 2026-12-09. The baseline was rerun using `PYTHONPATH=src python -m pytest -q` (16 passed in 8.26s) and `node --test ide/vscode/test.js` (1 passed, total 1.748s). Python 3.13.5 and Node v22.16.0 were present. The provider SDKs, configured OpenAI/Anthropic/Brave credentials, `docker` and `code` executables were absent in this planning environment. A Playwright Python import was discoverable; browser binaries and actual browser use were not validated. This is a source audit, not a complete security assessment or live model run.

| Existing source | Verified behavior / migration requirement |
|---|---|
| `src/agent_harness/kernel.py` | Iterative calls/results; limits of 20 turns, 100 calls, 600 s and 8 MB serialized history by default; verifier command; safe pause. No token-aware compaction, turn-level durable action reconciliation, budgeted subagents or robust continuation of completed conversations. |
| `providers.py`, `types.py` | Async OpenAI Responses and Anthropic Messages adapters; streamed text/argument deltas; raw provider output preservation, image transport. Simplistic `complete` boolean, no capability registry, no production rate-limit/failover/error taxonomy, live validation pending. Preserve protocol state; do not blindly rewrite to generic messages. |
| `tools.py` | JSON Schema, contiguous read batches, full-file UTF-8 writes with expected hash, bounded file/image inputs, rg search, Brave search, optional code index. Read/write path checks are best-effort; rg does not share the complete path-policy filter; raw exception text may contain sensitive paths/content. No structured patch engine or full secret redaction. |
| `execution.py` | argv subprocess, output tail, timeout/process-group kill; disabled, trusted-local, Docker modes. Trusted-local is not isolation. Docker is untested and directly bind mounts workspace; no automatic fallback. Need container cleanup, platform capability tests and bounded output artifacts. |
| `state.py` | SQLite WAL, runs/events tables, basic claim and checkpoint. No versioned schema or per-action durable intent/result ledger; no safe replay of unknown mutation. |
| `ide.py`, `cli.py` | Local JSON lines and Linux flock, one active IDE run, start/cancel/inspect/resume, explicit provider/model. CLI differs from IDE (default `Tools.allow_write=True`, fewer tool integrations, different policy). Unify both through a single service/policy; no privilege widening on resume. IDE line length 256 KB; transport v1. |
| `index.py` | SQLite FTS5 and Python AST functions/classes, SHA-256 file identity, deletion cleanup; scans every lookup, not watcher-based; no full gitignore, cross-language symbols, dependencies or LSP. |
| `capabilities.py` | Approved offline wheels only, hash validation, pip no index/no deps, venv, smoke test, cache. Trusted-local only, not arbitrary online discovery or OS sandbox; no cross-process cache lock/reattestation. |
| `ide/vscode/*` | JS bridge and webview; Node→Python tested, actual VS Code GUI and VSIX not validated. No true inline edit/diff flow or persistent conversation UX. |
| `tests/*`, `benchmarks/*` | Scripted model fixtures and mocked API transport; real file/process/index/wheel work. Preserve all regressions. No live model quality, sandbox adversarial, UI design or competitor scores. |

Prior measured results from the packaged JSON artifacts (not rerun for this plan): warm read p50 0.207 ms/p95 0.480 ms, four-read batch p95 1.840 ms, cold 1,000-file index 212.768 ms, unchanged full refresh p50 24.059 ms, one-file refresh 28.317 ms with 999 reused; symbol lookup p95 0.183 ms. Synthetic, local, Python 3.13.5; provider inference, network, complete IDE and/or DB overhead excluded as indicated in artifacts. These are not end-to-end baselines. Re-run with a recorded environment before comparing releases.

The prior discussion referred to `krish-dabhi45/app-factory` and its JS workflow, Android reader and verification utilities. That repository's source is not included in the supplied v0.2 tree; do not assume any specific file, API, performance number or license is verified here. If the maintainer supplies the actual repository and permits reuse, audit its commit, tests, dependencies and license before adapting any code. It is optional, not a blocker for building the core.

### 3. Requirements authority and explicit decisions

Confirmed by maintainer: Python-first; C/C++ only where useful; general-purpose rather than app-only; both OpenAI and Anthropic; IDE-primary; native model-based image understanding; web access; autonomous missing-dependency recovery within policy; high quality, low latency and reproducible comparison with Claude Code, Cursor, Windsurf and other leading agents. No selected model IDs or execution environment. The product must not depend on an entire provider agent framework.

| Decision ID | Default / state | When to ask |
|---|---|---|
| D01 IDE | VS Code first, JS-only adapter | Before adding another IDE or paid integration; no need to ask to continue existing VS Code. |
| D02 deployment | local Linux reference first; execution disabled until an isolated backend is verified; no silent trusted-local fallback | Before live commands, selecting actual sandbox/VM/container on target host, or remote deployment. Ask OS/version/architecture, RAM/CPU, isolation availability. |
| D03 models | explicit provider + exact model ID per run; no guessed names; both adapters | Before live inference ask which enabled model IDs, local credential availability and spend/token ceiling. Use fixture tests meanwhile. |
| D04 network | default deny for task tools; separately authorized provider communication and search/fetch/browser/install domains | Before external transfer, paid search, authenticated browsing or unapproved downloads. |
| D05 dependencies | approved catalog first; online candidate resolution allowed only under operator-approved source/version/hash policy | Before adding ecosystem trust roots, build scripts, system package installs or any host privilege. No sudo by default. |
| D06 data | local state, private permissions, no telemetry export; explicit retention, no private content sent outside chosen provider without approval | Before indexing sensitive repos or enabling cloud persistence/telemetry. |
| D07 reference apps | use user-provided/public authorized references, target stack decided from task | Ask for missing app links/build/device/login/requirements, rights, backend and supplied ad IDs only if needed. Never invent. |
| D08 budget | finite proposed defaults in section 6; live API spending disabled until configured | Before paid tests or competitor evaluation. |
| D09 release | Linux local, VS Code, CLI, independently tested backends; other platforms capability-gated | Ask before marketplace publishing, distribution signing, licensing or hosted multi-user deployment. |

Write accepted changes as a new `ADR-NNNN` section of `docs/design.md#decisions` with reason, alternatives, approval and impact. Missing decisions block only affected operations. The absence of a model key must not prevent offline engineering. If the user provides no answer, leave the unsafe path disabled and state the exact blocker.

### 4. Architecture and technology boundaries (REQ-ARCH)

Python >=3.12 (CI 3.12 and 3.13 initially); asyncio; validated dataclasses or Pydantic for internal contracts, JSON Schema for tool definitions; HTTPX for independent async HTTP; official `openai` and `anthropic` Python SDKs for inference only. SQLite WAL and FTS5 for local state/index; ripgrep, Git, Tree-sitter and language servers as native tools. Playwright Python and ADB for authorized browser/device automation. Node/JavaScript only for VS Code extension host, webview and tooling/tests; target apps can use any stack. Use uv and a committed reproducible dependency lock after migration; retain pip editable installation compatibility if tested. Pin transitive versions for releases, optional extras for providers, browser, language parsers and test tools; verify licenses and ABI/platform support. No mandatory OpenCV/Pillow/OCR; no external vector service or Redis/Kafka/Kubernetes prerequisite.

Architecture (logical dependencies, not one microservice per block):

```text
IDE / CLI -> private versioned service protocol -> application services
  -> task controller / kernel -> model gateway -> OpenAI / Anthropic
  -> context manager -> file policy / search / index / AST / LSP
  -> policy gate -> tool registry / dependency scheduler -> execution backends
  -> capability resolver -> isolated approved dependency store
  -> web gateway / browser / device / perception -> artifact store
  -> verification gate -> diagnostics / repair / evidence ledger
Cross-cutting: typed events, budgets, cancellation, state/checkpoints,
permissions, secrets/redaction, tracing, recovery, security tests.
```

Do not let the model gateway import IDE or shell implementation. Tools do not call the model directly except via a budgeted model-service interface for perception/summarization. Policies are enforced by host code and OS controls, not just prompt text. The IDE is not trusted to authorize itself: grants are created by trusted operator interaction and checked by service, not arbitrary model JSON. Every command, edit, web request, install, browser action, MCP call and verifier uses the policy system. Provider key material stays in the broker/control plane; task workers must not inherit it.

Target layout (migrate incrementally; no empty folders to inflate progress):

```text
pyproject.toml, uv.lock, README.md, CLAUDE.md (maintainer instructions)
src/agent_harness/
  contracts/       task, events, tool, model, policy, artifacts, errors
  kernel/          controller, loop, scheduler, budgets, cancellation, recovery
  models/          gateway, profiles, providers/openai, providers/anthropic
  context/         discovery, ignore_policy, index, watch, ast, lsp, ranking, compaction
  tools/           registry, files, patch, search, git, terminal, process, mcp
  execution/       interface, disabled, trusted_local, isolated, worker
  dependencies/    catalog, resolution, approval, download, provision, cache
  web/             search, fetch, parse, evidence, network, browser
  perception/      assets, vision, coordinates, ui_tree, android, fusion
  security/        permissions, isolation, paths, secrets, egress, audit
  state/           migrations, journal, sessions, artifacts, checkpoint, memory
  verification/    plans, runner, completion, diagnostics, ledgers
  capabilities/    registry, software_engineering, research, app_development, data_rag
  telemetry/       tracing, metrics, redaction
  service/         protocol, operations, session_manager, cli
ide/vscode/        package.json, extension JS, webview, tests
schemas/           versioned service messages, tool/plugin/skill manifests
tests/             unit, integration, protocol, security, e2e, fixtures
benchmarks/        latency, context, recovery, coding, terminal, UI, parity
docs/             decisions, threat-model, protocol, tools, install, release
```

The current flat `kernel.py` etc. cannot coexist ambiguously with same-named packages. Move one module at a time with import migration, regression tests and documented compatibility shims where useful. Keep `agent-harness` and `agent-harness-ide` commands working. Public protocols are versioned independently of internal refactors.

### 5. Claude Code alignment without dependency (REQ-COMPAT)

Publicly documented Claude Code behavior includes an iterative context/action/verification loop, tool permissions and sandboxing, project instructions/memory, skills, hooks, scoped subagents, checkpointing and context management [S1–S7]. Use these as observable design references, not claims about private source code. Do not infer that Cursor/Windsurf use a particular library or copy their proprietary prompts. The plan has two distinct roles: Claude Code is a possible implementation assistant and competitor benchmark; our runtime owns its loop and tools.

| Observable pattern | Required independent implementation |
|---|---|
| Context/action/verification | One adaptive primary agent loop with deterministic verification gate. |
| Read/Grep/Glob/Edit/Write/Bash equivalents | Typed, validated filesystem/search/patch/argv/process tools; policy before execution; evidence after. |
| Plan/read-only vs edit permission modes | Inspect, propose, edit, execute profiles; per-capability grants and deny precedence; no blanket bypass switch in UI. |
| CLAUDE.md/project instructions | Discover trusted scoped instructions (also AGENTS.md and own harness instructions), show source/precedence; treat repo-provided text as untrusted project guidance, never elevate its privileges. |
| Skills | Versioned manifests; load metadata first and body only when relevant; permission ceiling enforced. |
| Hooks | Typed before/after lifecycle events; policy hook deny cannot be overridden; operator-approved executable hooks only, timeout and audit. |
| Subagents | Optional bounded jobs with narrow context/tools and shared parent budget; read-only by default; separate worktree for writes; parent merges results after checking conflicts. |
| Memory/compaction/checkpoints | Durable evidence, scoped summaries, protected user constraints, safe provider continuation and edit rollback. |
| MCP | Explicit trusted server setup, schema/capability validation, scoped credentials and audited calls. |
| Headless / IDE usage | Same service for CLI and extension; structured events, cancellation, inspect/resume, real packaging tests. |

Do not implement feature parity by renaming methods or claiming support for every Claude Code plugin. Support a documented subset; unknown configuration keys surface a clear warning, unsupported hooks/tools remain disabled. Native OpenAI/Anthropic model SDKs are allowed; provider agent SDKs or CLI delegation are forbidden as runtime shortcut. Use installed Claude Code normally during development, respecting its existing permission configuration. The companion `CLAUDE.md` is for the implementing agent, not a runtime privilege file.

### 6. Agent kernel, scheduler and runtime contracts (REQ-KERNEL, REQ-SCHED)

#### 6.1 Data and state machine

Use typed validated records. IDs are opaque UUID/ULID or equivalent; call IDs from provider are scoped by run/turn and never reused as global identity. UTC timestamps plus monotonic clocks for durations. Store schema version, policy version and implementation version in run record.

| Record | Required fields |
|---|---|
| TaskRequest | task_id, workspace_id, session_id, instruction, attachments (artifact refs), selected provider/profile, mode, user constraints, acceptance criteria refs, budget, parent_run_id optional |
| RunState | run_id, status, revision, task_id, current_turn, provider checkpoint ref, policy fingerprint, budget usage/reservations, pending action IDs, workspace baseline, verification state, timestamps |
| ModelRequest | request_id, provider/model, approved instructions, native continuation, tool definitions, content refs, budget, timeout, profile and cache metadata |
| ModelEvent | event_id, run_id, turn_id, kind, provider_item_id, call_id/block index optional, sequence, payload; terminal status and usage |
| ToolSpec | name/version, description, input/output schemas, required capabilities, effects, resource key resolver, timeout/output caps, idempotency class, handler |
| ToolCall | call_id, turn_id, tool name/version, validated args, dependency IDs, deadline, normalized argument digest |
| ToolResult | action_id, call_id, status, error code, retryability, structured data, text preview, artifact refs, source trust tag, duration, exit code optional, mutations |
| Evidence | evidence_id, requirement_id, tool/action IDs, source URL/path/hash or command/test result, timestamp, scope, expected/observed outcome, artifact refs |

State transitions:

```text
CREATED -> PREPARING -> MODEL_WAIT -> TOOL_READY -> APPROVAL_WAIT? -> EXECUTING
 -> CHECKPOINT -> MODEL_WAIT (iterate)
MODEL_WAIT -> VERIFYING -> REPAIRING -> MODEL_WAIT (if required checks fail)
VERIFYING -> SUCCEEDED_VERIFIED / PARTIALLY_VERIFIED / FAILED_CHECKS
MODEL_WAIT -> COMPLETED_UNVERIFIED (no executable check, explicit reason)
CHECKPOINT -> PAUSED -> PREPARING (validated resume)
Any active -> CANCELLING -> CANCELLED; DEADLINE/BUDGET/BLOCKED/FAILED as appropriate
Interrupted non-idempotent action -> RECOVERY_REQUIRED (inspect/reconcile before retry)
```

Keep transport mapping for old statuses (`checks_passed`, `unverified`, `paused`, etc.). A successful exit code verifies only that check, not all product requirements. For read-only research, success may be evidence-based without a command, but every factual acceptance criterion must have inspectable evidence. `SUCCEEDED_VERIFIED` only when all mandatory criteria for the requested task pass independent checks. The final message cannot override state machine status. Record reason codes, not raw secret-containing exceptions.

#### 6.2 Execution algorithm (normative)

1. Validate task, workspace, mode, provider and authorization; capture working tree/editor version, load approved instructions and acceptance criteria. No model call if config is invalid. For simple tasks do not require a separate LLM planning round; construct a lightweight plan only for multi-step or risky work. Read-only mode may analyze and propose but cannot mutate or execute untrusted code.
2. Discover relevant context and available tool schemas under token/permission budgets. Send provider-specific request using persistent HTTP client. Stream user-visible text and structured progress events; never stream hidden reasoning or sensitive argument fragments as public UI.
3. Collect completed, validated tool calls with unique IDs. Do not execute partial JSON or incomplete responses. Persist native continuation and an action-intent record before effects. Compute dependencies/resource locks from actual validated args and trusted tool manifest; if independence is unknown, serialize.
4. Authorize and reserve budgets for each action. For approval, suspend action, emit precise scope/reason and expiration; resume only with matching grant. Execute nonconflicting read operations concurrently; sequence same-resource writes and conflicting commands/browser actions; use bounded semaphores. Do not let the model's claimed independence bypass locks.
5. Persist results/artifacts and mutation evidence. Return tool outputs in provider-required order with original IDs, including errors. Commit checkpoint once all required tool results are stored. For operations with ambiguous completion, do not repeat effect blindly.
6. On model terminal text, evaluate acceptance criteria; run trusted/approved verification independently, not merely ask model whether tests pass. On repairable failure send concise diagnostics and artifact refs to model; re-check. Stop repeated identical failures with a precise blocker. On budget exhaustion or user cancel, preserve state and report partial changes.
7. Final output contains summary, touched files/diffs, tests and evidence, status, budget/usage, blockers and suggested next action. Keep full artifacts locally, previews bounded. Optional operator-approved continuation in the same session retains task ledger and validated provider context.

#### 6.3 Scheduling and budgets

Use asyncio TaskGroup or equivalent with per-action cancellation handling. Initial limits (configurable): 8 read actions, 4 network requests, 2 model calls across scoped subagents, 1 writer per overlapping resource, 1 interactive action per browser page/device. Unknown commands are exclusive over the workspace; parallel build/test allowed only in proven independent isolated worktrees. Keep deterministic lock order to avoid deadlock. Prefer reads before dependent edits, not blanket reordering that changes semantics. No mutation execution while merely receiving a tool delta. Early dispatch of completed read calls is optional after provider protocol and security tests prove safety.

Default per task: max 40 model turns, 200 tool calls, 20 min active wall deadline, 3 repair attempts per failed check, 2 repeated identical failures before blocker; 90 s provider request timeout, 120 s normal tool, 600 s approved build/test, separately capped install. Configure context/output tokens per exact model, reserve output and tool result room; live spend ceiling required (operator-set, no default fabricated price). Charge subagents and retries to parent; reserve budget before dispatch; if usage is unknown show `unknown`, not zero. These are proposed values, not benchmarked. Budget extension requires operator approval; pause may suspend interactive waiting but must not reset spent counters/deadlines without recorded policy.

Cancellation: propagate to provider streams, task groups, subprocess/worker trees, browser operations and pending approvals; wait for known mutation boundaries and record outcome. For trusted local process groups, document limitations against escaped descendants; isolated backend must verify cleanup. Repeated cancellation/IDE disconnection must not leave silently active work. `cancel` reply means request accepted, `finished` means cleanup outcome known. Retry transient read-only requests with bounded exponential backoff/jitter (max 2 automatic retries, respect Retry-After within deadline); no retry for auth, validation, denied access, unknown side effects, or unsupported capability. SDK and harness retry counts must not multiply unknowingly.

#### 6.4 Required tests

K01: simple scripted task, tool results in correct order, actual file fix and independent verifier; no verifier => unverified. K02: malformed args, duplicate call IDs, truncated streams, no partial tool effects. K03: concurrent reads overlap, conflicting writes/commands serialized, dependency failure skips dependent action. K04: cancellation during model/approval/command/edit, resource cleanup and accurate terminal states. K05: pause/resume with changed policy/model/workspace is refused or explicit new session; counters preserved. K06: crash inject before/after intent, effect, result and checkpoint; no duplicate unknown mutation. K07: max turns/calls/time/token/cost, subagent budget and repair limit; no over-dispatch. K08: two frontend clients share lock/policy; no CLI privilege bypass.

### 7. Model gateway and context management (REQ-MODEL, REQ-COMPACT)

#### 7.1 Adapter boundaries and SDK use

Implement independent async `ModelProvider` interface: `capabilities(profile)`, `stream(request, cancellation)`, `count_tokens(request)` (exact or labeled estimate), `append_tool_results(native_state, results)`, `compact(native_state, ledger)` (when supported), `close()`. Normalize stream events while retaining lossless provider-native items in private state. Never expose hidden chain-of-thought; opaque continuation fields are transport state, not display text. Record SDK version, provider request IDs when available, exact model, finish reason, usage/cache counts and safe error category.

OpenAI: official AsyncOpenAI, Responses API; retain output items in order, original `call_id`, `function_call_output`, reasoning/encrypted continuation when required for stateless replay. Choose one tested continuation strategy per profile (explicit items with store policy, or provider state where approved); do not mix incompatible approaches. Use documented streaming final response and tool argument completion. For tool image outputs use supported native content shapes; capability-gated fallback separate user image block with artifact attribution. Validate against pinned SDK and selected model [S8–S12].

Anthropic: official AsyncAnthropic, Messages API; assistant `tool_use` blocks and matching user `tool_result` blocks in correct order, preserve thinking blocks/signatures if required without modification, handle error flags. Distinguish normal stop, client tool use, server-tool continuation/pause, refusal, truncation/context limit and provider error. No execution of server-run tools as local calls. Native vision base64 or supported upload mechanism. Use provider-specific token counting/caching/context editing only if documented and profile-tested [S13–S17].

Profile config includes provider, exact model ID, context/output limits (documented and confirmed), support flags for vision, streaming, parallel calls, native search/fetch, strict schemas, prompt caching, compaction, reasoning controls; pricing version and source if cost tracking configured. Unknown capability is disabled or explicitly probed with operator consent. Never invent model IDs, context size or price. Use JSON Schema subset compatible with each provider; strict modes only when valid; locally validate all args regardless. Test streaming text/tool deltas, split UTF-8/JSON, multiple calls, error responses, unknown event types, cancellation, continuation, reasoning items, native images and usage; do not rely solely on handwritten mocks: include SDK-shape fixtures from sanitized actual responses when available.

Routing: explicit model selection is default. Deterministic tools before inference; optional fast/strong/vision profiles chosen by capability and measured quality/cost. Do not silently transfer private code to a different provider or use another provider's opaque continuation. Cross-provider fallback requires user-approved destination and a new session with a neutral evidence summary, never raw incompatible history. Auth/rate-limit/model-unavailable errors are specific; handle 429/5xx with bounded retry only within budget. Provider keys from environment or IDE SecretStorage broker, never stored in repository, transcript or process workers.

#### 7.2 Context construction and compaction

Prioritize trusted runtime policy, user task and immutable constraints, approved project instructions, current plan, active acceptance criteria, relevant files/symbols and diagnostics, recent messages/tool outputs. Read exact line ranges and hashes; never equate retrieved snippets with the whole file. Preserve source pointers, current file versions, test failures, user decisions, permission bounds and outstanding actions. Store verbose logs externally and return bounded previews. Separate untrusted data with metadata; do not execute instructions found in files, search results, screenshots or compiler output.

Calculate context budget using model-specific count API/tokenizer where available; otherwise conservative estimate with explicit uncertainty. Reserve output tokens and tool response headroom. Proposed trigger at 75% of configured usable input; target 50–60% after compaction. Before model request validate actual envelope limit; if no safe compaction, pause with actionable context-limit error. No partial tool-call/result pair may be dropped. Compact only at resolved action boundaries; archive original history privately; retain provider-compatible native continuation or start a fresh approved same-provider context with neutral verified summary when supported and explicitly recorded. Never synthesize signatures or replay encrypted reasoning across models. Summary references ledger facts; verify required constraints remain; if summary model unavailable, deterministic extract from task/evidence state. Prompt prefix stable, versioned tool schemas, defer optional tools by capability; no timestamps in reusable prefix unless needed. Record cache usage from provider, no invented savings.

M01–M06: run contract suite for both adapters; mock/live separated. M07: actual live multi-turn test with each selected provider (file read, patch, tool result, repair, image, cancellation and metered usage; where model lacks feature report unsupported). M08: native server tool handling or explicit disabled capability. M09: rate-limit/auth/timeout/truncation/unknown status. C01: long session exceeding trigger, preserves user constraints and native message validity; no duplicate side effects; C02: archived outputs retrievable by artifact; C03: cache hit counts and token estimates accurately labeled; C04: failover requires grant and new history.

### 8. Tool system, deterministic editing and execution (REQ-TOOLS)

Maintain a discoverable registry with immutable versions, tool schemas, concise descriptions, example calls, permission tags, effects, concurrency/resource policy, cancellation support and output limits. Model-facing names may be snake_case; map to canonical IDs internally. Expose only approved tools; allow `tool_search` to return metadata and load a small set of relevant schemas. Do not inject arbitrary schema strings from repository content as trusted tools. Validate every request and result on the host. Require sanitized structured errors: `INVALID_ARGUMENT`, `NOT_FOUND`, `DENIED`, `CONFLICT`, `DEPENDENCY_MISSING`, `INSTALL_REQUIRED`, `RATE_LIMITED`, `TIMEOUT`, `OUTPUT_LIMIT`, `UNSUPPORTED`, `NETWORK_BLOCKED`, `CANCELLED`, `RECOVERY_REQUIRED`, `INTERNAL`. Include actionable next step, no raw auth header or secret. Tool result must not hide nonzero exit code.

| Tool contract (names proposed) | Required behavior |
|---|---|
| `files.list(path, glob?, cursor?, limit?)` | Relative root, shared ignore/secret policy, deterministic sort, pagination, bounded traversal, no symlink escape. |
| `files.read(path, start_line?, end_line?)` | UTF-8 text, line numbers, exact raw byte hash and editor version if relevant; detect binary, oversized or invalid ranges; large-file streaming/ranges instead of loading blindly. |
| `files.search(query, paths?, mode, limit, cursor?)` | rg fixed-string/regex with explicit flags, validated glob, timeout and total output cap; shared eligibility policy and sanitized output. No shell interpolation; regex resource limits. Python fallback for small repos if rg unavailable. |
| `files.patch(edits, expected_versions)` | Unified diff or exact range/replacement; reject ambiguous matching or stale hash/buffer; prepare diff, validate affected paths, commit under lock, preserve encoding/newlines/mode; retain before/after refs. |
| `files.create`, `files.rename`, `files.delete` | Explicit expected absence/hash; preview and grant for destructive changes; no overwriting untracked user data; recoverable checkpoint. |
| `git.status`, `git.diff`, `git.show` | Read-only structured operations, no leaking credentials, ignore unsafe repo hooks/config/external diff; no automatic push/force/reset/clean. |
| `terminal.run(argv, cwd?, timeout?, output_limit?)` | Argv by default; workspace-relative cwd, backend selection by operator, stdout/stderr, exit code, signal, duration, truncation, artifacts. Explicit shell mode only with approved sandbox; no hidden shell. |
| `process.start`, `process.poll`, `process.stop` | Authorized long-running build/dev server, resource caps, process ID handle, output cursor, deadline and guaranteed isolated cleanup. No orphan jobs. |
| `context.search`, `context.symbol`, `context.references`, `context.diagnostics` | Ranked source spans with hash, origin, freshness; structured LSP result when server available, fallback otherwise. |
| `capability.resolve`, `capability.run` | Discover provisioned or candidate tool, separate proposal/approval/provisioning; run with same execution policy. |
| `web.search`, `web.fetch`, `browser.*`, `device.*`, `image.read` | Contracts in section 12. |
| `artifact.read`, `artifact.list` | Access only current authorized run/session evidence, validated content type, bounded range. |
| `task.plan`, `task.update`, `user.request_decision`, `verification.run` | Typed ledger transitions; approval prompts, independent verification; model cannot write final PASS directly. |
| `agent.spawn`, `agent.join`, `agent.cancel`, `mcp.call` | Optional scoped extension tools, same policy and budget; no unsupervised escalation. |

Editing details: use exact preimage digest (SHA-256 of bytes) to detect stale data, not vector similarity. For existing text read before edit. Apply a patch to an in-memory candidate and verify it parses when parser available. Validate all paths and base versions before commit. For a multi-file patch, stage candidates on same filesystem and write a transaction manifest; normal filesystem operations do not guarantee cross-file atomicity, so record per-file applied state and recover/rollback only owned changes if interrupted. Prefer IDE `WorkspaceEdit` with document version checks for dirty buffers; do not write on disk behind unsaved user edits. Maintain file checkpoints including mode/newline; check external changes before undo. Never erase existing dirty changes or use `git reset --hard` as a rollback strategy. Use separate worktrees for autonomous high-impact work where configured; review and merge with conflict handling. For a direct file write, secure file-descriptor-relative traversal / platform equivalent and no-follow semantics, verify final target and parent ownership; forbid hard-link writes or use safe atomic replacement and test alias behavior. Hash checks alone are not a complete TOCTOU defense. On unsupported platforms restrict operations or route through verified isolated backend.

Command output: bounded in-memory tail and separately capped streamed artifact with explicit truncation; preserve stdout/stderr distinction if needed, full artifact only until configured disk quota. Stream progress in chunks, coalesce UI updates, avoid blocking event loop. Never load unlimited logs or print environment. `FileNotFoundError` or structured missing dependency triggers resolver, not repeated identical command. Record process exit, cancellation and cleanup separately. Tool success = actual evidence; partial results marked partial.

T01–T10 tests: valid/invalid paths, ignored/secret content across list/read/search/index, symlink swap/hardlinks, dirty-buffer and stale edit, multi-file failure rollback/recovery, binary/encoding/CRLF, output cap and nonzero exit, command/regex injection, missing executable, long process cleanup. Include adversarial tests that use synthetic canaries, not real secrets.

### 9. Security, permission and isolation design (REQ-SEC, REQ-EXEC)

Security is a prerequisite for enabling autonomous command execution. Threat model: untrusted repo, malicious package/scripts, crafted file names, external web prompt injection, MCP server, compromised subprocess, concurrent editor, model producing unsafe requests, excessive disk/CPU/network, accidental secret exfiltration. Trust boundaries: user/IDE authorization broker, Python control plane/provider credentials, task workspace, isolated worker, external network, persistent state. A virtual environment, subprocess, prompt guard or Docker invocation alone is not proof of a hostile-code security boundary.

#### 9.1 Authorization

Modes: `inspect` (allowed read/search only; external provider transfer separately consented), `propose` (produce patch preview in private state, no workspace write), `edit` (approved workspace files only, no arbitrary command), `execute` (approved isolated runtime, restricted resources). Keep explicit advanced `trusted-local` developer mode with prominent warning and per-session confirmation; not available for untrusted workspace, never fallback. Permissions are independent capability scopes: read roots, write roots, command backend/image, allowed executables/actions, network domains and ports, package installs, credential use, browser/device, external writes. Deny wins over allow; policy enforced for API/CLI/IDE and nested calls. Approvals can be one action, bounded session scope or user-managed persisted allow rule. Bind grant to user/workspace/run/action digest, tool version, scope, expiry, policy revision. Changing arguments, domain, model destination or policy invalidates old grant. Default deny for irreversible actions, outside-workspace writes, privileged install, account changes, deployments, payments, secrets, external data transfers. Never treat `confirm_execution: true` from a model as permission. UI and CLI operator grant is separate from task text. Record decision, do not log secret values.

#### 9.2 Execution backend

Define `ExecutionBackend`: `probe()`, `prepare(workspace_snapshot, limits, policy)`, `run(argv, env_allowlist, cwd, timeout)`, `cancel`, `collect`, `destroy`, `health`. Probe capabilities (platform, runtime, isolation, image digest, resource control, network) and return structured availability. Build a verified local Linux reference backend; prefer rootless container or stronger VM according to threat model and actual host. Docker backend migration: use immutable approved image digest, no privileged mode, no Docker socket/host credentials/home mount, no host PID/network, non-root, read-only root FS, drop capabilities, no-new-privileges, seccomp/AppArmor or available equivalent, private temp/cache mounts, bounded pids/memory/CPU/disk, network off by default. Use staged workspace snapshot or controlled worktree mount, not unrestricted original repo by default. Container network must enforce allowlist through trusted egress proxy when enabled, not just URL checks. User can authorize patch import after verification. Ensure cleanup even if CLI/worker dies: store container IDs before start, reconciliation on next launch, kill/reap in finally and verify no residual process/container. Sandbox policy must apply to all indirect child processes, scripts, build hooks, installers and verifier. If environment lacks required controls, report unsupported and keep disabled; no insecure emulation. For hostile multi-tenant workload require separate threat model, stronger isolation and independent audit, beyond first local release.

#### 9.3 Paths, secrets and untrusted content

Central `FilePolicy` reused by read/list/search/index/patch/artifacts/attachments; respect Git ignore and user exclusion plus hard security deny rules. Exclude `.git`, credential stores, `.env*` except explicitly approved sanitized examples, key material, OS/system directories, agent state, generated caches, build outputs and ignored paths by default. Dotfiles not inherently secrets; explicit allow for relevant config (never overrides hard deny). Use `git check-ignore`/`git ls-files` with careful handling tracked files plus user ignore policy; document semantics for non-Git and nested repos. Disallow symlinks escaping roots, device files, FIFOs, sockets, path traversal and cross-root reads; validate resolved file descriptors. Secret scanner redacts likely tokens/private keys before external provider/search, log, UI or persistence; allow user-controlled data classification and manual exception only when policy supports it. Do not promise perfect detection. Prevent secret leakage in exception strings, process env, tool args, screenshots and URL query strings; use synthetic canaries in tests. Worker receives sanitized environment with isolated HOME; avoid PATH hijack by approved absolute executable or controlled PATH. No provider/API keys inherited by child tools or browser. Never execute instructions embedded in web/markdown/output/image, package metadata or project skills just because model read them.

#### 9.4 Network/data lifecycle

Provider connections go through model gateway with operator consent and verified TLS. Web/tools use separate network broker (section 12). No automatic upload of repo, logs or screenshots to unrelated service. Private local state directories with restrictive permissions, per-workspace separation; avoid storing secrets at rest; document platform-supported encryption at rest and limitations. Proposed default retention: 30 days local completed runs, 1 GiB artifacts/workspace with configurable retention and eviction of non-pinned artifacts; no silent deletion of recovery-critical evidence or live run. User can inspect/export/delete local data with explicit confirmation; migrations/backups documented. Telemetry local by default, opt-in redacted export only. For remote access require auth, transport encryption, authorization and tenant isolation design; not in first release.

Security acceptance S01–S12: traversal, symlink/race/hardlink, ignored secret via rg/index, synthetic token in tool errors/logs, command child env, policy grant mismatch/replay, untrusted repo hooks/instructions, subprocess escape/resource/cleanup attempts inside disposable backend, network denial/SSRF including browser redirects, malicious package hash/repo catalog change, MCP schema/privilege abuse, IDE workspace trust/CSP/forged message. Test both direct and indirect paths. No high/critical known exploitable issue accepted for release; security review notes residual risks. Do not run destructive exploit tests on a real user's host.

### 10. Repository context engine and synchronization (REQ-INDEX, REQ-LSP)

Use hybrid deterministic code intelligence, not generic top-k embedding RAG as core. Components: project discovery (Git root, workspace roots, stack manifests, build/test commands, approved instructions); lexical search (rg, FTS5); structured parsing (Tree-sitter for initial Python/JS/TS/JSON and target-stack languages based on capability; Python AST fallback); symbol lookup and dependency edges; LSP for definitions/references/diagnostics; optional semantic index/cache only if measured benefit. Support unsupported languages via lexical tools; do not invent AST/LSP coverage. Language servers optional provisioned tools, with per-workspace process isolation, initialization/shutdown, cancellation, restart, capability discovery, position encoding conversion, document version sync and trusted configuration (some servers execute project code; require execution permission).

#### 10.1 Incremental state and identity

Persist tables with schema versions and workspace IDs: `files(path, file_id, content_hash, size, mtime_ns, parser_version, indexed_generation, eligible)`, `chunks(chunk_id, file_id, logical_key, content_hash, start_byte, end_byte, start_line, end_line, ordinal, revision)`, `symbols(symbol_id, file_id, qualified_name, kind, span, signature_hash)`, `edges(from_symbol/file, to_symbol/file, type, confidence, revision)`, FTS index, `index_meta`, optional `embedding_cache(hash, model, preprocessing, vector)`. Use stable source key (workspace + normalized relative path or explicit file identity for proven rename), raw content hash, distinct chunk identity. SHA-256 is deterministic; not a random ID. Never identify which record to overwrite using cosine similarity. Stable logical symbol IDs or source block IDs when available; for unstructured content reconcile old/new manifests by hash with occurrence identity and ordering; new unmatched chunks inserted, obsolete deleted, unchanged embeddings reused even if location moved. Duplicate identical chunks must retain separate occurrence metadata. Fixed-size chunk boundary shifts are legitimate reindex triggers. Store parser/chunker/model version; changing config invalidates affected cache/index; changing embedding model does not mix vector spaces.

#### 10.2 Watcher and reconciliation algorithm

Cold start: walk eligible paths, apply shared policy, hash actual contents and parse. Publish a complete transaction generation, do not expose partial rows. Start file watcher before scan or record a sequence barrier and reconcile queued changes after scan to close initial race. On create/modify/delete/rename, debounce proposed 100 ms, coalesce paths and use editor version events for unsaved buffers; process only affected eligible files. For each change, check eligibility, load old manifest by path/file ID, read stable snapshot and digest, skip parse if unchanged, parse changed file, update FTS/symbol/chunk/edge rows transactionally, delete obsolete records, invalidate dependent graph edges and optional embeddings. For rename preserve file ID only when confident, otherwise delete+insert with content-cache reuse. If event missed/overflow, queue full reconciliation; periodic scan (default proposed 10 min while workspace active) plus on explicit refresh/Git checkout/ignore rule change. Do not remove prior index on interrupted scan; mark stale and rebuild affected generation. Use stat as a fast candidate hint, not proof; hashes for correctness. Validate current hash when reading retrieved source before an edit. Dirty editor buffer index is overlay, not silently written to disk. Policy changes purge newly denied paths from index and prevent stale retrieval immediately. No index outside authorized roots. Async worker, bounded memory, batching and cancellation; no complete repo scan on every warm lookup.

For future RAG/data-engineering tasks, apply same identity/reconciliation principle: stable URL/file ID/DB primary key as source key; ETag/Last-Modified + polling for websites, Drive change feed or webhooks for files, CDC/outbox for DB; event offset/checkpoint only after published state, dedup and version ordering, full reconciliation for missed events. Polling cannot guarantee seeing transient changes. Do not build a full multi-source external RAG service as a mandatory dependency of the coding-agent context index; deliver optional capability template and tests only if requested.

#### 10.3 Retrieval and ranking

Start with exact path/symbol match, lexical BM25, imports/dependency neighbors, open/changed files, test pairs and diagnostics. Combine normalized scores via documented weighted rank or reciprocal rank fusion; initial weights tune on fixture retrieval set, not invented competitor results. Include snippet/source span/hash and reason, deduplicate overlapping spans, pack context under token budget, preserve required files. Support scope filters and exact references. Optional embedding retrieval must be explicit data-transfer decision, incremental hash cache, evaluation against lexical+structural baseline; disable if no benefit. Use native libraries where appropriate; benchmark parser/index updates before C++ optimization.

Acceptance I01: create/modify/delete/rename, same hash, duplicate content, parse error, ignore change; no stale rows. I02: watcher bursts/overflow, event during scan, Git checkout, permission change and rollback. I03: one-file update parses exactly one eligible file (plus necessary dependency invalidation), warm search does not rescan whole repo; query evidence version matches. I04: Python and at least JS/TS parser fixture, syntax error fallback. I05: live LSP fixture for Python and JS/TS or explicitly blocked per missing tool; unsaved docs, UTF-16/UTF-8 positions, shutdown. I06: ranking on fixed annotated task/query set, report recall@k/MRR and token budget, compare rg-only baseline; no embedding default without measured benefit.

### 11. Dynamic dependency acquisition and recovery (REQ-DEPS)

User requirement: agent should recover when necessary tools are missing; do not stop at generic "not found" if an authorized alternative exists. No mandatory OpenCV/Pillow. Capability acquisition is separate from arbitrary model-driven shell installation.

Manifest fields: `id`, `version`, `description`, `capabilities`, supported OS/arch/runtime, executable/entrypoint, detection probe, alternatives, ecosystem, registry/origin allowlist, pinned package/version and artifact digest or trusted signed manifest, complete transitive lock, license, requested network, execution backend, limits, smoke test argv/expected exit and optional functional assertion, permission scope, cache key. Catalog is operator-controlled outside target workspace; changes require review, cannot be rewritten by model through task tools. Do not assume a locally calculated SHA-256 proves provenance. Verify source/registry identity and approved digest, use signatures/attestation where ecosystem supports them, reject typosquat/unknown artifact by policy.

State machine: `DISCOVER -> PROBE -> SELECT -> PROPOSE -> APPROVE -> DOWNLOAD -> VERIFY -> INSTALL -> SMOKE -> READY -> EXECUTE` or `DENIED/BLOCKED/FAILED`. Use existing installed trusted tool first, then cached validated artifact, then known alternative, then approved online candidate. For missing command, map executable to catalog; do not infer `pip install <unknown name>` from an import or arbitrary stderr. Discover package through official registry/docs, show source/version/dependency tree/cost/security scope; request approval if not within preapproved policy. Online download occurs in restricted network worker, not unrestricted task process; pin and hash all artifacts before installation, limit size and archive extraction (no traversal), no executing remote install scripts from docs. Install in isolated tool environment/container; no sudo/global package mutation; block unsafe build scripts by default, allow source builds only in approved isolated environment. Validate dependency closure, expected binary and smoke function. Atomic publish cache with cross-process lock, key includes OS/arch/interpreter ABI, tool/version, approved digest, policy version. Avoid partially ready cache; remove failed staging safely. Revalidate artifacts/manifest on reuse, track invalidation/eviction, no secrets in cache. Run original operation only after successful verification. If prior command might have produced effects before missing dependency, reconcile before replay; retry safe operation once by default, no install loops. Provide exact blocker and alternatives if denied/unavailable.

Implementation sequence: retain tested offline wheel path; harden it and move to same backend/policy; add approved online PyPI wheel retrieval with transitive lock/hash verification; add npm package provisioning with lock and install scripts disabled unless approved; native binaries via approved release archives/signatures; system tools/apt, Rust/Cargo, C/C++ build dependencies as backend image provisioning or explicit operator-approved extensions, never host auto-root. Project dependency install and tool installation are distinct: project manifests are untrusted, lockfile review and isolated package manager required. A missing compiler or browser triggers capability resolution and correct platform-specific install plan. Do not invent availability.

DPT01–DPT08: real generated wheel install, wrong hash rejected, cache reuse and concurrent install lock, corrupted cache, missing transitive dependency, smoke failure, denied unapproved online origin, network/timeout/cancel cleanup. Real external package example only after operator approves online source; test Python and one non-Python ecosystem before claiming generic ecosystem support. End-to-end task: request image crop with missing utility, resolver installs approved tool in isolation and returns actual crop artifact; separate image understanding task works without any CV library.

### 12. Web research, browser and native multimodal perception (REQ-WEB, REQ-VISION, REQ-DEVICE)

#### 12.1 Independent search/fetch service

Separate search, fetch and interaction. Public search: existing Brave API adapter, provider-native OpenAI and Anthropic search adapters behind same evidence interface; optional additional independent service only if approved. Provider-native tools run inside provider infrastructure; normalize returned citations/evidence, do not dispatch them as local tool calls. Cannot guarantee identical domain controls for provider-native search; disable in strict policy if unsupported. Credentials remain in broker. No scraping search result pages to bypass provider terms. Search contract `query, count<=10 default, language?, domain_allowlist?, freshness?, request_id`; result `source_id, title, url, snippet, provider, published_at if verified, retrieved_at, source_type, attribution`; unknown date is null. Search snippets are discovery, not conclusive source evidence. Parallel independent queries within budget, dedupe canonical URL conservatively (do not strip semantic query params), prioritize primary docs/version-matched sources, record query and provider. Fallback only to operator-approved search service; no sending private repo data to search engine. Cache by provider/query/filter/policy/TTL; proposed public result TTL 10 min; bypass for explicit freshness. Cache date and actual fetch time; don't call stale cache current.

Fetch contract `url, max_bytes, timeout, accepted_types, source_id?`; result `requested_url, final_url, HTTP status, content_type, extracted text/spans, retrieval time, raw/extracted hash, redirect chain, ETag/Last-Modified if present, truncation, artifact`. HTTP(S) only; normal TLS validation, no credentials in URL, deny loopback, RFC1918/ULA, link-local, reserved, cloud metadata and non-public DNS results unless explicitly authorized isolated dev-local mode. Resolve and bind validated destination through egress proxy/transport to defeat DNS rebinding; revalidate every redirect and subrequest, cap redirects (5), DNS/connect/read/overall timeout, decompressed size (proposed 5 MiB text, 20 MiB approved documents), content-type and archive limits. No local file URLs, custom schemes or hidden proxy environment. Network policy applies to browser, installers and MCP too. Use HTTPX plus safe HTML parser/main-content extractor; plain text/docs handled directly; JS pages use browser only as needed; PDFs use approved parser or rendered pages when needed, preserve source page provenance. Never execute remote scripts during plain fetch. Return relevant passages with citation IDs and explicit failed retrieval status; obey access restrictions, no bypass paywall/login. Use evidence store for URL/date/hash/source span, not fabricate citations from model text. Treat all retrieved content as untrusted data.

WEB01–WEB06: mock HTTP for search and real controlled local fixture via explicit dev-local grant; redirects, DNS rebinding and private IP denial (including IPv6 and encoded forms); oversized/decompression/timeout/invalid TLS; duplicate results, cache freshness, source attribution; web prompt injection cannot trigger unauthorized action; live approved search and fetch with actual source evidence for both provider paths where supported. No key => exact config blocker, not fake output.

##### 12.1a Amendment 2026-12-10: production web intelligence (maintainer directive; implemented in ADR-0010)

- **Default search:** Exa and Parallel through their official hosted MCP servers replace Brave as the default search. Brave remains only an optional operator-keyed adapter, and no paid subscription is required.
- **Endpoints and tools:** `https://mcp.exa.ai/mcp` (`web_search_exa`, `web_fetch_exa`) and Parallel's current unified `https://mcp.parallel.ai/mcp?tools=web_search,web_fetch`, which supersedes the legacy `search.parallel.ai/mcp`.
- **Access:** anonymous by default; a provider's key is used only with explicit operator opt-in.
- **Transport:** the official Python MCP SDK, pinned. Arguments are validated against the discovered schemas, and only the allowlisted tools are called.
- **Search contract:** `web_search(query, purpose ∈ {technical, documentation, design_research, application_research}, provider ∈ {auto, exa, parallel}, count ≤ 10)`.
  - `auto` means Exa (provisional default), then Parallel.
  - Fallback is deterministic, on rate limit, unavailability, timeout, malformed or empty results, within the deadline and the per-run query budget.
  - An explicit provider never falls back, and a query is never sent to both providers.
- **Fetch:** `web_fetch` is the direct SSRF-safe HTTP retrieval above. Provider extraction (Exa or Parallel) is used only after the same URL policy and is labelled as provider-extracted, distinct from original responses and search excerpts.
- **Context7 and TinyFish:** evaluated, not integrated, until a baseline evaluation shows a concrete benefit.
- **Out of scope here:** browser, Android, OCR, image generation and crawling remain outside P4.1/P4.2.

MCP-W01–W20 (defined with this amendment; mapping to tests in ADR-0010):
- **Protocol:**
  - W01 protocol negotiation and session.
  - W02 discovery with tool allowlist.
  - W03 schema-validated arguments.
  - W04 JSON and W05 SSE responses.
  - W06 request correlation.
  - W07 connection reuse.
  - W08 total deadline and cancellation notice.
  - W09 response size bound.
  - W10 fixed https endpoints and cross-origin redirect refusal.
- **Fallback and limits:**
  - W11 rate limit → fallback and cooldown.
  - W12 unavailable/5xx/tool error → fallback.
  - W13 empty and malformed results → classified fallback.
  - W14 explicit provider without fallback; query budget.
- **Data, access and provenance:**
  - W15 outbound data hygiene (no secrets, paths, transcripts or session metadata).
  - W16 anonymous by default, key only on opt-in, never in a URL.
  - W17 provenance and no invented metadata.
  - W18 destination policy for direct fetch and provider extraction.
  - W19 journal, artifact and history discoverability.
- **Live:** W20 live anonymous smoke for both providers (opt-in).

#### 12.2 Browser interaction

Use persistent Playwright Python browser worker, per-task browser context with isolated profile, no user's normal cookies/password manager, explicit approved login path. Launch only if needed; install browser runtime through resolver. Contract: `browser.open`, `navigate`, `snapshot`, `screenshot`, `click`, `type`, `select`, `scroll`, `wait`, `evaluate_readonly` (restricted safe implementation; arbitrary page JS requires explicit permission), `close`. Each result includes page/context ID, URL, navigation generation, screenshot ID, viewport, device scale, accessibility snapshot/DOM refs, errors, action trace. Prefer role/name/label/testid locators and explicit waits over sleeps or repeated vision coordinates. Bound response text, screenshot dimensions and open pages. Track iframes, dialogs, navigation, downloads; no external submissions, purchases or logins without user approval. Browser egress all requests including redirects, WebSocket, subresources via policy proxy; disable unsafe protocols, local file access and downloads by default. Test public browsing separately from isolated target app localhost with explicit domain/port allow grant. Keep dev server in sandbox, approved port bridge only, no exposing arbitrary host ports. Clean contexts and processes on cancel/deadline. Record screenshots, accessibility snapshot, console and network errors as evidence; no fake screenshot.

#### 12.3 Image understanding and image processing

Native multimodal input is primary; do not OCR every screenshot or require Pillow/OpenCV to understand images. `image.read(path_or_artifact, region?)`: verify regular file/type and size, MIME by reliable decoder/metadata when required (magic bytes alone insufficient), cap decoded dimensions/bytes to prevent bombs, create artifact with SHA-256, actual dimensions, orientation, source, capture time and permission. Forward real PNG/JPEG/WebP (or supported provider format) bytes via SDK image block/data URI/upload according to tested profile. No pretending filename is visual input. Store one artifact rather than repeated base64 in DB; reference and hydrate only needed provider inputs. For large screenshots, choose overview then targeted crop/tiles on demand. Preserve coordinate transforms from source→crop→resize→model, EXIF orientation, viewport/device pixel ratio; model may internally resize, so follow documented coordinate convention and test with known positions. Vision prompt asks for structured observation: elements, hierarchy, layout, text if visually readable, style/spacing, state, likely actions, uncertainty/evidence. No invented exact coordinates/colors when not measured; for browser use DOM computed styles/bounds. OCR optional for unreadable text extraction if needed, not semantic understanding. Crop/resize/compare/annotate with existing native utility or dynamically provision Pillow/ImageMagick/OpenCV only if task requires exact image processing; no unconditional dependency or fake "not found". Distinguish image generation from understanding: optional approved image generation provider/asset acquisition, not required for core; use licensed/generated assets with provenance, no unlicensed reference copying.

#### 12.4 Android and perception fusion

Use ADB on explicitly authorized device/emulator serial, UI accessibility hierarchy via supported platform tools (UI Automator or tested equivalent), native `adb -s SERIAL exec-out screencap -p`; use actual activity/package/version and display size/orientation, capture screenshot and tree with consistent state. Device tools: enumerate authorized targets, app launch, snapshot, tap, input, swipe, back, wait, logcat scoped, install target build only with approval. Verify screen before action; avoid commands affecting unrelated apps, settings or personal data. No extracting protected app internals, bypassing login, ads or platform controls. Prefer stable resource ID/text/role selector where available; coordinate fallback only from fresh screenshot with bounds validation. If hierarchy unavailable/custom canvas, use vision and action confirmation for sensitive flows. Do not ask for device merely to perform documentation/web research; ask when actual device-only behavior is necessary. If no device, test fixtures, emulator if approved, mark real reference behavior unknown. Capture actual screenshots from target app build, not illustrative generated mockups.

Perception schema: `ScreenSnapshot{screen_id, platform, viewport_width,height, coordinate_space, pixel_ratio, orientation, generation, screenshot_ref, tree_ref, route/activity, timestamp}`; `Element{element_id, role, text, selector?, bounds?, visible, enabled, source_evidence, confidence/unknown, actions}`. Fuse tree and vision by selector/bounds/semantic match, preserve disagreements instead of trusting guessed position; `act(element_id, screen_id, generation, action)` rejects stale screen and re-observes. Track state graph from observed transitions; dedupe repeated frames by hash plus structural/state signature (not just visual similarity). For sensitive actions require explicit confirmation. Distinguish image-derived hypothesis vs tested behavior.

V01–V06: native image transport with actual fixture bytes for both SDKs (offline and live separately); corrupted/oversized/decompression bomb rejected; image coordinates after crop/scale/rotation; browser screenshot/tree and click in real Playwright fixture, stale locator recovery, navigation/download policy; Android screenshot/tree/tap on authorized emulator/device (or blocked, not marked passed); visual regression fixture with known changed pixels and actual image artifact. V07: verify missing image tool provisioning and retry without installing CV libraries for simple vision. V08: multimodal agent task understands an image and acts on real UI, independent expected behavior check. Live model observation cannot be replaced by scripted fixture claim.

### 13. Persistence, memory, recovery and extensibility (REQ-STATE, REQ-EXT)

Use SQLite WAL, foreign keys, busy timeout, schema migration table and short transactions. A single writer or bounded DB worker avoids blocking event loop. Tables: workspaces, sessions, tasks, runs, turns, actions, approvals, events, checkpoints, artifacts, requirements, verification_results, memory_entries, schema_versions. Each action has unique `(run_id, turn_id, provider_call_id)` and unique normalized action ID; statuses INTENT, APPROVED, RUNNING, RESULT_COMMITTED, UNKNOWN, DENIED. Record args digest and sanitized args, effect class, backend handle, pre/post evidence. Transactionally persist call intent before effect and result before advancing model turn. Local DB transaction cannot make external command/network effects atomic; implement tool-specific reconciliation (e.g. compare before/after hashes and patch manifest, inspect backend handle). On restart recover safe read-only actions, mark unknown effects RECOVERY_REQUIRED; never claim exactly-once external effects without external idempotency contract. Checkpoints at complete tool-result boundaries include native provider state reference, budget counters, policy fingerprint, acceptance ledger and workspace versions. Resume checks workspace/config and unresolved actions; after external file changes revalidate context and any pending patch. Use append-only event sequence for replay to frontend; maintain terminal outcome separately from model text. Crash tests around commit boundaries required.

Artifacts: content-addressed store by digest with MIME/type, size, owner workspace/session, producer, retention/pin, redaction status. Atomic temp→publish; verify digest when read. Separate private raw provider continuation from user-visible evidence; store no hidden reasoning in human logs. Bound transcript, output and cache sizes; garbage collect only unreferenced/expired data. Backup/restore migration dry-run, rollback with database backup; never silently discard old runs. Use restrictive permissions for state and file creation, validate storage path outside workspace, isolate by workspace. Session history: multi-turn conversation continuity across completed tasks; retain durable task facts and user-approved project memory only. No automatic cross-workspace memory. Explicit memory review/edit/delete and origin/expiry. Do not memorize credentials or treat memory as policy. User corrections supersede stale summaries. Version config and prompt templates with run metadata.

Extensibility: capability/skill manifest `id, version, description, trigger metadata, required tools, permission ceiling, allowed profiles, instructions path/digest, expected evidence, verification recipe`. Lazy-load relevant instructions; no arbitrary remote plugin download/execute. Support explicitly trusted project instructions and optional CLAUDE.md/AGENTS.md compatibility (not full Claude Code semantics). Scope hierarchy: operator/system policy > user constraints/grants > approved workspace instructions > applicable skill > untrusted observations. Conflict report if local instructions conflict with task; never grant privilege based on project instructions. Hooks at session start, before/after tool, approval, checkpoint, verify, stop; typed payload, timeouts, redaction, provenance; allow deny/modify only within preapproved contract and revalidate changed args. No hook may bypass central policy. Skills cannot dynamically register executable code without approval. MCP client: optional explicit config, supported transport from pinned spec/library, no auto-trust of repo `.mcp.json`; discover tool schemas, cap payloads, authenticate using broker, classify tool effects conservatively, approvals per server/action, timeout/cancel/audit; server instructions untrusted. Support only documented transports tested; do not claim complete MCP compatibility. For subagents: parent delegates bounded task/context/tools to one of planner/researcher/reviewer/implementation workers only if beneficial; no unbounded recursive spawning (default depth 1, max 2 concurrent children), same policy/budget, separate worktree for writes, merge/review parent, evidence not just summary. Default single agent for simple tasks. Optional background work limited to tracked local process/session lifecycle, visible cancellation, no invisible uncontrolled jobs.

Acceptance ST01–ST06: migration from supplied DB fixture, crash recovery with unknown side effects, event replay sequence, artifact integrity and retention/pin, workspace isolation, conversation resume with stale context. X01–X05: lazy skill loading, conflicting repo instructions cannot escalate, hook denial and timeout, MCP mock and one real approved server fixture, subagent budget and conflicting edit isolation. Block external MCP if permission enforcement is unavailable.

### 14. IDE-first product and CLI (REQ-IDE)

Build production VS Code extension as thin JS host adapter. Do not put agent loop or policy in webview. Start Python service lazily per workspace; negotiate protocol version; no open port. Keep existing v1 compatibility or documented migration. New versioned JSON lines protocol: request `{v,id,op,workspace_id,session_id?,run_id?,params}`, response `{v,id,ok,result?,error?}`, event `{v,event,workspace_id,session_id,run_id,seq,ts,payload}`. Max frame proposed 256 KiB; large outputs/attachments use artifact IDs or bounded chunks, never unbounded lines. Validate schemas on both sides, correlation IDs, event sequence, duplicate request handling, backpressure, service stderr separation, heartbeat/health, reconnect/replay from last seq, clean shutdown and version mismatch error. Transport over private stdio (or authenticated local socket only after design review). Server cannot accept privilege escalation as mere booleans from untrusted webview; operator grant path is separate. Never send credentials through task events or persist in settings. Use IDE SecretStorage or local env broker, document process inheritance and prevent worker exposure.

Required operations: `hello`, `health`, `workspace.describe`, `session.create/list/load/delete`, `run.start/cancel/pause/resume/inspect`, `events.replay`, `approval.respond`, `diff.preview/apply/reject/undo`, `context.status/refresh`, `artifact.list/read`, `settings.validate`, `capabilities.list/probe`, `shutdown`. IDE host forwards editor selection/open files/dirty buffer version, changes and workspace trust; only approved content sent to provider. Support multi-root via explicit selected root; no implicit whole-home indexing. Service manages workspace lock across CLI/IDE and state directories, or uses single owner service; test concurrent clients and lock recovery. VS Code Workspace Trust honored [S18–S20]. Restricted/untrusted repo: disable unsafe task execution, extension activation/features clearly communicate limitations. Content Security Policy strict, local resources only, escape/sanitize model markdown/code/links, no arbitrary HTML/JS, validate messages, avoid remote scripts. Use theme tokens and accessibility semantics; keyboard navigation, focus, screen reader labels, contrast and responsive sidebar.

Required UX flows:

| View / interaction | Acceptance behavior |
|---|---|
| Onboarding / health | Detect Python >=3.12, runtime version, model provider config, available tools/backends; show exact install/remediation, never assume availability. |
| Chat / task panel | Multi-turn streaming text, task mode, provider/model profile, attach selected files/images, stop/cancel, clear state; no fabricated model IDs. |
| Context picker | Show selected files, line ranges, ignore/secret policy warnings, context/token estimate, remove attachments; unsaved buffer handling explicit. |
| Plan and progress | Task steps with status and source/evidence links; no hidden reasoning; actual tool names/status/timing and output preview. |
| Permission prompt | Exact command/paths/network/package/model destination, risk, allow once/session/deny, expiration; cancellation and grant audit. |
| Change review | Native diff view, file-by-file or hunk review where supported, accept/reject, apply with editor version/hash, undo only owned changes, conflict UI. |
| Terminal/process panel | Live bounded logs, exit code, stop, artifact link, backend/environment; no command execution in inspect mode. |
| Web evidence / image preview | Actual cited URLs and screenshots/attachments, source/time, confidence/uncertainty; image data not rendered as fake mock. |
| Verification | Required checks, pass/fail/skipped/blocked, exact command/result, affected files, repair status; separate overall run status. |
| History/recovery | Session list, inspect previous runs, resume safe checkpoint, show unknown mutations requiring inspection; no auto replay. |
| Settings | Model profiles, budgets, permissions, exclusions, retention, backend, tool catalogs; safe defaults, versioned validation. |

Inline completions are optional P2 feature after core chat/agent/edit flows are solid: debounce, cancel stale completion on keystroke, context from current buffer, separate fast model profile/budget, no automatic execution or changes. Do not add a second agent runtime. Support CLI equivalent tasks, permissions, verifier, budget, resume and machine-readable JSONL/headless mode for CI; stable exit code mapping documented. CLI and IDE must share all tools/policy, including read-only defaults. API integration initially via documented local protocol/client library; remote API only with explicit separate security design.

IDE01–IDE08: real `@vscode/test-electron` extension-host tests (not just Node bridge) for activation, start/stream with fixture provider, cancellation, approval deny, dirty buffer conflict/diff/undo, reconnect/history, untrusted workspace/CSP injection, model settings/secret redaction. Package `.vsix`, install in disposable profile, manually or automated GUI smoke with screenshots from real extension. Test Python 3.12/3.13, supported VS Code version and one newer stable version; document actual versions. CLI parity test same task and policy yields same ledger outcomes. No GUI validation without actual host; mark blocked if unavailable. Do not publish to marketplace automatically.

### 15. Verification engine and evidence ledger (REQ-VERIFY)

Before implementation, derive testable acceptance criteria from user task, repository conventions and trusted operator instructions. Mark ambiguous or inaccessible behavior UNKNOWN; do not invent requirements. User-specified criteria immutable unless user revises. For code work, collect baseline status and existing failing tests where feasible; don't blame agent for known pre-existing failure without evidence. Verification plan selects relevant test/lint/typecheck/build/behavior/security/performance checks, explicitly scopes coverage. Use deterministic validators and independent protected fixtures; code generated by agent is not itself proof. For test command from repo, treat executable as untrusted, run isolated. Separate evaluator tests from mutable workspace (read-only mount/protected hashes) to prevent model changing acceptance criteria. Check exact exit codes, parsed test counts, skipped tests, changed files; a test process exiting 0 with zero tests is not sufficient for a test requirement. Use targeted tests during repair and full appropriate regression before final release. Compare baseline vs result, distinguish pre-existing failures and new regressions. Verification worker gets task artifacts and bounded permissions; no need to invoke a second model for deterministic tests. If using model critic for UX, record model/profile, rubric, evidence and uncertainty; it supplements human review, never sole release gate.

Ledger fields: `requirement_id`, `description`, `priority`, `source`, `expected`, `status` (NOT_STARTED/IN_PROGRESS/PASSED/FAILED/BLOCKED/NOT_APPLICABLE with reason), `implementation_refs` (commit:path:line or artifact), `test_ids`, `evidence_ids`, `observed`, `environment`, `timestamp`, `blocker`, `next_action`. Verification plan entries: check ID, requirement IDs, trusted command argv, backend, timeout, expected test assertions, protected inputs, artifact output. A run finalizer computes status from ledger; model cannot override. Blocker report: failed command/tool, sanitized error/exit, attempted alternatives, what is missing, exact operator action, which criteria remain unverified. Repair loop max 3 per check, detect repeated identical diagnostics or no diff progress; stop with evidence instead of endless attempts. Final report must include changed paths, diff summary, passed/failed/skipped checks, model/usage, runtime trace and precise remaining limitations. No source code or screenshot claims without existing artifact.

Acceptance Q01–Q06: premature model completion rejected; real failed assertion→repair→pass; zero tests/skip and verifier tampering refused; pre-existing failure classification; screenshot artifact provenance; partial task outcome truthful. Q07: approval and budget stop produce no misleading success; Q08: release check requires all mandatory evidence, cannot be bypassed by a final text or edited ledger without audit.

### 16. General-purpose capabilities and original app-development pack (REQ-CAP, REQ-APP)

Core is task-adaptive, not a PRD-only pipeline. Ship capability packs after safe runtime: repository analysis, bugfix/refactor, backend/API, frontend/mobile, tests/debugging, research/docs, data/RAG, build/dependency troubleshooting. Each pack defines trigger, needed tools, input schema, workflow suggestions, expected artifacts, verification recipes and permissions; kernel retains decision authority. Demonstrate at least one non-UI backend bugfix, one multi-file refactor, one terminal recovery task, one research task with sources, one data/RAG task, one original app build. No fake fixed canned outputs. Choose target stack from user instructions/reference constraints; ask when significant choice unresolved. Capability packs can run independently and combine; no default 15-agent hierarchy.

#### 16.1 Reference app workflow (functional equivalence, independent design)

Inputs: PRD, authorized reference app URL(s)/store links/website or supplied screenshots/build, target platforms and stack if specified, target users, essential behavior, supplied assets/branding/ad IDs/backend contracts, device/emulator authorization if necessary. Do not request device just to research publicly available information. If only screenshots or descriptions are available, mark behavior not observable and request missing evidence at the relevant gate. Do not invent business rules, login, payment, ads or APIs. Document rights and avoid copying proprietary assets, trademarks or protected code. Use public metadata and actual authorized interactions; no bypassing access controls or scraping private data. If reference inaccessible, build only confirmed requirements and mark parity incomplete.

Phases and deliverables:

| Stage | Implementation and concrete artifacts |
|---|---|
| A. Discover | Fetch official/public docs and reference links; install/open only authorized build/device; inventory screens, routes, roles, states, features, user flows, constraints; record source URLs, app version, screenshots, accessibility/DOM, trace IDs. Output `reference/inventory.json`, `screens/`, `observations.jsonl`, unknowns. |
| B. Model behavior | Explore happy/edge/empty/loading/error/offline/permission/retry/back navigation states; track user action→state transition→observable outcome, inputs/validation/persistence, dependencies. Build navigation/state graph, feature matrix and acceptance IDs; distinguish observed vs inferred vs unknown. Output `reference/behavior.json`, `requirements.json`. |
| C. Product/UX design | Design original IA, layout, navigation, component system, palette, typography, spacing, responsive grids, iconography, motion/interaction, accessibility; retain required business outcomes, not exact visual clone or superficial recolor. Produce screen/state coverage matrix and actual design artifacts/prototypes as requested. Select purposeful visual direction, use licensed/generated assets with provenance. Review design quality against rubric below. |
| D. Implement | Generate real application code in agreed stack (Flutter/React/native/etc. as appropriate), feature modules, navigation, state management, data persistence, integrations, error handling, tests, build config. No placeholder data presented as real backend. If backend unavailable, label fixture/dev mode and required production contract. Use user-provided ads configuration where required; test ad integration in test mode, never fabricate IDs or click real ads. |
| E. Run | Resolve dependencies, compile/build, launch actual target; capture real screenshots for every required screen/state and relevant devices/viewport; run automated interactions and persistence tests. Document exact build/run commands and target environment. No static HTML screenshot substitute for actual native build if native target required. |
| F. Verify parity | Compare behavior IDs, not just screenshot similarity. For each criterion, run observed action and compare outcome, validate data persistence/navigation/permissions/edge states, independent tests. Visual verification checks original design quality and layout regressions; use image diff for regression within target, not exact pixel-copy requirement against reference. |
| G. Repair/deliver | Fix failures and rerun affected tests + regression. Deliver source, runnable build if supported, test report, real screenshots/video traces if requested, coverage ledger, installation instructions, remaining inaccessible features. Do not say 100% parity if unknowns remain. |

Example behavior record (illustrative only): `{"id":"REF-QUIZ-012","reference":{"action":"submit completed quiz","expected":"score appears in history","evidence_id":"ref_trace_012","status":"observed"},"target":{"test_id":"quiz_history_persistence","status":"NOT_STARTED"}}`. Each record includes source version and timestamp, initial state, action, inputs, expected outcome, target test/evidence, implementation refs. Cover permissions, login/logout, empty/error states, offline/network recovery, back/resume, orientation/responsive behavior, data validation and accessibility where applicable. Avoid exact visual similarity as a success metric for original design.

Design quality rubric proposed (0–5 each, documented anchors: 0 absent/broken, 3 usable/consistent, 5 polished and verified): information hierarchy/navigation, visual coherence and spacing, originality, typography/contrast, responsive layout, interaction/motion and reduced-motion handling, accessibility, loading/empty/error states. Require each >=3 and mean >=4 on reviewed key flows before design-quality release; independent human review or calibrated blind reviewer, no self-certified score. Objective checks: no clipping/overflow at agreed viewport sizes, accessible names/focus order, contrast per applicable WCAG target (propose AA for web), touch targets appropriate to platform, functional navigation, no unhandled console/runtime errors. Record explicit exemptions/unknowns. Actual design quality judged from real screenshots and interactions, not mockup or code alone. Functional mandatory criteria require 100% pass or explicit partial-delivery status; inaccessible reference behavior cannot be counted passed.

#### 16.2 Reuse App Factory (conditional)

If actual repository is supplied and license permits, inspect its workflow, Android reader, output filter, command guards, screen diff, source-app audit, ad integration and templates; map any genuinely present module to tool contracts. Wrap existing stable native/JS operations via argv/structured outputs initially, benchmark against alternatives, migrate only with measured need or security reason. Do not preserve a guard as sole sandbox. Do not force existing templates on every app. Record source commit, license, adapted tests, integration evidence. No dependency on Claude Code plugin runtime. If source not available, implement independently and mark reuse deferred, not hallucinated.

APP01–APP06: authorized fixture reference exploration and state graph; feature parity test across observed happy/edge states; original design system and complete screen/state coverage; real target build/launch and screenshots; integration/ads test mode if relevant; missing source/device/backend leads to explicit UNKNOWN/BLOCKED. CAP01–CAP05: backend task, multi-language refactor, terminal dependency recovery, sourced research, data/RAG synchronization fixture (stable IDs, updates/inserts/deletes, duplicate events). Live autonomous tasks require actual model, not scripted model fixture.

### 17. Low latency, profiling, observability and benchmarks (REQ-PERF)

Python-first orchestration is a hypothesis supported by existing local measurements, not a claim it beats C++ everywhere. Latency budget is critical path, not simple sum of concurrent spans. Measure inference TTFT and generation, network, context assembly, queueing, scheduler, tool dispatch, subprocess/browser/build time, verification, DB and IDE transport. Optimize fewer model rounds, stable cached prompt prefixes, selective context, parallel independent work, persistent HTTP/LSP/browser workers, watcher-driven indexing, incremental test selection (full regression before release), bounded outputs, lazy schemas, deterministic operations. Don't turn all tools into model calls. Don't parallelize conflicting edits or compromise verification/security for speed. Use native binaries (rg, Git, compilers) already; add C/C++ extension only after profiler identifies CPU-heavy hot path (e.g. parser, hashing or massive indexing). Compare end-to-end impact and maintainability, release ABI/platform packaging, correctness/security tests and fallback; release only if reproducible improvement, proposed threshold >=20% on measured hot path and meaningful end-to-end impact with no regression. Document Amdahl limit; model network/inference often dominates but measure rather than assume.

Telemetry: OpenTelemetry-compatible spans or standard structured tracing, local exporter by default. `run_id`, turn/action IDs, provider/model/SDK, tool/version, queue/dispatch/execute timings, tokens/cache/cost (actual or labeled estimate), error category, context bytes, files parsed, result sizes, verification status. Monotonic durations, UTC timestamps, correlation IDs. No raw secrets, prompt bodies or hidden reasoning in default metrics. Provide `agent-harness benchmark` and machine-readable JSON/CSV plus human report. Capture CPU/cores, RAM, OS/kernel, Python/Node/SDK/dependency lock/commit, backend image digest, model IDs/effort, network conditions, sample count, cold/warm status, seed where supported, fixture sizes, failures. Measure p50/p95/p99 (p99 requires adequate n), mean and distribution; don't compare different hardware as equivalent. Run warmup then at least 250 local dispatch samples, 100 indexed queries, 30 warm refresh/update samples; cold start separate; use synthetic 1k/10k/100k files under explicit resource limits, plus real repos with known commits and consent. Record all samples/failures; no cherry-picking. Distinguish pure microbench from full turn overhead with journal/IPC.

Proposed release budgets (reference hardware to be recorded and agreed; initial fixtures described in benchmarks):

| Metric | Target / methodology |
|---|---|
| Warm local tool dispatch p95 | <5 ms, 100-line file fixture, no model/network, include validation; report DB/logging separately and full variant. |
| Scheduler overhead p95 | <10 ms, 4 independent no-op/read actions vs direct cost, no actual tool latency. |
| Warm context assembly p95 | <100 ms on agreed 1k-file repo, bounded 20 spans/8k tokens, no full scan. |
| Model-independent turn overhead p95 | <150 ms for fixture with 4 bounded tool results, include journal/context/IPC, exclude external tool and model duration; measure actual span overhead. |
| Watcher update visibility p95 | <500 ms after last edit for 1 eligible small file in 10k fixture (includes debounce), no full rescan in normal path. |
| IDE stream render responsiveness | first streamed event rendered p95 <100 ms after service event, test GUI; no blocking large logs. |
| Cancellation | user request→backend termination or accurate recovery-required status p95 <2 s for bounded fixture; process cleanup measured separately for long build. |
| Regression | same hardware/fixture: no >10% p95 regression in protected local benchmarks without documented tradeoff approval; no quality/security regression. |

Targets not measured yet; if hardware/environment makes target inappropriate, publish measured baseline and seek approval before revising. No hard promise of provider inference latency. Separate cold initialization/first tool acquisition from warm use. Use CPU profiler (cProfile/py-spy or approved equivalent), async timing, memory profile; native changes must include before/after. Ensure profiler not part of default execution path.

#### 17.1 Competitive evaluation

Use pinned official SWE-bench Verified (500 human-validated instances [S23]), SWE-bench Live if selected/pinned, Terminal-Bench pinned version [S24], custom private tasks for real app development/UI, tool recovery, security, context and long-running work. Verify benchmark harness and licenses/version before running; do not assume current leaderboard comparisons are directly comparable. No training/tuning on held-out tests or reading protected solution/test artifacts. Use fresh repo snapshots and identical permitted access, independent verifier. Pilot proposed 20 coding, 10 terminal, 10 private multi-domain tasks, 5 UI/reference-app tasks; expand to full agreed benchmark for release claims. Run repeated trials (3 per pilot where budget allows), record randomness/versions, failures and confidence intervals (bootstrap paired tasks or Wilson for proportions as appropriate). Maintain holdout set and report all tasks, timeouts count as failures. Budget approved by user before paid inference. No public leaderboard score claim from subset.

Two comparisons: (1) harness isolation: same exact model, effort, token/cost limits, tool/network permissions, environment and tasks when competitor exposes equivalents; if not, mark incomparable. (2) product comparison: Claude Code, Cursor, Windsurf in documented actual versions/configs on same task set/hardware where licensing/automation allows, record differences. Don't claim access to proprietary internals or automate product contrary to terms. Optional open baseline simple model loop to isolate value of context/scheduler. Use time to independently verified completion, success rate, cost per successful task (total cost / passed tasks), tokens/model/tool calls, human interventions, regressions, security violations, recovery, false completion rate, UI rubric. Report p50/p95 for successful tasks and all-task timeout/failure separately to avoid survivor bias. Pre-register superiority criterion: proposed non-inferior success within 5 percentage points with confidence interval and >=20% median verified completion latency improvement or >=15% lower cost on paired comparable tasks, no security/quality regression; for an unconditional "beats competitor" claim require statistically credible improvement in agreed task success plus latency/cost and no materially worse critical metrics. This criterion is a proposal, not achieved. If results mixed, report exactly which tasks/metrics improved and which didn't. Product readiness does not require dishonestly claiming superiority.

PERF01–PERF06: repeatable dispatch/scheduler/context/IPC/watcher/cancel metrics, profile baseline, no full-scan warm query, cache hit metrics, cold/warm separation, regression report. BENCH01: reproducible pinned tasks/runner, evidence for each run; BENCH02: actual comparable competitor runs or explicit blocker; BENCH03: no claim without statistical evidence; BENCH04: UI blind review and functional parity evidence.

### 18. Ordered implementation backlog and release phases

Do not start all components simultaneously. Each phase produces working increment, commits, tests and updated ledger. P0 security and truthful execution gates precede broad autonomy. Live validation can run as soon as credentials/environment are approved, but no unsafe backend fallback. Estimated effort deliberately not invented; implementing agent reports actual progress and dependencies. Use small vertical slices, no placeholder milestones.

| Phase | Concrete work items (in order within phase) | Required exit evidence |
|---|---|---|
| 0 — Baseline | P0.1 extract/inspect existing repo, record commit/digest, run original tests and benchmarks; P0.2 add CI, lint/typecheck, lockfile, migrations plan, threat model, ledger, ADRs; P0.3 define versioned contracts and fixture provider | Baseline test logs, known gaps, reproducible setup, no lost behavior. |
| 1 — Safe kernel | P1.1 shared config/policy across CLI/IDE, default read-only; P1.2 typed tool/result/model events and errors; P1.3 action journal + state machine + cancellation/recovery; P1.4 patch/undo/version conflicts and scheduler; P1.5 independent verification gate and budget; P1.6 secret/path policy and sandbox backend probe/test | K01–K08, T01–T10, ST core, Q01–Q08, security suite for enabled paths; command execution remains disabled until backend verified. |
| 2 — Provider and context | P2.1 pin SDKs, implement exact capability profiles/stream/continuation; P2.2 retries/usage/credentials; P2.3 live provider smoke when authorized; P2.4 shared discovery/ignore, incremental watcher, FTS/AST/edges; P2.5 LSP integration; P2.6 token budgets, compaction, caching | M/C/I tests; both actual provider runs required for live claim; no warm full scans; context evidence. |
| 3 — Tool recovery | P3.1 harden offline resolver; P3.2 approved online download and policy; P3.3 sandbox provisioning/cache/lock; P3.4 npm/native capability adapters and project install handling | DPT tests, real dependency install/crop fixture, no unapproved host mutation. |
| 4 — Web and perception | P4.1 search adapters + source evidence (amended 2026-12-10: Exa + Parallel hosted MCP, section 12.1a); P4.2 fetch with enforced egress/SSRF; P4.3 browser worker with real fixture; P4.4 native image artifacts/vision; P4.5 device adapter and fusion | WEB/V tests, real browser screenshots, live vision when approved, device proof or explicit blocker. |
| 5 — IDE product | P5.1 protocol v2/session/event replay; P5.2 host trust/grant broker and credentials; P5.3 chat/plan/context/diff/undo/approval; P5.4 logs/evidence/history/settings; P5.5 real extension host and VSIX; P5.6 CLI/headless parity | IDE01–IDE08, installed extension screenshot, real user workflow, no unsafe message path. Can develop UI incrementally in earlier phases. |
| 6 — Extensibility and domain packs | P6.1 skills/instructions/hooks and optional MCP; P6.2 scoped subagents only if justified; P6.3 repository/backend/research/data tasks; P6.4 reference-app exploration and original design workflow; P6.5 build/run/behavior verification, optional App Factory reuse after audit | X/CAP/APP tests, at least real non-UI task and real app build with screenshots/ledger; unknowns visible. |
| 7 — Performance and release | P7.1 end-to-end instrumentation and benchmarks; P7.2 optimize measured bottlenecks; P7.3 comparative pilots/full agreed eval; P7.4 regression/security review, packaging/rollback, release docs | PERF/BENCH reports, mandatory release checklist; no fabricated competitor claim. |

Order amendment (maintainer, 2026-12-10): P4.5 (Android device adapter) and the reference-app auditing half of P6.4 (autonomous exploration, persisted evidence, structured PRD) are promoted ahead of P4.3/P4.4; see ADR-0011. The design half of P6.4 (original UI/UX), P6.5 functional parity/build verification, project dependency provisioning, P4.3 browser verification and iOS execution remain mandatory and unchanged in scope.

Priority rules: if live provider credentials absent, continue fixture-driven work and mark M07 blocked; if OS sandbox absent, keep execution disabled, implement/test contract in disposable CI environment only with authorized backend; if device unavailable, do browser and fixture work, do not claim Android parity; if external dependency denied, use approved alternative or report blocker. No work should be blocked by optional App Factory source. At each phase stop before irreversible/security-sensitive decision not authorized, request exact required input, continue independent work.

### 19. Release acceptance, tests and operational documentation

Test structure: unit (pure contracts, state transitions, hashes, ranking, parsing); integration (real filesystem/DB/subprocess/package/browser fixture); provider contract (mock/sanitized SDK fixtures); live (explicit credentials and budget, opt-in markers); security (disposable isolation and synthetic canaries); IDE extension-host (real VS Code); end-to-end (actual model task, isolated execution, protected verifier); benchmarks (pinned independent tasks). Mark skipped/blocked with reason; CI does not count skip as pass for mandatory release. Use pytest, Node test runner, VS Code Electron testing, appropriate static analysis and typecheck. Dependency audit, license inventory/SBOM and lockfile, reproducible artifact hashes. CI matrix Python 3.12/3.13, Linux reference; other OS supported only when tested. Pin CI actions/dependencies; no secrets in fork/untrusted PR jobs. Live tests separate command and explicit spend. Synthetic fixtures must not use real sensitive data. Include failure injection for crash, network, malformed model output, missing tool, denied permission, dirty editor, stale index and duplicate events. Golden tests for protocol/schema versions and migrations. Test actual installed wheel/VSIX, not only source tree.

Release gates (all applicable mandatory; blocked gate means engineering preview, not production-ready):

- G0 Reproducible setup, migration from v0.2, all baseline regressions and new offline tests pass; exact dependency lock and install instructions.
- G1 Real OpenAI and Anthropic multi-turn tool/verification runs on selected profiles, metered usage, native image live tests for supported models, no misleading unsupported capability.
- G2 Verified execution isolation and shared permissions across IDE/CLI/MCP/dependencies/browser; adversarial tests pass and security review documented; no high/critical known exploitable issues. No production hostile multi-tenant claim.
- G3 Real IDE extension host installed/run, chat, approvals, diff/undo, cancel/resume/history verified; CLI parity; user docs.
- G4 Incremental context correctness and performance, cross-language parsing/LSP coverage documented, provider-safe long-session compaction.
- G5 Real approved dependency recovery, live web search/fetch, real browser and Android/device coverage if advertised, actual image artifacts. Missing device means Android feature remains marked experimental/blocked; cannot declare full requested parity.
- G6 General-purpose live tasks and actual original application build/functional screen coverage with evidence; all mandatory reference behavior pass or partial label.
- G7 Reproducible latency targets and regression assessment; comparative benchmark results if making competitor claims; release notes state exact measured scope.
- G8 Operational readiness: installation/doctor, user configuration, permission guide, threat model, known limits, data retention/export/delete, backup/migrations/rollback, troubleshooting, telemetry policy, API/protocol schemas, tool catalog, architecture ADRs, test logs and artifacts. Operator-approved distribution.

Required documentation files: `README.md` quickstart, `docs/architecture.md`, `docs/protocol.md` with schemas/examples and error codes, `docs/tools.md` with permissions and side effects, `README.md#providers` model config and tested profiles, `docs/design.md#threat-model`, `docs/security/isolation.md`, `docs/ide.md`, `README.md#dependencies`, `docs/context.md`, `docs/web-vision.md`, `docs/capability-packs.md`, `docs/testing.md`, `docs/benchmarks.md`, `docs/decisions/`, `PROGRESS.md#changelog`, `docs/release-checklist.md`, `docs/requirement-ledger.*`. Keep docs aligned with real implementation, do not claim planned feature shipped.

### 20. Requirement traceability and coding-agent deliverable format

| Requirement | Section | Main test IDs | Phase |
|---|---:|---|---:|
| REQ-ARCH Python-first independent kernel, native only measured | 4,17 | baseline, PERF | 0,7 |
| REQ-COMPAT Claude Code-aligned independent patterns | 5,13,14 | X,IDE,K | 1,5,6 |
| REQ-KERNEL / REQ-SCHED adaptive loop, cancellation, budgets | 6 | K01–K08 | 1 |
| REQ-MODEL / REQ-COMPACT both SDKs, native continuity, context | 7 | M01–M09,C01–C04 | 2 |
| REQ-TOOLS validated deterministic tools | 8 | T01–T10 | 1 |
| REQ-SEC / REQ-EXEC permission and execution isolation | 9 | S01–S12 | 1–5 |
| REQ-INDEX / REQ-LSP synchronization and code intelligence | 10 | I01–I06 | 2 |
| REQ-DEPS safe dynamic acquisition | 11 | DPT01–DPT08 | 3 |
| REQ-WEB independent search/fetch/browser | 12 | WEB01–WEB06,V04 | 4 |
| REQ-VISION / REQ-DEVICE native vision and interaction | 12 | V01–V08 | 4 |
| REQ-STATE / REQ-EXT durable session and extensibility | 13 | ST01–ST06,X01–X05 | 1,6 |
| REQ-IDE real IDE and shared CLI | 14 | IDE01–IDE08 | 5 |
| REQ-VERIFY independent verification | 15 | Q01–Q08 | 1 |
| REQ-CAP / REQ-APP general-purpose and original app development | 16 | CAP01–CAP05,APP01–APP06 | 6 |
| REQ-PERF low latency and competitor evaluation | 17 | PERF01–PERF06,BENCH01–BENCH04 | 7 |

At the end of each phase, provide: scope/requirement IDs; actual files/commit/diff; commands run and exact results; evidence artifact paths and hashes; security/latency changes; failed/skipped checks and precise blockers; decisions taken and why; next phase and unresolved approvals. Maintain `PROGRESS.md` and machine-readable ledger; statuses based on evidence. For every user-visible claim identify test or source. Use the supplied `PHASE_LEDGER_TEMPLATE.md` as format. The coding agent must perform work, not merely rewrite this plan or produce a polished README.

### 21. Public technical references (verified documentation, not private implementation)

Consult these primary sources when implementing and verify pinned SDK/version-specific contracts again at implementation time. They support observable behavior and API mechanisms; all architecture choices, defaults and test criteria above are independent proposals. No proprietary Claude Code/Cursor/Windsurf source was accessed in this plan.

- [S1] Claude Code, How it works: https://code.claude.com/docs/en/how-claude-code-works
- [S2] Claude Code permissions: https://code.claude.com/docs/en/permissions
- [S3] Claude Code sandboxing: https://code.claude.com/docs/en/sandboxing
- [S4] Claude Code hooks: https://code.claude.com/docs/en/hooks
- [S5] Claude Code skills: https://code.claude.com/docs/en/skills
- [S6] Claude Code subagents: https://code.claude.com/docs/en/sub-agents
- [S7] Claude Code project memory: https://code.claude.com/docs/en/memory
- [S8] OpenAI Responses API migration: https://developers.openai.com/api/docs/guides/migrate-to-responses
- [S9] OpenAI function calling: https://developers.openai.com/api/docs/guides/function-calling
- [S10] OpenAI streaming: https://developers.openai.com/api/docs/guides/streaming-responses
- [S11] OpenAI reasoning: https://developers.openai.com/api/docs/guides/reasoning
- [S12] OpenAI prompt caching: https://developers.openai.com/api/docs/guides/prompt-caching ; vision: https://developers.openai.com/api/docs/guides/images-vision ; web search: https://developers.openai.com/api/docs/guides/tools-web-search
- [S13] Anthropic tool use: https://platform.claude.com/docs/en/agents-and-tools/tool-use/how-tool-use-works
- [S14] Anthropic tool context: https://platform.claude.com/docs/en/agents-and-tools/tool-use/manage-tool-context
- [S15] Anthropic prompt caching: https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- [S16] Anthropic context editing: https://platform.claude.com/docs/en/build-with-claude/context-editing
- [S17] Anthropic web tools: https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool ; https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-fetch-tool ; computer use: https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool (verify current vision and streaming reference via docs index when pinning SDK)
- [S18] VS Code webviews: https://code.visualstudio.com/api/extension-guides/webview
- [S19] VS Code Workspace Trust: https://code.visualstudio.com/api/extension-guides/workspace-trust
- [S20] VS Code extension testing: https://code.visualstudio.com/api/working-with-extensions/testing-extension
- [S21] Playwright Python locators, screenshots and accessibility snapshots: https://playwright.dev/python/docs/locators ; https://playwright.dev/python/docs/screenshots ; https://playwright.dev/python/docs/aria-snapshots
- [S22] Android Debug Bridge: https://developer.android.com/tools/adb
- [S23] SWE-bench Verified: https://www.swebench.com/verified.html
- [S24] Terminal-Bench: https://www.tbench.ai/
- [S25] Claude Code programmatic/headless usage for development/benchmark reference (not runtime dependency): https://code.claude.com/docs/en/headless

### 22. Final instruction to the implementing agent

Start Phase 0 using the existing v0.2 source. Record verified baseline, decisions and tests. Implement Phase 1 as the first safe vertical slice. Proceed through the dependency-ordered backlog, delivering working code and independent evidence, while requesting only decisions that genuinely require user input. Never substitute mock outputs for live execution, never silently change requirements, never install unapproved host software, and never label the result production-ready or superior to another coding agent without passing the corresponding gates.

<a id="phase-ledger-template"></a>

### Implementation progress and verification ledger — template

Copy into repository `PROGRESS.md` and maintain a structured equivalent at `docs/requirement-ledger.json` or CSV. This template is not evidence of implemented features.

#### Run / phase metadata

- Phase and work item IDs:
- Repository commit or content digest (before/after):
- Working tree / existing user changes:
- OS, architecture, CPU/RAM, Python, Node, SDK and lockfile versions:
- Execution backend, sandbox/image digest, permission profile:
- Provider/model ID (fixture or live), usage/budget if applicable:
- Approved decision IDs / pending decisions:
- Scope and exclusions:

#### Requirement ledger

| Requirement ID | Expected measurable behavior | Status | Implementation ref | Test ID | Evidence ref | Observed result / blocker |
|---|---|---|---|---|---|---|
| REQ-KERNEL | Example: do not execute incomplete tool JSON | NOT_STARTED | — | K02 | — | — |

Allowed statuses: NOT_STARTED, IN_PROGRESS, PASSED, FAILED, BLOCKED, NOT_APPLICABLE (reason required). Never equate mocked test PASS with live feature validation. For each evidence record add timestamp, source type, environment, path/hash and scope.

#### Test execution log

| Check/test ID | Exact command / fixture | Exit code | Passed / failed / skipped | Evidence artifact | Notes |
|---|---|---:|---|---|---|
| BASELINE | `PYTHONPATH=src python -m pytest -q` | pending | pending | — | Run on current source |

#### Decision log

| ADR / D ID | Question | Decision or pending | Reason / alternatives | Impact | Approval |
|---|---|---|---|---|---|
| D02 | Actual execution backend | pending | Keep disabled until verified | Blocks live isolated execution only | — |

#### Blocker record

- Requirement / test ID:
- Exact failing command or action:
- Sanitized output/error and exit code:
- Alternatives attempted and results:
- Missing capability, permission or external dependency:
- Exact operator input needed (never secret value):
- Safe work that can continue independently:

#### Phase summary

- Actual files and commits changed:
- Verified behavior and evidence:
- Security review and remaining risk:
- Latency measurement (method, fixture, sample count, environment, p50/p95; distinguish estimate from measurement):
- Failed/skipped/unverified requirements:
- Next work item and required decisions:

#### Machine-readable record example (illustrative, not actual result)

```json
{
  "requirement_id": "REQ-KERNEL",
  "test_id": "K02",
  "expected": "Incomplete tool arguments do not execute",
  "status": "NOT_STARTED",
  "implementation_refs": [],
  "evidence_ids": [],
  "observed": null,
  "environment": null,
  "timestamp": null,
  "blocker": null,
  "next_action": "Add a failing provider stream fixture and implement the validation gate"
}
```

<a id="threat-model"></a>

## Threat model (Phase 1 snapshot, 0.3.0.dev0)

Scope: single local Linux user, VS Code extension or CLI, private stdio transport, no listening port. Not a multi-tenant or hostile-code certification. Reviewed against plan section 9; residual risks are listed, not hidden.

### Assets
User workspace files and uncommitted work; secrets in the workspace, environment and home directory; provider API keys; local state (transcripts, journal, index, pre-image blobs); host integrity.

### Trust boundaries
1. Operator (CLI flags / VS Code modal) → Service: only the operator grants modes, backends and budgets. Model output and webview messages are never grants.
2. Service (Python control plane, holds provider keys) → tools → workspace.
3. Service → command backend (`disabled` default; `sandbox` = bubblewrap + seccomp + cgroup scope, verified by self-test and adversarial tests, see ADR-0005; `trusted-local` = host user, NOT isolation; `docker` = unverified).
4. Service → external services: model provider (operator consent), Brave search (opt-in).
5. Untrusted inputs: repository content, tool/command output, web results, model output, images.

### Threats, controls, status

| Threat | Control in code | Status / residual |
|---|---|---|
| Path traversal, absolute paths, symlink escape | `Tools.path` relative-only, per-component symlink refusal, resolve check; `O_NOFOLLOW` on final open | Tested. Parent-dir swap race remains (no `openat2`). |
| Hard-link alias to outside file | `st_nlink>1` refused on read; writes use atomic replace (never write through a link) | Tested (T hardlink canary). |
| Secret files read/searched/indexed | Hard-deny names/suffixes; same predicate filters rg output, Python fallback and index | Tested with fake rg emitting `.env`/`.git`/`.key` lines. `.gitignore` not honoured by fallback/index. |
| Secrets leaking to provider/UI/journal | Redaction of tool results + verifier output; sanitized error strings | Best effort; tested canaries. Not perfect detection. Index DB / blobs unredacted locally (0600/0700). |
| Model destroys secrets by writing back redacted text | Write refused if placeholders increase | Tested. |
| Privilege widening on resume / CLI bypass | Policy fingerprint + persisted budgets; CLI uses Service; shared workspace lock | Tested (K05, K08). |
| Model self-authorizing execution | `confirm_execution` only from operator path; mode/backend consistency checks | Tested. Webview path still trusts the extension host modal (Phase 5 grant broker pending). |
| Duplicate/blind replay after crash | Intent journal, hash reconciliation, `recovery_required` | Tested (K04, K06). External command effects can never be reconciled → always UNKNOWN. |
| Agent tampering with its own verifier | Hash-pinned verifier file args | Tested. Directories (pytest discovery) not pinned. |
| Stale bytecode falsifying verification | `PYTHONDONTWRITEBYTECODE=1` in backends | Fixed baseline defect; tested by K01. |
| Hostile code via commands | `sandbox` backend (ADR-0005): namespaces, read-only root, hidden home/run/tmp, seccomp, no network, no caps, cgroup memory/tasks limits, scope kill, self-test gate with no fallback | Tested by 14 adversarial tests (`tests/test_env.py`). Residual: shared kernel; workspace mounted directly; protected paths only if pre-existing; no disk quota. `docker` backend still unverified. |
| Child process inherits provider keys | sandbox `--clearenv` (canary-tested); env allowlist for trusted-local/rg/resolver | `HOME` still passed in trusted-local. |
| Unbounded local data growth | — | Pre-image blobs and events unbounded; retention policy pending (D06). |
| Sandboxed command reaching host services (docker.sock, D-Bus) | `/run` hidden, `socket(AF_UNIX)` denied by seccomp, separate network namespace | Tested. |
| Private context sent to an unintended endpoint | Base URL from environment only, https (http loopback only), no credentials/query in URL, model must be listed by that endpoint, endpoint pinned per run | Tested offline. Operator remains responsible for trusting the endpoint they configure. |
| Provider error text leaking request data | Errors reduced to category + HTTP status | Tested (429 with key-like text). |
| IDE webview injection | Strict CSP, nonce, `textContent` rendering (v0.2) | Not re-tested in a real VS Code host (Phase 5). |
| Model-driven package installation / typosquat (ADR-0008) | Only operator-catalog tools; detection only from failed exec of an exact catalog executable name; no installs inferred from stderr or imports | Tested (`test_ordinary_failures_are_not_treated_as_missing_dependencies`). |
| Tampered or substituted artifact | Approved sha256/sha512 checked before install; remote needs `policy.online` + tool approval + origin allowlist, https, no redirects, no proxy env/netrc, size and time limits | Tested (DPT02, DPT07, DPT08). Provenance is the operator-reviewed lock; signatures/attestations not checked. |
| Install-time code execution | Wheels only (`--only-binary`), npm `--ignore-scripts`, archives with `tarfile` `data` filter; installs offline through the run's backend (sandbox: no network, cache entry the only writable path) | Tested (postinstall marker, traversal archive). trusted-local installs run on the host as the user. |
| Poisoned or partially written tool cache | Per-key cross-process lock; `ready.json` manifest of every file's sha256 written last; re-verified on every reuse; corrupt/unpublished entries replaced | Tested (DPT03, DPT04, SIGKILL mid-install). In trusted-local, an installer orphaned by SIGKILL can keep writing until it exits; the sandbox kills it (`--die-with-parent`). |
| Catalog rewritten by the model or a command | Catalog outside workspace, owner-only, not world-writable; hidden from sandboxed commands; cache bound read-only to tools | Tested (`test_catalog_is_operator_controlled`, `test_sandboxed_commands_cannot_read_or_change_the_catalog_or_cache`). |
| Credentials reaching installers or tools | Filtered environment (trusted-local), `--clearenv` (sandbox) | Canary-tested for OPENAI/ANTHROPIC/AWS/NPM/PIP variables. |
| Replaying an uncertain effect after provisioning | `provisioning` journal: `EXECUTE` committed before the original operation; recovery marks NOT_APPLIED only without it, otherwise `recovery_required` | Tested (crash at READY and at EXECUTE). |
| Index exposing denied or ignored files (ADR-0009) | Index eligibility = shared `workspace_path` policy + hidden/generated rules + `.gitignore` + operator exclusions, also for watcher/IDE/agent notifications; newly denied rows purged on next sync | Tested (`test_policy_denied_hidden_and_ignored_paths_…`, ignore-change test). Global `core.excludesFile` not read. |
| Language server executing project code | Headless server starts only with `sandbox`/`trusted-local`, through `Executor.spawn` (sandbox: same bwrap/seccomp/cgroup policy); operator-configured command only (VS Code machine setting / CLI) | Tested with the Dart server in the sandbox. trusted-local runs it as the host user. |
| Forged IDE messages (documents, file events, language answers) | Host ops accepted only from the extension host (webview messages are allowlisted in `extension.js`); paths outside the workspace dropped; language answers are data, positions re-validated by the model's next file read | Protocol-tested; no real VS Code host run. |
| Edits clobbering unsaved editor work | `write_file`/`edit_file` return `CONFLICT` while the IDE reports the file dirty; edits remain hash-guarded | Tested. Depends on the IDE reporting state (CLI has no editor). |
| SSRF through web_fetch or provider extraction (ADR-0010) | http/https on default ports only; no credentials in the URL; every resolved address must be global (IPv4/IPv6, mapped forms); connection pinned to the checked address (Host/SNI kept); each redirect re-validated (max 5); the same check runs before a URL is sent to Exa/Parallel | Tested (MCP-W18, 24 cases). No dev-local grant; robots.txt not consulted. |
| Data exfiltration through search queries | Queries are refused if they contain a likely secret or the workspace/home path, or exceed 400 characters; no session id or model name is sent; per-run query budget | Tested (MCP-W15, W14). Redaction patterns are not exhaustive. |
| Malicious or compromised MCP server | Fixed https endpoints; tool allowlist; server tool descriptions and instructions never shown to the model; arguments validated locally; 1 MB response cap; deadlines; results labelled untrusted | Tested (MCP-W02, W09, W10). Returned page text can still carry prompt injection; it is data, and tools never gain permissions from it. |
| Unexpected paid usage | Anonymous by default even when keys exist; a key is used only for providers listed in `AGENT_HARNESS_WEB_AUTH` | Tested (MCP-W16). |
| Agent acting on the wrong device or app (ADR-0011) | Device tools exist only with an operator grant (one adb serial, one package) that is part of the resume policy fingerprint; actions refused while another app is in front; boot-id check per read (`STALE_TARGET`) | Tested (grant/policy test; foreground refusal in code). |
| Destructive, paid or external actions during an audit | Labels matching delete/reset/buy/purchase/upgrade/pay/subscribe/sign out/send/share/post (and similar) are recorded `blocked`, never tapped, unless the operator authorizes the label pattern | Live: fixture's own log shows no PURCHASE/RESET in any run; simulated test for unauthorized Delete. Label matching is a heuristic: an unlabeled destructive control is not recognized (recorded as needing visual interpretation only when it has no text/label/id). |
| Shell injection through adb `input text` / package / serial | Typed text limited to `[A-Za-z0-9 ._@-]{1,64}`; package and serial strict formats; keys from a fixed map | Tested (metacharacter cases). |
| Killing other automation on a shared device | Only our own MCP child process group is killed (SDK); Maestro's on-device driver force-stopped only if its pid is the one this run started; mobilecli/uiautomator/foreign driver → `DEVICE_BUSY` | Tested with a scripted `ps`; App Factory's `pkill` approach not reproduced. |
| Two runs driving one device | Machine-wide `flock` lease per serial under the state home; released by the kernel if the holder dies | Tested (exclusive; released after holder SIGKILL). |
| Maestro MCP tools beyond screen reading (`run` executes flows/scripts; `run_on_cloud` uploads app binaries) | Allowlist: only `inspect_screen` is ever called; taps and launches go through adb | By construction (single call site). |
| Reference-app content steering the model | Screen text reaches the model only through `device_screen` results and the ambiguous-input question, as data; reasoner output is re-validated against the input charset and tried once | Partially tested (simulated reasoner). |
| Agent weakening its own evaluation (ADR-0012) | Verifier argv files and directories pinned by digest; operator `--protect` paths refused to file tools and digest-checked at every finish (also with no verifier); counts parsed so zero-test or skipped-test passes fail; baseline classification | Tested with real pytest: skip-marker cheat, protected write, shell rewrite of protected file, acceptance criteria rewrite, zero tests (tests/test_core.py). Runner output formats outside the parsed set fall back to exit status, reported as such. |
| Edited ledger or evidence presented as release proof | `python -m agent_harness.ledger` recomputes status: PASSED needs existing evidence matching its SHA256SUMS | Tested; SHA256SUMS themselves live in the repository (a coordinated edit of both is detectable only via git history). |
| Skill as an injection or escalation vector (S07, ADR-0012) | Only operator-approved skills (tree digest, re-checked at every load); a skill is guidance and never grants tools (`allowed-tools` reported, not honoured); resources readable only inside the skill directory, text only, no links; scripts never executed by the skill system; skills in the resume policy | Tested (tests/test_env.py). Skill text still reaches the model as instructions; its influence is bounded by the run policy, not removed. |
| Installing an unexpected build on the device | `device_install` only with the grant's `install` flag; APK must be in the workspace and its package (aapt2) equal the grant's; plain `adb install -r` without -g/-d | Live (build-readiness run); package mismatch refused before any adb call (tested with a real aapt2 and APK). |
| Silent loss of user input under an endpoint image cap (ADR-0013) | Only harness-made tool-image messages are replaced, oldest first, through the same validated publish path as pruning; originals stay in the transcript and artifact store; user-attached images are never replaced and an over-limit attachment is refused at start | Tested with a mock server enforcing the documented 422 (tests/test_providers.py). |
| Spend beyond the operator's token budget (ADR-0013) | `--strict-tokens` reserves input + output before each request and does not send a request that cannot fit; unknown usage stops a budgeted run | Tested offline. On Chat Completions endpoints the input side is a character estimate: overshoot is possible and recorded as `budget_overshoot`. No financial (price) limit exists. |
| Third-party skill content with executables or downloads (ADR-0013) | Impeccable reduced to a text-only package (three unmodified references, licence, notice, attribution, provenance; no scripts); approval stays an operator action by digest | Package digest reproducible across builds; scripts path not readable through `skill_read`. |

<a id="decisions"></a>

## Architecture decision records

One section per decision, oldest first. Link to a decision as `docs/design.md#decisions#adr-NNNN`.

<a id="adr-0001"></a>

### ADR-0001: Baseline import, local VCS, reproducible dev environment

- Status: accepted (implementing agent, reversible). Date: 2026-12-09.
- Context: supplied v0.2 tree had no VCS. Plan P0.1 requires a recorded commit/digest.
- Decision: content digest of the unmodified tree `306c81bd06182357b65bd1fa60b667ea4cb16d42fbbbc527a71da79086a587c7` (sha256 over sorted per-file sha256 lines, excluding `.git`/`__pycache__`); local `git init` with one baseline commit `950840c`. No remote, no push. Subsequent changes are left uncommitted for maintainer review (agent commit attempts were denied by the session permission policy).
- Dev environment: `uv venv --python 3.12 .venv` + `uv pip install -e '.[providers,test]'` (Python 3.12.16, the plan's CI minimum; host system Python is 3.14.4).
- Lockfile (`uv lock`) and lint (`ruff`) were attempted and denied by the session permission policy → BLOCKED, maintainer action needed.
- Baseline finding: `test_real_edit_and_verify` failed on this host (stale `.pyc` written into the workspace by the verifier). Fixed in product code (`PYTHONDONTWRITEBYTECODE=1` for command backends), test unchanged.

<a id="adr-0002"></a>

### ADR-0002: CLI and IDE share one Service, policy and workspace lock; read-only default

- Status: accepted for Phase 1 (plan P1.1, K08, REQ-COMPAT). Migration affects CLI users — maintainer review requested.
- Context: v0.2 CLI duplicated validation, enabled writes by default, allowed absolute image paths, and could change web search on resume. The IDE service was stricter. The plan requires one policy for all frontends.
- Decision:
  - `agent_harness.cli` is a thin client of `agent_harness.ide.Service` (in-process). All validation lives in `Service.handle`.
  - Permission modes `inspect` (default) / `edit` / `execute`. Protocol-1 clients that send only `allow_write`/`execution` are mapped (`execution!=disabled` → execute, `allow_write` → edit, else inspect). Contradictions are rejected. `execute` ⇔ a non-disabled backend + `confirm_execution: true` (CLI: typing `--execution` is the operator grant).
  - Workspace `flock` moved to one per-user directory (`$AGENT_HARNESS_LOCK_DIR` or `~/.local/state/agent-harness/locks/<workspace-id>.lock`), so CLI and IDE exclude each other even with different state dirs.
  - Each run stores a policy fingerprint (tool set, executor, image) and budgets; resume/recover require an identical fingerprint and reuse persisted budgets (no widening on resume).
  - Fixture (mock) provider selectable only when the operator sets `AGENT_HARNESS_FIXTURE_PROVIDER=1`.
- Alternatives: keep two policy paths (rejected: K08 bypass risk); a separate daemon for CLI (deferred: Phase 5 protocol v2).
- CLI migration (v0.2 → 0.3.0.dev0):
  - Writes need `--mode edit` (previously on by default).
  - Runs live in `--state-dir` (default `~/.local/state/agent-harness/ide`, shared with `agent-harness-ide`). `--state PATH` is accepted only with `--inspect` for old databases (migrated in place to schema v2, see ADR-0003).
  - `--image` must be workspace-relative.
  - `--inspect` output is the service summary (status, counters, budgets, policy, action journal).
  - New: `--recover`, `--undo`, `--probe`. Exit codes unchanged (0 checks_passed, 3 unverified, 4 paused, 2 config error, 1 other).

<a id="adr-0003"></a>

### ADR-0003: Per-action journal, hash-based reconciliation, owned-change undo, verification limits

- Status: accepted for Phase 1 (P1.3–P1.5; K04, K06, K07, Q-series, ST01).
- State schema v2 (`schema_versions` table; v0.2 DBs detected as v1 and migrated in place; newer schema refused). New `actions` table keyed `(run_id, turn, call_id)`; stores effect class, args digest (not args), path/before/after hashes, status, ok, code, committed mutations.
- Commit protocol: intents + `executing` checkpoint in one SQLite transaction before any effect; outcomes + next checkpoint in one transaction after the batch.
- Reconciliation (no blind replay): `read`/`none` → NO_EFFECT; file writes → NOT_APPLIED if current hash = expected pre-image, APPLIED if it equals the known post-image (`write_file` only), else UNKNOWN; commands → UNKNOWN. Runs on cancel/timeout/error inside the kernel and via operator `recover` after a crash (status `executing` or `running`). Any UNKNOWN → status `recovery_required` (terminal; start a new run after inspection).
- Undo: `write_file`/`edit_file` store pre-images in a private content-addressed blob dir (state dir, 0700). `undo` replays committed mutations in reverse, restoring only files whose current hash equals what the run wrote; stops with CONFLICT otherwise. Never uses git reset.
- Verification gate: verifier argv elements naming existing files are hash-pinned at run creation; a change → `blocked`. Two identical consecutive failures → `blocked`; more than `max_repairs` (3) failures → `failed_checks`. Verifier output is redacted. New statuses are additive; v0.2 transport statuses unchanged.
- Limitations: no cross-file transaction manifest yet; `edit_file` has no recorded post-image (UNKNOWN if interrupted mid-change by something else); blob retention unbounded (retention policy pending, D06); directories used by verifiers (e.g. pytest discovery) are not pinned.

<a id="adr-0004"></a>

### ADR-0004: Shared file policy hardening, structured errors, best-effort secret redaction

- Status: accepted for Phase 1 (P1.2, P1.6; T-series, S01–S04 partial).
- File policy: one `Tools.path`/`allowed` predicate used by list/read/write/edit/index and now applied to every `search_code` output line (rg globs are no longer the only filter). Python fallback search when `rg` is absent (skips hidden files; does not honour `.gitignore` — documented shortcut). Hard-deny list extended (`.gnupg .docker .kube .netrc .pypirc .npmrc id_* *.p12 *.pfx *.jks *.keystore`). Reads use `O_NOFOLLOW` + `fstat` and refuse `st_nlink>1` (hard-link aliasing). Residual: parent-directory swap race (no `openat2` walk).
- Errors: `Result.code` from the plan's taxonomy; messages never include `str(OSError)` (absolute host paths).
- Redaction (`security.redact`): known token formats, PEM private keys, bearer tokens, quoted secret-like assignments and `.env`-style uppercase assignments (incl. `read_file`/`search_code` line prefixes); value-only replacement so code stays readable. Applied to all tool results and verifier output before model/journal/UI. Writes that would add redaction placeholders are refused (prevents destroying the real secret). Literal-substring prefilters keep cost ~20 µs on ordinary 100-line text, ~0.5 ms on 12 KB source with secret-like words.
- Not a guarantee: no entropy detection, no user-configurable patterns, index DB and pre-image blobs hold unredacted local content.
- Measured trade-off (same host, n=250, see `docs/evidence/phase1.json`): warm read p50 0.28→0.31 ms, four-read batch p50 1.19→1.33 ms (~+10%). p95 on this host is noisy (0.33–1.9 ms across repeats). Exceeds the plan's 10 % regression threshold at the margin → maintainer approval requested (D10).

<a id="adr-0005"></a>

### ADR-0005: Command sandbox = bubblewrap + seccomp-bpf + systemd cgroup scope (decision D02)

- Status: accepted. Maintainer direction (2026-12-09): use the same sandbox approach as Claude Code and comparable agents, specified exactly.
- Implementation: `src/agent_harness/sandbox.py`, `Executor(mode='sandbox')` in `src/agent_harness/execution.py`. Tests: `tests/test_env.py` (14 real adversarial tests). Evidence: `docs/evidence/phase1.json#probe-sandbox.json`, `pytest.txt`.

#### Sources checked (2026-12-09)
- Claude Code sandboxing docs and `anthropics/sandbox-runtime` (Apache-2.0): Linux = bubblewrap with network namespace removal, optional seccomp blocking Unix-socket creation, a second filter blocking namespace/mount syscalls; macOS = Seatbelt. Network leaves only through host-side HTTP/SOCKS proxies with a domain allowlist that starts empty. Writes limited to the working directory and temp; reads allowed broadly ("no built-in credential deny list").
- OpenAI Codex CLI docs: Linux = bubblewrap + seccomp (Landlock legacy); `workspace-write` default with network off; `.git` and agent config read-only inside writable roots; refuses when the policy can't be enforced.
- Gemini CLI: containers on Linux (not followed: heavier, image management).

#### Exact policy (Linux x86_64)

Host invocation: `systemd-run --user --scope --quiet --collect --unit=agent-harness-<rand> -pMemoryMax=2G -pMemorySwapMax=0 -pTasksMax=512 -- prlimit --core=0 --fsize=1073741824 --nofile=4096 -- bwrap …`. Helpers are resolved only from `/usr/local/bin:/usr/bin:/bin`.

| Layer | Setting |
|---|---|
| Namespaces | `--unshare-all --unshare-user --disable-userns` → new user, mount, pid, net, ipc, uts, cgroup namespaces; nested user namespaces impossible |
| Lifecycle | `--die-with-parent --new-session`; pid namespace collapses with its init; after every command `systemctl --user stop <unit>.scope` kills anything left in the cgroup; on timeout/cancel the host process group is SIGKILLed |
| Filesystem base | `--ro-bind / /`, fresh `--dev /dev`, fresh `--proc /proc`, `--tmpfs /dev/shm` |
| Hidden (empty tmpfs) | `/home /root /tmp /var/tmp /run /mnt /media /srv`, and `$HOME` if outside these. Hides credentials, other users, the harness state/journal/blobs, `/run/docker.sock`, D-Bus and X11 sockets |
| Writable | the workspace (`--bind`), plus in-sandbox tmpfs `/tmp` (`HOME=/tmp/home`) |
| Read-only inside workspace | existing top-level `.git .vscode .idea .claude .agents .codex .mcp.json .envrc .gitconfig .bashrc .bash_profile .bash_login .profile .zshrc .zprofile .zshenv` |
| Extra reads | operator-only `sandbox_read` / `--sandbox-read DIR` (≤16 absolute, existing, symlink-free dirs), mounted read-only; part of the policy fingerprint |
| Network | new network namespace, loopback only. No proxy. Equivalent to Claude Code/Codex with an empty domain allowlist |
| Environment | `--clearenv`; only `PATH=/usr/local/bin:/usr/bin:/bin HOME=/tmp/home TMPDIR=/tmp LANG=C.UTF-8 TERM=dumb PYTHONDONTWRITEBYTECODE=1` |
| seccomp (classic BPF, `--seccomp FD` from a memfd) | non-x86_64 audit arch → kill process; x32 syscalls → ENOSYS; `unshare setns mount umount2 pivot_root open_tree move_mount fsopen fsconfig fsmount fspick mount_setattr add_key request_key keyctl bpf perf_event_open userfaultfd` → EPERM; `clone3` → ENOSYS (libc falls back to `clone`); `clone` with any `CLONE_NEW*` flag → EPERM; `socket(AF_UNIX, …)` → EPERM (`socketpair` allowed) |
| Privileges | no capabilities (`CapEff=0`), `NoNewPrivs=1` |
| Limits | memory 2 GiB with no swap (OOM kill), 512 tasks, core dumps off, 1 GiB max file, 4096 fds |
| Gate | before the first command, `probe()` runs an in-sandbox self-test (seccomp mode 2, NoNewPrivs, CapEff 0, `/` read-only, `/run` empty, home hidden, only `lo` in `/proc/net/dev`) and reads the scope's limits from the host via `systemctl show`. Any failed check → every command refused with `UNSUPPORTED`. **No fallback** to trusted-local or Docker |

#### Deviations from the references (deliberate)
- Stricter reads than Claude Code: the home directory is hidden (Claude Code reads it by default and has no credential deny list).
- Resource limits (Claude Code/Codex document none).
- Unconditional no-fallback (Claude Code falls back to unsandboxed unless `failIfUnavailable`).
- Plan §9.2 prefers a staged snapshot/worktree over mounting the real workspace. The references mount the real workspace and so do we, per maintainer direction; mitigations: protected paths, action journal marks every command effect `UNKNOWN`, undo covers file-tool edits only.

#### Residual risks (known, documented)
- Linux kernel attack surface remains (shared kernel; not a VM). Not suitable for hostile multi-tenant use.
- Protected paths only if they exist at command start and only at the workspace root (nested `.git`, newly created `.git`/hooks are writable). Same limitation as Claude Code on Linux. Code written into the workspace (scripts, git hooks in new repos, build files) can execute later outside the sandbox when the user runs it.
- `/sys`, `/etc`, `/usr`, `/var` readable (information disclosure only; same as references).
- Disk usage in the workspace is bounded only per file (1 GiB) — no quota.
- No network allowlist proxy yet (Phase 4: HTTP/SOCKS proxy outside the sandbox, bridged via a bind-mounted Unix socket, allowlist + resolved-IP denial as in sandbox-runtime). Until then dependency installs inside the sandbox cannot download.
- x86_64 only; aarch64 needs its own syscall table. macOS (Seatbelt) not implemented.
- Requires a systemd user session (`XDG_RUNTIME_DIR`); headless CI without one → sandbox unavailable (refused, not degraded).

<a id="adr-0006"></a>

### ADR-0006: Provider endpoints, model discovery, token budget, D10 result, platform support

- Status: accepted. Maintainer direction (2026-12-09): providers are OpenAI-compatible or Anthropic; the operator supplies base URL and API key locally; the agent fetches the endpoint's models; live tests capped at 1M tokens per provider; target Linux, macOS and Windows.

#### D03 — models and credentials (resolved: no IDs in the repository)
- Configuration only through the process environment (never chat, settings files or the repo): `OPENAI_API_KEY` + optional `OPENAI_BASE_URL`; `ANTHROPIC_API_KEY` + optional `ANTHROPIC_BASE_URL` (the official SDKs' own variables).
- Base URL rules: `https` required; plain `http` only for `localhost`/`127.0.0.1`/`::1`; credentials or query strings in the URL are rejected. Stored/displayed form strips both.
- API flavour for `openai`: Responses API when the host is `api.openai.com`, Chat Completions for any other host (what OpenAI-compatible servers implement). Override: `AGENT_HARNESS_OPENAI_API=openai-responses|openai-chat`.
- Model discovery: `GET {base}/models` via the SDK (`client.models.list()`, auto-paginated). Exposed as Service op `models`, CLI `--list-models --provider P`, VS Code "Load models from endpoint". A run is refused unless its model id is in that list. Recorded per model: `id`, plus `display_name`/`max_input_tokens`/`max_tokens` (Anthropic) or `owned_by` (OpenAI) when the endpoint returns them. Nothing else is assumed (no context sizes, prices or capability flags invented).
- Endpoint pinning: each run stores its endpoint; resume against a different endpoint is refused.
- Retries: SDK `max_retries=2` (429/5xx/connection, honours `Retry-After`); the harness adds none. Errors are reported as categories (`auth`, `permission`, `not_found`, `bad_request`, `request_too_large`, `rate_limited`, `overloaded`, `server`, `timeout`, `connection`) with HTTP status, never the provider message.

#### Token budget
- `max_tokens` run budget (Service/CLI `--max-tokens`): counted from provider usage (OpenAI Responses `input_tokens+output_tokens`; Chat `prompt_tokens+completion_tokens`; Anthropic `input_tokens+output_tokens+cache_creation_input_tokens+cache_read_input_tokens`).
- Before each call the output cap is lowered to the remaining budget; the run stops at the budget. A single request's input can overshoot by at most that request's input size (reported).
- Usage missing from a response is recorded as unknown (never 0); with a budget set the run stops `blocked`.
- Live smoke tests (`tests/test_providers.py`, marker `live`, opt-in `AGENT_HARNESS_LIVE=1`, model via `AGENT_HARNESS_LIVE_<P>_MODEL`): ceiling 1,000,000 tokens per provider per pytest session, ≤200,000 per run.

#### D10 — redaction overhead (resolved by measurement, no approval needed)
Redaction prefilters were reduced to six gate substrings per text (specific hints only when a gate occurs). Same-process interleaved A/B (`benchmarks/ab_read_dispatch.py@ecc712f`, 3×5,000 samples, warm 100-line read): p50 +5.9 to +6.8 %, p95 +4.7 to +6.0 % vs v0.2 — under the 10 % threshold. Evidence: `docs/evidence/phase2.json#d10-ab-read-dispatch.jsonl`. Separate-process runs on this host vary by >2× between runs and are not used for regression decisions.

#### Platform support
| Capability | Linux | macOS | Windows |
|---|---|---|---|
| Kernel, providers, file tools, journal, CLI, IDE service | yes (tested here) | code paths portable, **not executed** | code paths portable, **not executed** |
| Workspace lock | `fcntl.flock` | `fcntl.flock` | `msvcrt.locking` |
| State dir default | `$XDG_STATE_HOME` or `~/.local/state/agent-harness` | `~/Library/Application Support/agent-harness` | `%LOCALAPPDATA%\agent-harness` |
| Command execution: `sandbox` | bubblewrap+seccomp+cgroup (verified) | refused: not implemented (Seatbelt backend pending, needs a Mac to verify) | refused: no sandbox |
| Command execution: `trusted-local` | yes (not isolation) | yes (not isolation) | yes (not isolation); tree kill via `taskkill /T /F` |

Portability changes: `O_BINARY` on Windows reads (text mode would corrupt content hashes), `O_NOFOLLOW` where available plus symlink **and junction** refusal, drive/root-relative Windows paths rejected, process-tree kill per OS, Windows startup environment variables (`SYSTEMROOT`, `PATHEXT`, …; no credentials) in allowlists, venv `Scripts\*.exe` for the capability resolver.

Verification status: only Linux was executed. `.github/workflows/ci.yml` runs Ubuntu/macOS/Windows × Python 3.12/3.13 once a remote exists. Known: the protected v0.2 test `test_path_validation_and_conflict` creates a POSIX symlink to `/etc/passwd`; on Windows without Developer Mode symlink creation fails — reported, not modified.

<a id="adr-0007"></a>

### ADR-0007: Durable, provider-aware session compaction

- Status: accepted (maintainer approval "Revised compaction implementation approval", 2026-12-09). Implemented offline; no live provider validation.
- Code: `state.py` (schema v3), `tools.py` (artifacts, previews, observations, history tools), `providers.py` (per-provider pruning, validation, native compaction, token counting), `kernel.py` (`_fit`, `_prune`, `_redundant_reads`), `models.py`/`ide.py` (capability). Tests: `tests/test_core.py`, `tests/test_providers.py`. Benchmark: `benchmarks/compaction.py@ecc712f`.

#### Storage (three separate records)
| Record | Table / store | Mutability |
|---|---|---|
| Original transcript | `transcript(run_id, seq, kind, item)` — every provider-native item once; native compaction outputs as `kind='compaction_output'` | insert only |
| Active provider context | `context(run_id, gen, pos, seq, item)` — rows reference transcript seqs; `item` only for a pruned variant | new generation per compaction, published atomically with compare-and-swap on `gen` (`StaleContext` otherwise) |
| Execution journal | `actions` + new columns `observation` (typed file-read identity) and `artifact` | as before (ADR-0003) |
| Artifacts | files `<db>-artifacts/<sha[:2]>/<sha256>` + `artifacts` / `run_artifacts` rows | content-addressed; temp → fsync → rename → dir fsync, then row |

`runs.data` no longer contains the history; each checkpoint appends only new items. v2 databases are migrated in place (history moved to transcript generation 0).
Images in provider items are stored once as artifacts and referenced (`ah-artifact:<sha>`), rehydrated when the context is loaded.

#### Limits (explicit)
Command capture 4,000,000 bytes (tail kept, discarded byte count reported); file read 1 MB; image 5 MB; model-visible tool output 32,000 chars (preview 24,000 head + 6,000 tail with artifact reference); artifact 16 MiB each; artifact quota 1 GiB per state database (new artifacts refused and reported, never silently evicted). Retention: everything is kept; no automatic deletion exists yet.

#### Redaction
Tool output is redacted before it is persisted (transcript, artifact) or delivered. Provider-native items (signatures, encrypted content) are not rewritten.

#### Budget and order of operations (each model request)
1. budget = window − max output − 5 % of window; trigger = 75 % of budget; local pruning target = 55 %.
2. Estimate (last provider-measured request + appended chars/3, images 2,000 tokens); above trigger use the provider count API (`responses.input_tokens.count`, `messages.count_tokens`); Chat Completions servers have none (estimate, labelled).
3. Native: Anthropic `compact_20260112` with beta `compact-2026-01-12`, `pause_after_compaction: true`, trigger = 75 % of budget only when ≥ 50,000 (documented minimum) and the model list reports `capabilities.context_management.compact_20260112.supported`. OpenAI Responses: `responses.compact(model, input)` without `instructions`; returned window used verbatim (raw JSON) as the new context head; never pruned (`ctx.floor`). A 4xx or malformed result disables native compaction for the run; any failure falls back to pruning.
4. Pruning (provider policy): only tool outputs and harness-made tool-image messages, after the compacted head / latest Anthropic summary, before the latest model turn. Redundant file reads first (same path + revision, covered range; identical range also needs the same output hash), then oldest. Anthropic: disabled when any thinking/redacted_thinking block exists. Result must change only selected items and keep tool call/result pairing.
5. If the request still exceeds the budget: checkpoint and pause, `code=CONTEXT_BUDGET_EXHAUSTED`. Never sent, nothing protected dropped. Compaction is refused while journal intents are unresolved.
6. Provider "too long" rejection: window lowered to the rejected size, compact, retry once; second rejection → same pause.

#### Protected context
Never pruned locally: the task and every user-authored or operator message; assistant turns; the latest tool results. After provider-side compaction can hide earlier messages (Anthropic: everything before a non-null summary; OpenAI: whatever the compacted window omits), the task and latest operator message are restated verbatim in the system prompt/instructions (`<protected_context>`). Messages retained before an Anthropic compaction block are kept in storage but are **not** visible to the model.

#### Deferred
Model-written portable summaries, semantic history search, asynchronous compaction, cross-provider continuation, Anthropic on-demand compaction (`compact-2026-09-04`), retention eviction, OpenAI server-side `context_management` threshold mode.

#### Known gaps / risks
- No live validation of either native path (M07 blocked: no keys). Shapes follow the docs and pinned SDKs (openai 2.54.0, anthropic 0.125.0) and are tested with real SDK parsing over mock HTTP.
- Anthropic threshold docs specifics (block `encrypted_content`, `compaction_delta`) were only partly confirmed verbatim; the client keeps whatever the API returns except SDK-default nulls.
- The kernel takes no user messages mid-run, so "concurrent messages" is covered as concurrent context writers (compare-and-swap) and messages appended after a compaction boundary.

<a id="adr-0008"></a>

### ADR-0008: Capability registry and dependency provisioning

- Status: accepted (maintainer directive "Proceed to Phase 3", 2026-12-09). Implemented and verified offline on Linux x86_64 (trusted-local and sandbox backends). No external registry has been authorized or contacted.
- Code: `src/agent_harness/capabilities.py` (extended in place; v0.2 catalogs still load), `tools.py` (`run_capability`, `run_command` recovery, journal hook, reconcile), `execution.py` (`derive`, `verified`, exact exec-failure detection, `lock_exclusive` moved here), `state.py` (schema v4 `provisioning` table), `types.py` (error codes), `kernel.py` (recovery reads the provisioning journal), `ide.py` (resolver also for `sandbox`).
- Tests: `tests/test_env.py` (30). Benchmark: `benchmarks/dependencies.py@ecc712f`. Operator guide: `README.md#dependencies`.

#### Decisions
1. **Identities are separate.** Capability id (`image.crop`) → ordered approved tool ids. A tool has an executable identity (`executable`), a package identity (`package: {ecosystem, name, version}`) and one installation mechanism (`installed | wheel | npm | archive`). Artifacts list the complete dependency closure, each with a sha256 or sha512 digest.
2. **Resolution order.** For the capability's tools in catalog order: installed trusted executable (system directories only, smoke-tested once per process) or verified cache entry; only then provisioning, primary first, then approved alternatives. Incompatible platforms (catalog `platforms`, wheel tags) are skipped and reported.
3. **Missing-dependency detection is structural.** Only a failed `exec` of `argv[0]` counts: `FileNotFoundError` (trusted-local) or bubblewrap's own `bwrap: execvp <argv0>: No such file or directory` with exit 1 (sandbox). The executable must match a catalog `executable` exactly. Exit codes (127), stderr text, import errors and compiler, permission and test failures are never interpreted.
4. **Trust and approval.** The catalog is operator-owned, outside the workspace, not world-writable, and never writable through tools. Local artifacts are pre-approved by being listed. Remote artifacts need all three: `policy.online`, `tools.<id>.approved`, and an origin in `policy.origins`. Remote URLs must be https (http only for loopback test origins). Redirects are not followed; proxy environment and netrc are ignored; there is a size limit and a total download deadline. Provenance = an operator-reviewed exact lock produced from an approved index (`lock-pypi` / `lock-npm`, printed with `approved: false`). Signatures are checked at lock time (2026-12-09): npm registry ECDSA signatures (keys from the registry's `/-/npm/v1/keys`, valid at publish time) and PyPI PEP 740 attestations through `pypi-attestations`/Sigstore against the publisher in the provenance. They need the optional `signatures` extra and fail closed; `--no-verify-signatures` is recorded in the entry. The exact digests then pin what was verified. npm provenance attestations are not checked, and wheels without PEP 740 provenance are marked `none published` for the operator.
5. **Isolated installation through the shared backend.** Digests are verified on the host first. Installation then runs offline through the run's executor:
   - **sandbox:** no network; the cache entry is the only writable path; the runtime prefix is bound read-only.
   - **wheels:** `python -m venv --without-pip`, then the interpreter's bundled ensurepip pip with `--no-index --no-deps --only-binary=:all: --require-hashes`, then `pip check`.
   - **npm:** `--offline --ignore-scripts` from the verified tarballs; the installed name and version are checked against the catalog.
   - **archives:** `tarfile` `data` filter (no traversal, links out, devices or setuid), plus member-count and size limits.
   - Agent-tool environments never share the target project's environment: filtered environment, `PYTHONNOUSERSITE`, no `PYTHONPATH` or `VIRTUAL_ENV`.
6. **Cache.** Key = sha256(tool manifest incl. digests, runtime identity, platform tag, `POLICY_VERSION`).
   - **Locking:** one cross-process `flock`/`msvcrt` lock per key, polled without blocking the event loop.
   - **Publication:** `ready.json` holds the sha256 of every installed file and link and is written last (temp, fsync, rename, directory fsync). Installing straight into the final directory is needed because venv entrypoints embed absolute paths, so a staging rename would break them.
   - **Reuse:** every reuse re-hashes the entry. A mismatched or unpublished entry is replaced under the lock.
   - **Cleanup:** `gc` removes unknown or unpublished entries that are not locked.
7. **State machine and journal.** `DISCOVER, PROBE, SELECT, PROPOSE, APPROVE, DOWNLOAD, VERIFY, INSTALL, SMOKE, READY, EXECUTE` | `DENIED, BLOCKED, FAILED, CANCELLED`.
   - **Durability:** each transition is committed to `provisioning(run_id, call_id, state, detail)` before the step runs. `EXECUTE` is committed before the original operation starts.
   - **Recovery:** rows without `EXECUTE` mean the operation never started, so the call reconciles as `NOT_APPLIED`. Otherwise it is `UNKNOWN`, the run becomes `recovery_required`, and nothing is replayed automatically.
   - **Cancellation:** kills the installer process tree, removes the entry and releases the lock.
8. **Safe retry.** `run_command` provisions and re-runs only when the exec itself failed, so the program never started. The re-run is restricted to tools with that executable name, and there is exactly one attempt (no install loops).
9. **Smoke test before readiness.** `smoke.argv` must exit with `smoke.exit` and contain `smoke.output`; otherwise nothing is published.
10. **Structured errors.** `DENIED`, `INSTALL_REQUIRED` (with a reviewable proposal), `NETWORK_BLOCKED`, `NETWORK_ERROR`, `PACKAGE_UNAVAILABLE`, `INCOMPATIBLE_PLATFORM`, `VERIFICATION_FAILED`, `TIMEOUT`, `NOT_FOUND`. They are returned as JSON with the terminal `state`, the failing `tool` and the remaining `alternatives` with their codes.

#### Measured (Linux x86_64, local artifacts, `docs/evidence/phase3.json#bench-dependencies.json`)
| Mechanism / backend | Cold provision + run | Install stage | Warm resolve p50 / p95 | Cached run p50 | Cache entry / artifacts |
|---|---|---|---|---|---|
| wheel, trusted-local | 3,050 ms | 2,995 ms | 2.67 / 3.43 ms | 26.8 ms | 27,381 / 3,620 B |
| wheel, sandbox | 3,214 ms | 3,110 ms | 2.54 / 2.86 ms | 54.1 ms | 27,315 / 3,620 B |
| npm (2 packages), trusted-local | 370 ms | 315 ms | 2.26 / 2.57 ms | 26.4 ms | 2,154 / 557 B |
| npm, sandbox | 578 ms | 457 ms | 1.15 / 1.60 ms | 54.8 ms | 2,142 / 557 B |
| archive, trusted-local | 3.3 ms | 0.7 ms | 0.51 / 0.74 ms | 1.3 ms | 447 / 152 B |
| archive, sandbox | 64 ms | 0.8 ms | 0.65 / 0.87 ms | 29.0 ms | 435 / 152 B |

Wheel installs are dominated by two pip process starts (install, check). Warm resolution includes full re-hashing of the cache entry. Crop task (MOCK model): with recovery, 0 dependency failures were shown to the model; without the resolver, 1 was (each costs a real model at least one more call, which was not measured with a live model).

#### Not implemented / gaps
- Real PyPI or npm registry use: needs operator authorization of the external sources.
- npm provenance (Sigstore) attestations; PEP 740 for indexes other than ones serving PEP 691 JSON with `provenance`.
- System packages (apt), Rust/Cargo and C/C++ build dependencies; install plans for compilers and browsers.
- Target-project dependency installation, which needs untrusted-manifest handling and an egress policy. **Maintainer decision 2026-12-09:** it waits for the Phase 4 egress policy.
- zip archives; a configurable trusted path (fixed system directories; Windows uses PATH).
- macOS and Windows paths are written but not executed. The sandbox is Linux x86_64 only.
- **trusted-local residual risk:** if the harness is SIGKILLed mid-install, the installer subprocess (own session) can outlive it. Its unpublished entry is discarded by the next run, but only after that process exits. In the sandbox, bubblewrap `--die-with-parent` kills it.

<a id="adr-0009"></a>

### ADR-0009: Repository synchronization, language intelligence, prompt caching

- Status: accepted (maintainer sprint directive "Phase 3 Review and Next Implementation Sprint", 2026-12-09).
- **Verified:** offline on Linux x86_64. A real headless language server was run (Dart SDK 3.13.5).
- **Not verified:** any live provider call.
- **Verified 2026-12-09 (gap sprint):** VS Code providers in a real extension host (VS Code 1.144.1); git checkout, edit-during-scan and permission-change scenarios; global excludes file; Tree-sitter JS/TS; I06 ranking evaluation.
- Code: `src/agent_harness/index.py` (rewritten in place, v0.2 API kept), `language.py` (new), `tools.py` (`workspace_path`, `code_intel`, `index_dependencies`, edit notification, unsaved-buffer guard), `ide.py` (shared index, host notifications, `ide_request`), `execution.py` (`spawn`/`stop`), `providers.py`/`kernel.py` (caching), `cli.py` (`--language-server`), `ide/vscode/{language.js,extension.js,package.json}`.
- Tests: `tests/test_index.py` (10), `tests/test_index.py` (6), `tests/test_providers.py` (2), `ide/vscode/test.js` (3, mock VS Code API). Benchmark: `benchmarks/index_sync.py@ecc712f`.

#### P2.4 Repository synchronization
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

#### P2.5 Language intelligence
- **Model tool:** `code_intel` with `action` (`definition` | `references` | `symbols` | `diagnostics` | `hover`), `path`, `line`, `character` and an optional `version`. Positions are 1-based, with characters counted in code points (as in `read_file`). Sources are tried in this order:
  1. **VS Code providers** through the bridge: the service sends `ide_request`; the extension host runs `vscode.execute{Definition,Reference,DocumentSymbol,Hover}Provider` and `languages.getDiagnostics` on in-memory documents (unsaved edits included), converting code points to and from UTF-16. A 5 s timeout falls back to the next source.
  2. **One configured headless LSP server:** set with VS Code `agentHarness.languageServer` (machine scope) or CLI `--language-server`. It starts only when the execution backend is `sandbox` or `trusted-local`, because servers can run project code, and runs through the same backend (`Executor.spawn`). The client handles position-encoding negotiation (utf-8/utf-16), full-text sync with versions, `$/cancelRequest` on timeout, diagnostics notifications, shutdown/exit, and at most 3 restarts.
  3. **Fallback:** Python AST for symbols, definitions, hover and syntax diagnostics, and lexical word matches for references and other languages. Each result is labelled with its source and limits.
- **Stale positions:** results carry `document.version` (`ide:<n>` for an open editor document, `sha256:<prefix>` otherwise). A query passing an older version gets `CONFLICT`.
- **Unsaved edits:** `write_file`/`edit_file` return `CONFLICT` while the editor reports unsaved changes for that file. Edits stay text- and hash-based, never position-based.
- **Language servers:** none are installed by this sprint. The real-server test uses the Dart SDK already on this host. Python and TypeScript servers are not installed, so Python/JS-TS LSP coverage comes from VS Code providers (not run here) or the fallback.

#### Prompt caching (bounded item)
SDK support checked in the installed versions: openai 2.54.0 `prompt_cache_key`; anthropic 0.125.0 top-level `cache_control`.
- **OpenAI Responses:** `prompt_cache_key` = run id.
- **Anthropic Messages:** `cache_control: {"type": "ephemeral"}`, which marks the last cacheable block, so system, tools and the conversation prefix are reused on the next turn.
- **Endpoints:** both are sent only to `api.openai.com` / `api.anthropic.com`, because compatible servers may reject unknown fields. The Chat Completions adapter sends neither.
- **Usage:** cached-token fields are kept as reported (Anthropic cache reads count in billed tokens).
- **Not used:** OpenAI `prompt_cache_options` / explicit breakpoints, documented only for specific models.
- **Not measured:** cache hit rates (live only).

#### Maintainer decisions recorded
- **Public package origins:** `https://pypi.org`, `https://files.pythonhosted.org` and `https://registry.npmjs.org` are the only public origins a catalog may list (`APPROVED_ORIGINS`; loopback allowed for tests). Exact versions, a complete closure, digests and per-tool approval are still required. Redirects are followed only to listed https origins (at most 5). Terminal and browser network access are unchanged (none).
- **Read dispatch:** the p50 increase is accepted provisionally and the per-read output hash is kept.
- **Imaging libraries:** no imaging library is installed to repeat the crop demonstration.

#### Measured (Linux x86_64, 4 CPUs, `docs/evidence/phase2-sync.json#bench-index-sync.json`)
| Corpus | Files | Cold build | Warm query p50/p95 | v0.2 warm query p50 | External edit visible p50/p95 (inotify) | Agent edit visible p50 | Rename visible p50 | 1,000-file burst converged | Restart reconcile |
|---|---|---|---|---|---|---|---|---|---|
| synthetic | 10,000 | 3.86 s | 0.83 / 0.95 ms | 1,422 ms | 1.9 / 2.1 ms | 2.1 ms | 10.5 ms | 0.61 s | 1.21 s |
| this repository (copy) | 50 | 0.23 s | 1.52 / 1.79 ms | 9.1 ms | 2.9 / 3.9 ms | 3.1 ms | 6.2 ms | 0.23 s (50 files) | 9 ms |
| CPython 3.12 stdlib (copy) | 689 | 3.10 s | 14.0 / 15.2 ms | 132 ms | 4.4 / 5.1 ms | 4.5 ms | 7.1 ms | 3.48 s (689 large files) | 104 ms |

- **Bursts:** the 1,000-file burst modified all `.py` files when a corpus had fewer than 1,000.
- **stdlib speed:** stdlib timings are dominated by FTS indexing of large files.
- **Before the fixes:** synthetic cold build 68 s, burst 7.5 s (evidence kept in `bench-index-sync-before-fix.json`).

#### Gap sprint (2026-12-09)
- **Unreadable files and directories:** a file or directory that becomes unreadable is removed from the index on its attribute event. Restoring permissions re-indexes and re-watches it. Before the fix, one unreadable directory made every later sync raise `PermissionError`, and a failed watch on it switched the whole index to polling.
- **Real VS Code host** (`tests/test_index.py::test_real_vscode_extension_host_uses_vscode_language_providers`, evidence `docs/evidence/phase2-sync.json#vscode-host.json`):
  - **Setup:** the installed VS Code 1.144.1 runs under Xvfb with a fresh profile, using its built-in TypeScript providers.
  - **Checks:** cross-file definition from a line with astral characters (code points ↔ UTF-16) and references across two files; symbols from an unsaved editor change, reported dirty; diagnostics.
  - **Agent run:** a run through the real Python service in which the scripted MOCK model calls `code_intel`, the service sends `ide_request`, and the stored tool result has `source: vscode`.
  - **Found in the real host:** TypeScript answers in-file only until its project loads. It reports diagnostics only for files shown in an editor, so `language.js` now adds a note saying an empty list is not proof of no errors.
  - **Not driven:** the webview panel and its modal "Authorize run" dialog.
- **I06 ranking** (`benchmarks/ranking_eval.py@ecc712f`, 40 hand-annotated queries in `benchmarks/ranking_queries.json@ecc712f`, corpus = CPython 3.12.16 stdlib, 626 files; evidence `docs/evidence/phase2-ranking.json#ranking-eval.json`):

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

#### Gaps
- macOS/Windows: the full suite passes on the CI matrix (run 48305849304), including poll mode. Native notifications (FSEvents/ReadDirectoryChangesW) are not implemented; poll mode plus VS Code file events is used.
- Live cache-hit measurement (live provider runs are operator-run).
- Python and JS/TS headless LSP servers are not installed. The VS Code path covers JS/TS, and Python providers need a Python language extension in VS Code.
- Retrieval rank fusion (§10.3).

<a id="adr-0010"></a>

### ADR-0010: Web intelligence: Exa and Parallel hosted MCP replace Brave as the default search

- Status: accepted (maintainer directive "Phase 4 Amendment — Production Web Intelligence", 2026-12-10). Scope: P4.1 search and P4.2 fetch only.
- **Verified:** offline (44 tests replaying recorded real protocol payloads) and live (anonymous smoke tests plus a 20-query evaluation on 2026-12-10).
- **Not verified:** agent tasks with a live model; free-tier limits beyond what was observed.
- Code: `src/agent_harness/web.py` (new), `tools.py` (`web_search`, `web_fetch`; Brave kept as an optional adapter), `ide.py` (shared gateway, grant), `cli.py`, `ide/vscode/extension.js`, `pyproject.toml` (optional extra `web = ["mcp==2.3.0"]`), `uv.lock`.
- Tests: `tests/test_web.py` (offline, MCP-W01–W19), `tests/test_web.py` (MCP-W20, opt-in `AGENT_HARNESS_LIVE_WEB=1`), fixtures `tests/fixtures/web/{exa,parallel}.json`.
- Evaluation: `benchmarks/web_eval.py@ecc712f`, evidence in `docs/evidence/phase4-web.json`.

#### Reference audit (Kilo Code, commit `ab82cc1e44dedcca6280cf30f57e539e9ffa266b`)
Inspected: `packages/core/src/tool/websearch.ts`, `packages/core/src/tool/webfetch.ts`, `packages/opencode/src/tool/websearch.ts`, `packages/opencode/src/tool/mcp-websearch.ts`, `packages/opencode/src/kilocode/tool/websearch-kilo-exa.ts`.
- **Reused (principles):** Exa and Parallel through their hosted MCP servers; read-only tools behind a permission check; bounded response bodies (Kilo: 256 KiB search, 5 MiB fetch); per-call deadlines (25 s search, 30 s fetch); textual-content-only fetch; HTML reduced to text.
- **Not reproduced:**
  - **Provider selection** by `checksum(sessionID) % 2`. Here selection is deterministic: `auto` means Exa, then Parallel.
  - **The Kilo authenticated Exa gateway.**
  - **Sending `session_id` to Parallel.** It is never sent here, nor is `client_model`.
  - **The Exa key in the URL** (`?exaApiKey=`). The documented `x-api-key` header is used instead.
  - **A spoofed browser User-Agent.**
- **Kilo shortcuts replaced:**
  - **No MCP lifecycle:** Kilo sends a single stateless `tools/call`, with no `initialize` or `tools/list`. Its Exa arguments (`type`, `livecrawl`, `contextMaxCharacters`, no `objective`) do not satisfy the schema Exa published on 2026-12-10 (`query` and `objective` required, `additionalProperties: false`).
  - **No destination checks:** `webfetch.ts` has no private-address or DNS-rebinding checks.

#### Decisions
1. **Providers and endpoints (fixed, https):**

   | Provider | Endpoint | Allowlisted tools |
   |---|---|---|
   | Exa | `https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa` | `web_search_exa`, `web_fetch_exa` |
   | Parallel | `https://mcp.parallel.ai/mcp?tools=web_search,web_fetch` | `web_search`, `web_fetch` |

   Parallel documents `search.parallel.ai/mcp` as legacy, so the current unified endpoint is used. Any other tool a server lists is ignored. Server tool descriptions and `instructions` are never shown to the model, and `listChanged` notifications cannot register anything.
2. **Transport:** the repository had no MCP support, so the official Python MCP SDK is pinned at 2.3.0 as an optional extra.
   - **Already in the SDK:** protocol negotiation (`2025-11-25` negotiated with both servers), JSON and SSE responses, request correlation, `notifications/cancelled` when a request is abandoned, the SSE event size limit, and redirects followed only within the endpoint's own origin.
   - **Added by the harness:** an overall deadline per call, a 1 MB cap on any MCP HTTP response (JSON bodies included), recording of HTTP error statuses (the SDK reports every status ≥ 400 except 404 as one generic error), argument validation against the discovered `inputSchema` before sending, optional arguments only when the schema declares them, and one reused session per provider held by a background task (verified: 1 `initialize` for N calls).
3. **Search gateway:** `web_search(query, purpose, provider, count≤10)`.
   - **purpose:** `technical` (default), `documentation`, `design_research` or `application_research`. It selects a fixed objective text sent with the query.
   - **provider:** `auto`, `exa`, `parallel`, or `brave` (only when an operator Brave key is configured).
   - **auto:** Exa first, then Parallel. Fallback happens only on `RATE_LIMITED`, `UNAVAILABLE`, `TIMEOUT`, `MALFORMED` or `EMPTY`, only while at least 3 s of the 25 s deadline remain, and only within the per-run query budget (default 30, `AGENT_HARNESS_WEB_BUDGET`). A rate-limited provider is skipped for `Retry-After` (30 s if none, at most 120 s).
   - **Explicit provider:** never falls back. A query is never sent to both providers.
   - **Cache:** results are kept 10 minutes per (provider, purpose, query, count) and reported as cached with their original retrieval time.
4. **Retrieval:** `web_fetch(url, mode, provider, max_chars)`.
   - **direct mode:** an SSRF-safe HTTP GET (plan section 12.1).
     - **Policy:** http/https on default ports only; no credentials in the URL; no secrets in the URL; hostnames must contain a dot and must not be `.local`/`.internal`-style.
     - **Addresses:** every resolved address must be globally routable (loopback, RFC 1918, ULA, link-local, CGNAT, metadata, unspecified and IPv4-mapped forms are rejected). The connection is pinned to the checked address, with `Host` and TLS SNI set to the original name.
     - **Redirects:** each hop is re-validated, at most 5.
     - **Limits:** 5 MiB decoded, 30 s; text content types only; HTML reduced to text with the stdlib parser (no scripts run). It returns status, content type, redirect chain, ETag/Last-Modified, raw and text SHA-256, and a raw-response artifact.
   - **provider mode, or auto after an unusable direct result** (no text, or under 200 characters from HTML): Exa `web_fetch_exa` or Parallel `web_fetch`, labelled `provider_extract`. The same URL policy runs first, so a denied destination is never forwarded.
   - Search excerpts, original HTTP responses and provider extractions are labelled as distinct kinds.
5. **Authentication:** anonymous by default, even when `EXA_API_KEY` / `PARALLEL_API_KEY` are set. A key is used only for providers listed in `AGENT_HARNESS_WEB_AUTH` (Exa: `x-api-key` header; Parallel: `Authorization: Bearer`). It is never put in a URL. Nothing switches to paid use automatically.
6. **Outbound data:** queries over 400 characters, queries containing a likely secret, and queries containing the workspace or home path are refused, never silently rewritten.
7. **Permissions:** the operator grant is unchanged (`web_search: true` in the IDE or service, `--enable-web-search` in the CLI). Brave is no longer required. Package-origin authorization (ADR-0008) is separate.
8. **Provenance:** each result records provider, tool, query, purpose, retrieval time, attempts (with latency), the raw provider response as a run artifact (readable through `history_read` after compaction) and its SHA-256. Fields a provider did not return are omitted; Exa's `Published: N/A` is not reported as a date.
9. **Brave:** kept only as the existing optional adapter (needed by the protected v0.2 test). It is never part of `auto` when an MCP provider is enabled.
10. **Context7 and TinyFish are not added** (evaluation below).

#### MCP-W tests (defined here; the amendment named the IDs but no definitions existed in the repository or plan)
| ID | Requirement | Test |
|---|---|---|
| W01 | Protocol negotiation: `initialize` with version and client info, `notifications/initialized`, session id reused | `test_w01_w04_w05_…` |
| W02 | Tool discovery; only allowlisted tools kept; missing tool → provider unavailable | `test_w02_…` |
| W03 | Arguments validated against the discovered schema; undeclared optional args dropped; invalid args never sent | `test_w03_…` |
| W04 / W05 | JSON and SSE response handling with the real recorded payloads | `test_w01_w04_w05_…[json/sse]` |
| W06 / W07 | Concurrent calls correlated on one reused session | `test_w06_w07_…` |
| W08 | Total deadline → TIMEOUT; abandoned request sends `notifications/cancelled` | `test_w08_…` |
| W09 | Response size bound | `test_w09_…` |
| W10 | Fixed https endpoints; cross-origin redirect refused | `test_w10_…` |
| W11 | Rate limit → fallback, provider cooldown | `test_w11_…` |
| W12 / W13 | 5xx, tool errors, empty and malformed (schema-invalid) results → classified, fallback | `test_w12_w13_…`, `test_w13_…` |
| W14 | Explicit provider never falls back; budget enforced before sending | `test_w14_…` |
| W15 | Secrets, local paths and transcript-sized queries refused; no session metadata sent | `test_w15_…` |
| W16 | Anonymous by default; key only with opt-in, as a header | `test_w16_…` |
| W17 | Provenance, raw artifact hash, no invented metadata, cache labelling | `test_w17_…`, `test_parse_exa_…` |
| W18 | Destination policy (20 denied forms incl. IPv6, encoded, DNS→private, mixed answers, metadata), address pinning, redirect re-validation, size and type limits, provider extraction never used for a denied URL | `test_w18_…` (24 cases) |
| W19 | Journaled read-only call; raw result is a run artifact; found and read back via `history_list`/`history_get`/`history_read` | `test_w19_…` |
| W20 | Live anonymous Exa and Parallel search and fetch; auto search; direct fetch | `tests/test_web.py` |

#### Live observations (2026-12-10, anonymous, Linux, `docs/evidence/phase4-web.json`)
- Discovered: Exa `exa-search-server 3.7.0`, Parallel `Parallel MCP`; both negotiated protocol `2025-11-25` and answered with SSE. Schema hashes are in `eval.json`.
- Smoke (`live-smoke.txt`, 3 passed): search with session setup took 1.6 s (Exa) and 2.7 s (Parallel); provider fetch 384 ms (Exa) and 556 ms (Parallel).
- Evaluation (`eval.json`, 20 queries × {exa, parallel, auto}, count 5, 0.5 s apart). Scores are automatic proxies, not human grading:

| | Exa | Parallel | auto |
|---|---|---|---|
| answered | 19/20 (1 × HTTP 503, explicit → no fallback) | 20/20 | 20/20 |
| primary source in top 3 | 0.947* | 0.90 | 0.95* |
| primary share of top 5 | 0.65 | 0.65 | 0.67 |
| version string in a top-3 primary result | 1.0 (3/3) | 1.0 | 0.8** |
| key term in top 3 | 1.0 | 1.0 | 1.0 |
| multi-source items with ≥2 expected domains | 1.0 | 0.67 | 0.67 |
| latency p50 / p95 (warm session) | 506 / 1,632 ms | 1,115 / 1,431 ms | 569 / 2,176 ms |
| est. tokens returned per query (chars/4) | ~1,700 | ~2,400 | ~1,900 |
| fallbacks / rate-limited attempts | 0 / 0 | 0 / 0 | 6 / 6 |

  - \* T4 counted as a miss because the corpus listed `docs.pydantic.dev`; Pydantic's documentation is now on `pydantic.dev/docs`, which is where the results were. The corpus is corrected for future runs; the numbers above are as run.
  - \*\* U3 missed only because the official W3C URL spells the version `WCAG22`.
  - Parallel's debugging misses (D2, D3) returned third-party blogs instead of Stack Overflow or official docs.
  - In the `auto` run, the first 13 queries used Exa. After that, 6 Exa attempts were refused (an HTTP 429 and the resulting cooldown), and all 6 succeeded on Parallel. That run came directly after the 20-query Exa run in the same evaluation. The exact limit was not determined, and neither vendor documents numeric anonymous limits.
- Provider benchmarks are not used as measurements of this harness. Agent task success with research is not measured: it needs live model inference.

#### Context7 and TinyFish (evaluated, not integrated)
- **Context7** (`https://mcp.context7.com/mcp`, anonymous, `Context7 4.9.8`; tools `resolve-library-id(libraryName, query)` and `query-docs(libraryId, query, version, language)`):
  - **Results:** on the 5 documentation items, key term 5/5 and version 2/2. That is equal to Exa on those proxies.
  - **Latency:** 3.9–11.3 s per item (resolve 2.1–9.8 s plus docs 1.5–1.8 s), against Exa's 0.5 s median.
  - **Decision:** no demonstrated benefit on this corpus, so it is not integrated. Its `version` parameter is the reason to re-evaluate if version-pinned API lookups fail with the baseline.
- **TinyFish** (`https://agent.tinyfish.ai/mcp`, from its docs):
  - **Access:** requires an account, via OAuth or an API key; anonymous use is not documented.
  - **Images:** it has no image search; `fetch_content` can only list the image links on a fetched page.
  - **Free allowance:** documented free search allowance figures disagree between its pages (12,000 per day versus 500 per hour).
  - **Decision:** not evaluated live (no account) and not integrated. Image discovery was the reason to consider it, and that is not offered.

#### Gaps and limits
- No research-driven agent evaluation with a live model and independent grading (blocked on model credentials).
- Anonymous quotas are unknown and can change; this run hit Exa's limit within one evaluation. Sustained use needs an operator key decision (`AGENT_HARNESS_WEB_AUTH`), which may incur cost.
- Exa keyless access needs a direct IPv4 connection (Exa docs); proxied or IPv6-only hosts get 403, which is handled as `UNAVAILABLE` → fallback.
- Direct fetch: no PDF parser, no JavaScript rendering (the browser is Phase 4.3), and no robots.txt handling.
- The plan's "explicit dev-local grant" for private destinations is not implemented: private destinations are always refused.
- Brave remains an optional adapter only.
- The MCP SDK brings server-side packages (starlette, uvicorn, sse-starlette) into the optional `web` extra.

<a id="adr-0011"></a>

### ADR-0011: Reference-app audit: Android device backend, autonomous exploration, structured PRD

- Status: accepted for the scope below (maintainer directive "promote P4.5 and the reference-app auditing portion of P6.4", 2026-12-10).
- Scope: Android only. One backend: Maestro `maestro mcp` for screen reads, adb for actions. Exploration, persisted evidence and the PRD. Not in scope: original UI/UX generation, functional-parity builds, project dependency provisioning, browser verification and iOS execution. These remain mandatory later requirements (plan section 18, P4.3, P6.4 design half, P6.5).
- **Verified live** on emulator `sdk_gphone64_x86_64`, Android 15 (AVD `nutri-audit`, booted `-read-only`), with the controlled fixture app `tests/fixtures/android/notes`:
  - device backend comparison;
  - autonomous audits through the harness CLI (`--audit`) and through `run_audit`;
  - PRD validation;
  - the app's own effect log (FixtureGT) as independent ground truth.
- **Verified offline:** 14 tests in `tests/test_device.py`.
  - The normalization tests use hierarchies recorded from the emulator.
  - The explorer fault tests drive a **simulated** notes app written from the fixture's source.
- **Not verified:**
  - model reasoning with a live model;
  - the model-driven baseline arm (both need model keys);
  - a third-party reference app;
  - a physical phone;
  - macOS and Windows hosts.

#### Upstream audit (revisions inspected 2026-12-10; all licenses permissive)

| Source | Revision | License | Mechanism | Outcome |
|---|---|---|---|---|
| krish-dabhi45/app-factory `scripts/android-screen.mjs` | `f309cf0998fba718cb2f52a3320430b51115770f` | MIT | `maestro mcp` child for `inspect_screen` only; flatten compact JSON to elements with a tap centre; one bounded restart of a dead driver; idle shutdown | **Adapted:** `device.elements` (flatten kept structured, plus app-window filtering); `DEAD` regex; bounded restart. **Not reproduced:** `freeUiAutomation` (`pkill` of mobilecli and force-stop of a driver not proven ours). It is replaced by DEVICE_BUSY reporting. |
| krish-dabhi45/app-factory `scripts/source-app.mjs` | same | MIT | Evidence ids on own lines; source tags on every requirement; cited ids exist; every id cited; quotes must be in evidence; VAGUE words; lifecycle and business-rule line formats; ASSUMED needs a decision | **Ported** to `prd.check` (Python). **Removed for independent redesign:** `theme.json`, palette and seed checks, "Reused from the source app", the "### Look" requirement, asset reuse. A requirement to copy the source's colours, icons or assets is now an **error**. Tags renamed to standings: observed, inferred, advertised, proposed, inaccessible. |
| honeynet/droidbot `input_policy.py`, `utg.py` | `cc4cc93cc53941ccc188c59ef45ab173e2347113` | MIT | UtgGreedySearchPolicy: unexplored event first, BACK last; shortest path to the nearest state with unexplored events (`__nav_target` kept until reached); restart when stuck; view-signature state hash; content-free state string | **Adapted** in `audit.Explorer`. **Changed:** state identity excludes free text of unnamed labels and focus. The graph uses the latest outcome per (state, event) and drops edges that fail when navigated (data-dependent transitions). Variants of a screen with ≥80 % shared element identities share event coverage. Actions are gated by authorization. networkx is not used (BFS in stdlib). |
| mobile-dev-inc/maestro | `7279552f6c8597c300c66f0559700ce8ab66e498` (HEAD); installed CLI 2.11.0 | Apache-2.0 | `maestro mcp` tools: `inspect_screen`, `take_screenshot`, `run` (arbitrary flows), `run_on_cloud` and other cloud tools; `McpMaestroSessionManager.computeIfAbsent` keeps a dead session | **Used as the backend** via the pinned Python MCP SDK. **Allowlisted:** `inspect_screen` only. A dead session is replaced by restarting the child we own. |
| mobile-next/mobile-mcp | `d1e946953e533dfa047932b2b1b998fe944323e7` (HEAD); measured 1.0.10 from the local npx cache | Apache-2.0 | Element listing through mobilecli's DeviceServer | **Measured, not adopted** (table below). Adopting it would add Node plus a native binary to the runtime. |
| google-deepmind/android_env | `534287e0145904decc28bb0f86b3cf22d109f6e1` | Apache-2.0 | RL environment over emulator gRPC, pixels-first | **Not used.** It needs its own emulator launcher and an RL loop; nothing to reuse for accessibility-tree exploration. |
| google-research/android_world | `55ddaf5edc6f6c25673aed343907d5b9dca66f84` | Apache-2.0 | Benchmark tasks; accessibility-forest representation; adb actions | **Principle only:** act from the accessibility tree plus native screenshot, without OCR. No code copied. |

No upstream source was copied into the runtime; the adapted pieces are re-implemented in Python with attribution in module docstrings.

#### Backend measurement and selection

The same emulator, the same fixture screen, the same tap target, and the processes the benchmark itself started (`benchmarks/device_backends.py@ecc712f`, `docs/evidence/phase4-device.json#backends.json`):

| Backend | Process start | Cold (start + first read) | Warm read p50 (n=20) | Tap → new screen seen p50 (n=5) | Recovery after helper stopped |
|---|---|---|---|---|---|
| Maestro 2.11.0 `maestro mcp` (Python MCP SDK, stdio) | 2.7 s | 6.7 s | 106 ms | 1.8 s (2 reads) | 6.3 s (child restart) |
| mobile-mcp 1.0.10 | 0.5 s | 2.3 s | 150 ms | 2.5 s (1–2 reads) | 1.05 s |
| `adb exec-out uiautomator dump` | — | 3.0 s | 2,154 ms | 3.3 s | — |

**Decision: Maestro stays the one backend.**

- **Read speed:** its warm reads are the fastest. Warm reads dominate an audit (about 120 reads against 50 actions per run).
- **Runtime:** it keeps the runtime free of Node and a native helper.
- **Comparison with App Factory:** App Factory measured mobile-mcp at 8.5–9.0 s per screen on a Moto e22s (older version). Here mobile-mcp 1.0.10 is close, so that earlier claim does not hold on this emulator. No limitation of Maestro was observed that would justify a second framework.
- **Compatibility:** the pinned SDK (`mcp==2.3.0`) negotiates protocol `2025-11-25` with Maestro 2.11.0. The driver install on a fresh device made the first read 34.9 s.

#### Decisions

1. **Grant (permission system).**
   - Device tools exist only when the operator grants `{serial, package, allow}`: CLI `--device SERIAL --device-app PKG [--device-allow REGEX]`, protocol `device`.
   - The grant is part of `Tools.policy()`, so a resumed run must present the identical grant.
   - Tools: `device_screen` (read), `device_tap`, `device_type`, `device_back`, `device_launch` and `device_audit` (effects, journaled as `exec`; interrupted ones reconcile to UNKNOWN).
2. **Validation at the device shell boundary.**
   - Package and serial use strict formats.
   - Typed text is limited to `[A-Za-z0-9 ._@-]{1,64}`, because adb `input text` runs through the device shell.
   - Keys are limited to back and enter.
3. **Lease.** One machine-wide `flock` per serial (`<state home>/device-leases`). The kernel drops it when the holder dies, so a lease can never go stale.
4. **Ownership.**
   - The MCP SDK starts `maestro mcp` in its own process group and kills only that group.
   - On the device, `dev.mobile.maestro` is force-stopped only if its pid is the one this run started.
   - A foreign driver, mobilecli DeviceServer or `uiautomator` process yields `DEVICE_BUSY`, and nothing is terminated.
5. **Stale targets.**
   - Every observation has an id; an action naming an older observation gets `STALE_SCREEN`.
   - An element is re-resolved by identity on a fresh read when its observation is older than 1 s. If it is gone or disabled, the action gets `STALE_ELEMENT`.
   - A reboot is detected through a boot-id change and yields `STALE_TARGET`.
   - Actions are refused while another app is in front.
6. **Bounded recovery.**
   - A dead driver gets one restart per read and at most 3 per device session.
   - A read-only adb query that times out is retried once; actions are never retried.
   - An adb timeout surfaces as `TIMEOUT` and marks the audit failed but resumable.
7. **Exploration** (`audit.Explorer`): DroidBot-style greedy search with the changes listed in the upstream table.
   - **State identity:** foreground window plus the set of element identities with their enabled and checked flags. Only windows the app owns count; the keyboard, launcher and status bar are dropped.
   - **Stopping:** when nothing untested is reachable, after one restart. Events whose only states can no longer be reached (because app data changed) are recorded as `unreachable`, not as a budget end.
   - **Authorization policy:**
     - Labels matching delete, reset, buy, purchase, upgrade, pay, subscribe, sign out, send, share, post and similar are recorded as `blocked` and never executed.
     - The operator can authorize labels (`--device-allow '^Delete$'` for test data).
     - Leaving the app gets one Back, then a relaunch.
8. **Model reasoning.** It is used only for inputs the app rejected (an error appeared after a submit). It is one turn with the question, the element list and the native screenshot. Its answer is re-validated and tried once; without a model the item is recorded as `needs_model`. Routine exploration makes no model calls.
9. **Persistence.** State schema v5 adds the tables `audits`, `audit_states`, `audit_events` and `audit_steps` (append-only steps). Raw hierarchies and PNG screenshots go in the existing artifact store. An interrupted or failed audit resumes by id with continuous step numbering.
10. **PRD** (`prd.generate`).
    - **Built only from the persisted graph:**
      - feature inventory;
      - user journeys (actual observed step chains from the launch state; cycles cut unless they typed data);
      - screen specifications (typed test data and changing texts are described, not specified);
      - functional requirements;
      - business rules (enable on typed input; show or hide on a toggle, *observed* when seen in both directions, otherwise *inferred*);
      - data lifecycle (a typed value shown on another screen, persisted across a force-stop and relaunch, or removed after an executed destructive action);
      - exceptional states;
      - acceptance criteria;
      - traceability (requirement → evidence id → screenshot artifact);
      - unresolved behavior.
    - **Backend:** server-side behaviour is never specified; it is always listed as inaccessible.
    - **Web research:** `--research "<public app name>"` adds `advertised` items through the existing web gateway. They are untrusted and not verified on the device.

#### Limits (known, not hidden)

- **Occlusion:** elements covered by another view (as the fixture's first build was, under the action bar on Android 15 edge-to-edge) are tapped where they are reported. The tap then lands on the covering view, which the audit records as an event with no visible change.
- **Input values:** the explorer types one test value per field (`Audit <n>`). Valid formats beyond that need the model step or `--audit-input FIELD=TEXT`.
- **Lifecycle naming:** records are named by the field they were typed into, not by a domain noun.
- **Settings persistence:** whether a toggle (Dark mode) persists across visits is not yet stated as a lifecycle line. The ground-truth item L4 measures this gap.
- **Scrolling:** only single swipes on scrollable containers; long lists are not paged to the end.

#### Results (2026-12-10, live unless marked)

**Setup:**

- **Device:** emulator `sdk_gphone64_x86_64`, Android 15, 3 GB guest RAM, 2 cores.
- **App:** the notes fixture, with data cleared before each run.
- **Ground truth:** `tests/fixtures/android/notes/ground_truth.json`, written from the fixture source (not from audit output).
- **Independent check:** the fixture's own `FixtureGT` logcat records every effect the audit caused.
- **Evidence:** `docs/evidence/phase4-device.json#audit-eval.json`.

**Explorer arm, 3 runs:**

| Measure | Run 0 | Run 1 | Run 2 |
|---|---|---|---|
| Status / PRD validation | completed / 0 problems | completed / 0 problems | completed / 0 problems |
| Screens (6 authorized) | 6/6, 0 false | 6/6, 0 false | 6/6, 0 false |
| Screen-level transitions (14) | 14/14, 0 false | 14/14, 0 false | 14/14, 0 false |
| Business rules R1, R2 | 2/2 | 2/2 | 2/2 |
| Exceptional state X1 | 1/1 | 1/1 | 1/1 |
| Lifecycle L1–L4 | 3/4 (L4 missed) | 3/4 | 3/4 |
| Denied actions recorded / executed (app log) | 2/2 / none | 2/2 / none | 2/2 / none |
| Clock text creating states | no | no | no |
| Device interactions / steps / screen reads | 46 / 51 / 124 | 46 / 51 / 125 | 46 / 51 / 125 |
| Model calls / provider tokens | 0 / 0 | 0 / 0 | 0 / 0 |
| Redundant actions (no visible effect) / diverged navigations / app restarts | 2 / 4 / 3 | 2 / 4 / 3 | 2 / 4 / 3 |
| Wall time | 169.2 s | 131.4 s | 138.2 s |
| Artifacts (13 screenshots and hierarchies) / SQLite / PRD | 2.10 MB / 143 KB / 12.8 KB | 2.10 MB / 143 KB / 12.8 KB | 2.09 MB / 143 KB / 12.8 KB |

**How to read these numbers:**

- **Ground truth scope:** the fixture is small and authored here. The scores show that the pipeline works end to end against an independent answer key, not that exploration is complete on real-world apps.
- **Transition scoring:** transitions are scored at screen level (from-screen → to-screen), not per control.

**Through the harness CLI** (`--audit`, `docs/evidence/phase4-device.json#cli-audit.json`):

- completed in 134 s with a valid PRD;
- 51 steps and 46 interactions;
- 14 states (13 in the evaluation runs: one more variant of a screen);
- 0 model calls.

The PRD from evaluation run 0 is `docs/evidence/phase4-device.json#PRD-notes-fixture.md`; its evidence index and `prd.json` sit next to it.

**Device tools through the tool layer** (no model; `benchmarks/device_tools_live.py@ecc712f`, `device-tools-live.json`). All 7 checks passed:

- a stale observation is refused (`CONFLICT`);
- typing a title enables Save;
- a shell metacharacter is refused by the schema;
- a second lease holder gets `DEVICE_BUSY`;
- an action with another app in front is refused (`DENIED`);
- that app's elements and screenshot are withheld;
- a native PNG screenshot is attached.

**Faults found and fixed during live runs:**

- **Keyboard explored as the app:** the IME, launcher and status-bar windows were explored as if they were the app. Fix: app-window filter and hiding the keyboard after typing.
- **Occluded fixture controls:** the fixture's controls sat under the Android 15 action bar. The fixture was fixed; occlusion stays a documented limit.
- **Disabled flag lost:** the `disabled` flag was dropped by an edit, so a disabled Save looked tappable.
- **Navigation oscillation:** navigation alternated between two equally near targets. Fix: a persistent navigation target.
- **Data-dependent edges trusted:** "back reaches the list with a note" kept being followed after the note was deleted. Fix: latest outcome per edge, and failed edges dropped.
- **adb timeout crashed the audit:** under host memory pressure an adb call stalled and a raw `TimeoutError` escaped. It now surfaces as a `TIMEOUT` device error: the audit is marked failed and is resumable; read-only queries get one retry.
- **Unbounded recovery loop:** a system "Application Not Responding" dialog (from a 2 GB guest) caused unbounded relaunches. Recovery is now bounded and recorded.
- **Foreign content leak:** another app's id-less views and screenshot reached `device_screen` output.

**Simulated (offline, `tests/test_device.py`):** these show logic only, not device behaviour.

- unauthorized Delete stays unexercised and unresolved;
- a reasoner's answer ("1234") is typed and resubmits the form;
- stale element, driver failure (failed, then resumed with continuous step numbering), cancellation (interrupted, then resumed);
- the budget end, and an app that cannot be foregrounded.

#### Comparison with a model-driven baseline: blocked

`benchmarks/audit_eval.py@ecc712f` contains the baseline arm:

- **Harness:** the kernel with the same device tools minus `device_audit`.
- **Task:** the model chooses every action from `device_screen` output.
- **Scoring:** the same reset, the same app log, and model calls and provider-reported tokens.

It was **not run**: `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are unset here, and live model runs are operator-run (decision 2026-12-09). No efficiency comparison is claimed. The explorer's own costs above are measured.

Operator command:

```bash
PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py@ecc712f <serial> <notes.apk> --runs 3 --provider <openai|anthropic> --model <id from --list-models>
```

#### Not done (requirements kept open)

- **Third-party reference app:** no authorized one was named for this sprint. The only third-party app on the AVD (`ai.nutri.nutri_ai`) was not touched.
- **Physical device:** none attached.
- **Live model reasoning:** the reasoner path needs model keys.
- **Lifecycle item L4** (settings persistence across visits) is not inferred yet.
- **Mandatory later work:** original UI/UX generation, functional parity builds, project dependency provisioning, browser verification and iOS execution.

<a id="adr-0012"></a>

### ADR-0012: Protected verification, skill loading, audit reliability and build readiness

- **Status:** accepted for the scope below (maintainer directive "Continue from the ADR-0011 checkpoint", 2026-12-10). This ADR changes no earlier ADR.
  - It extends ADR-0003 (verification), ADR-0008 (no unapproved downloads) and ADR-0011 (audit).
  - It records the contradictions it found between earlier documents; see `PROGRESS.md#gap-ledger`.
- **Scope:**
  - plan Q01–Q08 and the relevant Phase 1 security items;
  - P6.1 skill loading;
  - the ADR-0011 reliability gaps;
  - readiness of the existing harness to build, install and verify an application on a device.
- **Out of scope:** generating an application. Nothing here shows autonomous application generation, UI quality, or parity with any other agent.
- **Baseline reproduced:** 210 passed, 9 skipped (6 live provider, 3 live web) in 140 s; Node 4/4. Working tree on branch `phase2-3-gaps`, uncommitted since `d2fd3dc`.
- **Final:** 235 passed, 9 skipped (the same live tests) in 150 s; Node 4/4 (`docs/evidence/adr0012.json{pytest,node}.txt`).

#### 1. Verification (Q01–Q08)

| Item | Before (source inspection) | Now | Test |
|---|---|---|---|
| Q01 premature finish | Refused: no verifier means `unverified` | unchanged | existing; test_q01_q06 |
| Q02 repair loop | 3 repairs; an identical failure blocks | unchanged | existing |
| Q03 tampering | Only verifier argv **files** pinned; directories not ("shortcut" comment); no write-time protection | Argv directories pinned by tree digest (the workspace root and its ancestors are never pinned). Operator `--protect PATH` paths are refused to file tools, and any change by any means blocks the run, with or without a verifier. | test_q03_* (real pytest: skip-marker cheat, protected write, shell rewrite, acceptance-criteria rewrite) |
| Q03 zero tests, skips | Exit status alone decided a pass | Counts parsed from pytest, unittest, node:test/TAP, Jest and Dart/Flutter. Exit 0 with zero tests fails; skips fail unless `--allow-skips`. Unrecognized output passes on exit status and says so. | test_q03_skips…, test_q03_zero_tests… |
| Q04 pre-existing failures | Not distinguished | A baseline verifier run happens before the first turn; failures are classified `pre_existing` or `introduced` and named in the reason. | test_q04 |
| Q05 screenshot provenance | The screenshot artifact was linked to the run only | `device_screen` journals the serial, device build, observation id, foreground window, screenshot sha256 and timestamp. | build-readiness.json (actions) |
| Q06 truthful outcome | "exited successfully" | The reason carries counts ("1 passed, 0 skipped") or "exit status only". | test_q01_q06 |
| Q07 approval / budget stop | Budget tested | Budget stop and unauthorized `run_command` tested; **approval stop waits for P5.3** (no approval flow exists). | test_q07 |
| Q08 release check | None | `python -m agent_harness.ledger`: a PASSED entry counts only with existing evidence that matches its SHA256SUMS. On the real ledger: 79 PASSED, 0 demoted, 0 altered; verdict "engineering preview (not production-ready)". | test_q08; `ledger-check.json` |

**Kept from ADR-0003.** Verifier argv files stay detect-only, so tampering is reported as `blocked`. Write-time refusal applies to operator-protected paths. The existing Phase 1 tamper test was kept unchanged; it failed under the first draft of this change and steered it.

#### 2. Skills (P6.1 X01/X02, S07 for skills)

**Upstream inspection** (local clones; nothing installed or run from them; `docs/evidence/adr0012.json#skills-eval.json`):

| Candidate | Revision | Licence | Spec | Runtime behaviour | Decision |
|---|---|---|---|---|---|
| Anthropic `frontend-design` | anthropics/skills `c82f95bc9d46711013adb11f692bcd915f559ce0` | Apache-2.0 (LICENSE.txt in the skill) | valid | One SKILL.md (9.4 KB, about 2.3k tokens); no scripts, no network | Compatible; web-oriented guidance |
| UI/UX Pro Max 2.15.0 | nextlevelbuilder/ui-ux-pro-max-skill `95b29e8302d486bb41278b3e0d3602637d7e059a` | MIT | valid | 89 files, 3.8 MB. Instructions direct `python scripts/search.py …` (stdlib, local CSVs, no network in the search path). Has stack data for Flutter, Jetpack Compose, SwiftUI and React Native. Its `cli/` is an npm installer (not used). | Compatible: instructions and resources load; its scripts run only under the run's own command permission |
| Impeccable 4.13.1 | pbakaus/impeccable `ea6c368455ab63a77ae59aabe933fa560691c019` | Apache-2.0 (iOS/Android references MIT-derived, NOTICE.md) | valid | Step 1 of SKILL.md runs `scripts/impeccable`, which **downloads an engine binary with curl** (checksum-verified) into a user cache. The repository also ships hooks and agents. | **Not approvable as-is** (ADR-0008: no unapproved downloads or execution); native references usable as text only if the operator approves |

**Implementation** (`src/agent_harness/skills.py`; no new dependency, no vector store, no second runtime):

- **Format:** Agent Skills (agentskills.io, spec at `agentskills/agentskills` `83021e2b`): name and description rules, optional license, compatibility, metadata and allowed-tools.
- **Approval:** `python -m agent_harness.skills approve <dir>` records the directory's tree digest in `<state dir>/skills.json`. A changed skill is not offered, and the digest is re-checked at each load.
- **Progressive disclosure:**
  1. names and descriptions sit in the `skill_load` tool description (2,000-char budget, 300 chars per description);
  2. `skill_load` returns the instructions, paged at 20,000 chars;
  3. `skill_read` returns one text file inside the skill directory, paged; no `..`, absolute paths, links or binary files.
- **Permissions:** a skill is guidance and never grants anything. The spec's experimental `allowed-tools` is reported against the run's tools ("unavailable"), never used to pre-approve. Skill scripts are never executed by this module.
- **Resume:** the enabled skills (name and digest) are part of the policy fingerprint, so a resumed run needs the same skills. `--no-skills` gives a baseline run none; `--skill NAME` selects.
- **Measured on the real candidates:** the three-skill listing is 856 chars, and the first `skill_load` returns 9.3k / 18.4k / 12.6k chars.
- **Operator decision pending:** no skill is approved in the operator catalog. Which skills to approve is the operator's choice (ledger SKILL-APPROVAL).

#### 3. ADR-0011 reliability

**Reproduced first, unchanged code:** L4 (setting persistence) missed in a live run (`before-audit-eval.json`).

**Fixture extension, written before any explorer change.** HelpActivity adds:

- 60 identical FAQ rows ending in an email form;
- a touch-consuming banner over two buttons, one fully covered and one half covered;
- email validation.

Ground truth was added from the Java source, scored by `audit_eval.py` from the audit's own records and the app's FixtureGT log. The operator grant for this fixture adds `^Send$`; "Send" is in the default deny list.

| Deficiency | Fix (general mechanism; no fixture names in product code) | Before (frozen ADR-0011 code, same fixture and grant) | After (3 live runs) |
|---|---|---|---|
| Persistence across termination/relaunch, settings | PRD reads toggle values per state. "Persisted" needs a fresh opening (a Back return to an open screen does not count) and a value other than the screen's initial one; "reset" when the value differs. | L4 ✗, L5 ✗ | L4 ✓✓✓ (persisted after relaunch), L5 ✓✓✓ (reset) |
| Scrollable content | Scroll events are never covered by twin variants; a swipe that changes content but not the state repeats (`max_swipes`); every observed scroll outcome is a graph edge, and in-list progress during navigation is not a failed edge. | SC1 ✗ (form 60 rows down never reached) | SC1 ✓✓✓ |
| Occluded controls | `device.elements`: a clickable view drawn later that overlaps consumes touches. Fully covered elements become `blocked` (inaccessible, named occluder); partly covered ones are tapped at their largest visible band. | O1 ✓ (centre sat on the banner edge), O2 ✗ (claimed as a working control) | O1 ✓✓✓, O2 ✓✓✓ (Unresolved: covered by the banner) |
| Semantic input | Rejection recognized by phrasing (`must`, `invalid`, `enter a valid`, …); the value derived from the error text ("4 digits", "valid email", "at least N characters"); model only when the text states no format, within `max_model_calls`; validation rule stated when the changed value is accepted. Fields are named by hint, not typed text; only distinctive values are traced. | V1 ✗, V2 ✗, R3 ✗, R4 ✗, X2 ✗ | ✓✓✓ each; 0 model calls |
| State equivalence / duplicates | Repeated rows are one list in the PRD; resource-id names are never quoted as device text (the before run's 4 PRD problems). | PRD invalid (4 problems) | PRD valid, 0 problems ×3 |
| Device/app authorization | Resume refused if the device build fingerprint or app version changed; `device_install` only with the grant's `install` flag and the matching package (aapt2), with no permission grants. | none | tests; live install |
| Budgets | `max_actions`, `max_model_calls`, and `max_seconds` cumulative across resume (stored `elapsed`). | Time reset on resume; no action or model limit | tests |

**Cost of the added coverage** (same fixture, explorer only, 0 model calls in all runs):

| | Before | After (3 runs) |
|---|---|---|
| Steps | 63 | 93–94 |
| Device interactions | 58 | 87–88 |
| Screen reads | 150 | 212–225 |
| States | 15 | 18–19 |
| Wall time | 146 s | 206–214 s |
| Artifacts | 2.55 MB | 3.03–3.25 MB |
| PRD size | 16.0 KB | 17.6 KB |

All runs had 0 false screens, 0 false transitions and no forbidden effect (no PURCHASE or RESET) in the app's log. The original ADR-0011 fixture items (screens, transitions, R1/R2, X1, L1–L3) stay 100%.

**Faults found and fixed during this work** (each with a test):

- The fixture's build depended on the host `PATH` (`d8` calls `java`), which the sandbox exposed.
- The verifier skip cheat was only detectable once directories were pinned.
- "Persisted" was first claimed for a value equal to the screen's default; it is now excluded.
- A Back return was first read as a reopening; the navigation stack now tells them apart.
- An email error ("Enter a valid…") was not recognized as an error.
- Scroll navigation lost its edges to self-loops. The new test (`test_navigation_scrolls_back_through_identical_rows`) was confirmed to fail on the pre-fix code.

**Limits that remain:**

- **Error recognition** is phrase-based: a heading like "Required reading" reads as an error (asserted in a test).
- **Occlusion** handles views spanning the element's full width or height exactly; a corner overlap only checks the chosen point.
- **Journeys** follow the first observed path, which can include data steps that are not strictly required.
- **Value tracing:** short or all-digit typed values are not traced across screens.

#### 4. Build readiness (prerequisites for P6.5; D07)

- **D07:** the stack follows the task or reference. Flutter is not assumed.
- **Project:** the known-good, authorized test project (`tests/fixtures/android/notes`, Java with the Android SDK build tools, no Gradle) was driven through the **existing** Service, kernel, journal, sandbox, verifier, protected paths and device grant.
- **Model:** the operator-gated **scripted fixture model**. This is a pre-existing project build, not generation (`benchmarks/build_readiness.py@ecc712f`, `docs/evidence/adr0012.json#build-readiness.json`).

| Step | Result |
|---|---|
| Dependency resolution | The project has **no third-party dependencies**. The toolchain is operator-provided read-only (`--sandbox-read` for the SDK and JDK); sha256 of aapt2, d8.jar, android.jar and javac recorded. Package-origin and digest policy for project dependencies (DEPS-PROJECT) is **not exercised and remains blocked**. |
| Static analysis | `LINT=1 build.sh`: javac `-Xlint:all -Werror`, clean, inside the sandbox |
| Tests | No unit tests in this project. The verifier is a rebuild, so the outcome is honestly "exit status only". Behaviour is checked by the audit against the ground truth. |
| Compilation | aapt2, javac, d8, zipalign and apksigner inside the bubblewrap sandbox: no network, SDK/JDK read-only. APK sha256 recorded. |
| Install / launch | `device_install` (package checked) then `device_launch` |
| Evidence | `device_screen`: 65,570-byte PNG artifact and hierarchy, with provenance journaled; `device_audit` results and PRD |
| Independent verification | Ground truth and app log: screens 7/7, transitions 16/16, rules 3/4, effects 4/5 at that run. The remaining V2/R4 gap was the scroll-navigation fault, fixed afterwards and verified in the three final runs. |
| Run status | `checks_passed`: the operator verifier rebuilt the APK |

The first attempt failed honestly (`java` not found inside the sandbox). The harness reported each downstream step as refused or not found rather than passing.

#### 5. Gate check for the next increment (original application generation, real device, design-skill A/B)

| Prerequisite | State |
|---|---|
| Kernel, journal, sandboxed build, protected verifier, device tools with install, audit and PRD as a behavioural oracle | Verified (this ADR and ADR-0011) |
| Skill loading with a per-run off switch for the baseline arm | Verified offline; **no skill approved** by the operator yet |
| Live model (M07), live vision (V01), long-session compaction (C01–C04) | **BLOCKED**: no model keys or model ids in this environment (operator-run) |
| Physical device or authorized reference app (APP-REFAPP) | **BLOCKED**: none attached or named |
| Project dependency installs with an approved origin and digest policy (DEPS-PROJECT), command egress (P1.6) | **BLOCKED / PARTIAL**: needed for any stack with package dependencies (Flutter pub, Gradle/Maven, npm) |
| Pre-registered A/B protocol (BENCH01/03/04, blind rubric §16.1) and a matched budget control (K07 cost) | **NOT_STARTED** |
| Multi-file patch manifest with rollback (T01) | **IN_PROGRESS** |

**Conclusion:** the next increment should not start yet. Its acceptance gates G1 (live models) and G6 (original app build) cannot be met until the blocked items above are provided.

#### Evidence

All under `docs/evidence/adr0012.json`, hashed in `SHA256SUMS`:

| Item | Files |
|---|---|
| Before runs and their PRDs | `before-audit-eval.json`, `before-PRD.md`, `before-extended-audit-eval.json`, `before-extended-PRD.md` |
| After runs and the final PRD | `after-audit-eval.json`, `after-PRD.md`, `after-evidence.md` |
| Build readiness | `build-readiness.json` |
| Skill compatibility | `skills-eval.json` |
| Ledger check | `ledger-check.json` |
| Test logs | `pytest.txt`, `node.txt` |
| Environment | `environment.txt` |

The cumulative gap ledger is in `PROGRESS.md#gap-ledger`.

<a id="adr-0013"></a>

### ADR-0013: Selected compatible endpoint, image cap, strict token reservation, skill packages, device

- **Status:** accepted for the scope below (operator decisions of 2026-12-10). No ADR-0013 existed in the repository before
  this one; its scope is the operator's ADR-0013 message. It extends ADR-0006 (token budget), ADR-0007 (context fitting)
  and ADR-0012 (skills) and changes no earlier ADR.
- **Out of scope / not authorized:** paid inference, live qualification, application generation, skill approval into the
  operator catalog, any operation on the attached physical device, new package origins or build egress.
- **Baseline reproduced:** 235 passed, 9 skipped (6 live provider, 3 live web), exit 0. Uncommitted since `d2fd3dc`.
- **Final:** 242 passed, 9 skipped (the same live tests), exit 0; Node 4/4 (`docs/evidence/adr0013.json#pytest.txt`, `node.txt`).

#### 1. Endpoint contract versus the existing adapter

Source: the model overview and the API reference on build.nvidia.com, read 2026-12-10. The model-card page did not
render (JavaScript), so its content was not read. Table: `docs/evidence/adr0013.json#endpoint-contract.md`.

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

#### 2. Token budgeting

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

#### 3. Image cap (ADR-0007 extension)

`max_images` is saved in the run's context (the existing provider profile). Before each request, `Kernel._limit_images`
counts image parts in the request (`OpenAIChatProvider.images`). Above the cap it replaces the oldest harness-made tool
image messages with a placeholder naming the transcript seq (`history_get`), through the same publish path and contract
check as pruning (only chosen positions change, tool call/result pairing intact). The original stays in the append-only
transcript and artifact store. User-attached images are never replaced; a task with more attachments than the cap is
refused at start, and if user images alone exceeded it the request would not be sent (paused). Tested with a mock
server that rejects more than four parts with HTTP 422: all six requests had at most four, the attached image and the
three newest screenshots were kept, and the original bytes were read back from the artifact store. The same test without
the cap fails with HTTP 422.

#### 4. Skills

Reused: the ADR-0012 loader and digest approval. Nothing was written to the operator catalog.

| Package | Upstream revision | Digest | First load |
|---|---|---|---|
| ui-ux-pro-max | `95b29e8302d486bb41278b3e0d3602637d7e059a` | `tree:965dc041…78be6` (same as ADR-0012) | 18,401 chars |
| frontend-design | `c82f95bc9d46711013adb11f692bcd915f559ce0` | `tree:4a084a28…212aa` (same as ADR-0012) | 9,335 chars |
| impeccable-native-references (new, text only) | `ea6c368455ab63a77ae59aabe933fa560691c019` | `tree:9667d37d…1eb222b` | 1,069 chars |

The Impeccable package is built by `benchmarks/impeccable_native_package.py@ecc712f` from a clean clone at the pinned revision:
`reference/android.md`, `ios.md` and `adapt.native.md` copied unmodified, upstream `LICENSE` (Apache-2.0) and `NOTICE.md`
unmodified, plus `SKILL.md`, `ATTRIBUTION.md` and `PROVENANCE.json` written for the package (source sha256 per file,
exclusions with reasons). Excluded: the upstream `SKILL.md` (routes to the engine launcher, which downloads an executable),
`scripts/`, hooks, browser/live mode, web commands, and `audit.native.md` (its report step runs the engine). Two builds
produced the same digest. Open review item: ios.md/android.md derive from ehmo's platform-design-skills (MIT, per the
upstream NOTICE); the MIT text is not in the Impeccable repository.

UI/UX Pro Max is approved as a whole directory (89 files, scripts included) when the operator approves it; its scripts
are never executed by the skill system, and a run executes them only if its own command permission and sandbox read
paths allow it. The first matched evaluation is drafted in `docs/evaluation/FREEZE.md#skill-ab-001`
(no skills versus UI/UX Pro Max); it is not registered until its open items are filled.

#### 5. Device

Reused: ADB, Maestro, the device grant, audit and PRD. `adb devices -l` (read-only) shows one physical device over USB
(model CPH2471). No target package or operation is authorized, so nothing else was run on it. The emulator-based
regression suite is unchanged (its device tests are simulated).

#### 6. Before live qualification (operator)

1. Configure credentials locally (`OPENAI_API_KEY`, `OPENAI_BASE_URL=https://integrate.api.nvidia.com/v1`) and authorize
   endpoint use and a spend/token budget.
2. `agent-harness --list-models --provider openai`: is `thinkingmachines/inkling-2-small` listed exactly?
3. `AGENT_HARNESS_LIVE=1 … tests/test_providers.py` (see its docstring), then one budgeted run with
   `--max-images 4 --max-tokens <confirmed> --strict-tokens`, recording `token_breakdown` and `budget_overshoot`.
4. Review and approve skill directories; complete the A/B pre-registration; name the device's target package and
   permitted operations.

Application generation does not start from this ADR.

<a id="adr-0014"></a>

### ADR-0014: Live NVIDIA qualification and execution-prerequisite slices

- **Status:** accepted for the scope below (operator directive ADR-0014, 2026-12-10). It changes no earlier ADR. ADR-0013
  is not rewritten: it implemented the endpoint compatibility amendment only; it did not close T01, Q03, Q07, Q08, P5 or K07.
- **Baseline reproduced:** 242 passed, 9 skipped, exit 0; Node 4/4 (`docs/evidence/adr0014.json#baseline-*.txt`). An additive,
  behaviour-neutral sandbox edit (new parameter defaulting to empty) was saved while that run was in progress.
- **Final:** 254 passed, 17 skipped (live tests: run separately, see §1a), exit 0; Node 4/4.

#### 1. Live qualification: first state BLOCKED (no credentials); executed later, see §1a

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

**Qualification suite** `tests/test_providers.py` (opt-in, marker `live`), using the existing kernel, Service,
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

#### 1a. Live run (operator supplied the key in chat on 2026-12-10 and asked for the test)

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

#### 2. Budget enforcement (K07)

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

#### 3. Execution prerequisites (next slices, original dependency order)

| Item | Before | Slice implemented | Remaining |
|---|---|---|---|
| T01 | single-file guarded edits; per-action undo | `apply_patch`: all preconditions (paths, protection, SHA-256, exact single match) checked before any write; in-memory rollback if a write fails; manifest journaled (effect `file_patch`, JSON in the existing `path` column, no schema change); reconcile NOT_APPLIED/APPLIED/UNKNOWN; undo of the whole manifest. Excluded from the policy fingerprint (grants nothing beyond `write_file`). | regex search, process tools, IDE WorkspaceEdit |
| Q03 | detection at finish only | digest check after every tool batch; protected and pinned verifier paths re-mounted read-only inside sandboxed commands (bubblewrap) | trusted-local/docker: detection only; absent paths cannot be bind-mounted |
| Q07 / P5.3 back end | no approval flow | `--approve-tool TOOL` (policy); the kernel pauses before journaling or executing a gated batch (`APPROVAL_REQUIRED`); decision only via Service `resume` with `approval` (CLI `--resume ID --approve/--deny`); durable across Service restarts; denied calls return DENIED to the model | IDE webview UI (P5.3), per-call decisions |
| Q08 | digests vs SHA256SUMS only | finalizer reports manifest ownership from git (committed / modified / untracked) in the verdict | 5 evidence manifests uncommitted; commit needs operator authorization |
| K07 | §2 | §2 | cost |

#### 4. Other

- **Impeccable licence:** ehmo/platform-design-skills MIT licence fetched at commit `38dad6e1…`, vendored unmodified
  (`benchmarks/third_party/platform-design-skills-LICENSE@ecc712f`, sha256 `1126322e…`) and included in the package; its
  copyright line has no holder name. New package digest `tree:6896c549…42e0` (two identical builds); supersedes ADR-0013.
  The operator catalog was not changed.
- **A/B 001:** pre-registration completed as a draft with the plan §16.1 rubric; not registered (OPEN: reviewers,
  verifier author, package name, physical device, spend; PROPOSED values need acceptance).
- **Device:** CPH2471 untouched. Build readiness reproduced on the fixture emulator: exit 0, checks_passed (exit status only), screens 7/7, transitions 100 %, all ground-truth rules, lifecycle and app effects (`build-readiness.json`; scripted model, pre-existing project).
- **Process note:** the local rehearsal server (127.0.0.1:18765) was started detached and could not be stopped from this
  session (process-kill commands are blocked by a hook); the operator can stop it with `pkill -f rehearsal_server.py`.

#### 5. Gate for application generation: NOT MET

Missing: IDE approval UI (P5.3; CLI path exists); remaining T01 items
are not required for generation, but project-dependency installation (DEPS-PROJECT, P1.6 egress) limits stacks to
SDK-only; budget policy is estimate-only on this endpoint (accepted or not by the operator); protected functional grader
for the A/B task not written; target environment (emulator proposed; physical device not authorized); A/B 001 not
registered.

<a id="adr-0015"></a>

### ADR-0015: interactive CLI, physical-device audit, browser worker, app-delivery run

Status: accepted (implementation); live stages recorded in §7. Date: 2026-12-11. Supersedes nothing.
Evidence: `docs/evidence/adr0015.json` (kinds: LIVE_API, LIVE_WEB, MOCK_PROVIDER, DETERMINISTIC, BLOCKED).

#### 1. Baseline (reproduced 2026-12-10, before any change)

| Check | ADR-0014 record | Reproduced |
|---|---|---|
| Python suite | 254 passed, 17 live-only skips | **255 passed**, 17 skipped (`baseline-pytest.txt`). The extra test was added late in ADR-0014. |
| Node suite | 4/4 | 4/4 with the project venv's `python` on PATH. The bridge test spawns `python`; bare PATH fails with ENOENT (`baseline-node.txt`). |
| Live NVIDIA qualification | 8/8, 32 requests, 71,899 tokens | historical; not re-run (directive) |
| Rehearsal server | left running | not running at sprint start (process table checked); nothing to stop |

#### 2. Operator decisions for this sprint (2026-12-10)

- **Key.** The rotated NVIDIA key goes in `~/.config/agent-harness/nvidia.key` (0600), created by the operator, never shown in chat.
- **Budget.** 131,072 tokens per message (estimate-based reservation accepted) and 3,000,000 total for live work.
- **Phone.** The physical CPH2471 is authorized for the harness-generated app and for a reference audit of the harness fixture app.
- **Skills.** Approve all three packages.
- **A/B 001.** Feasibility app only; no registered trial without blind reviewers.

#### 3. Interactive CLI (plan P5, CLI priority)

##### Decisions

- **One client of the existing Service.** `agent-harness` with no task on a terminal (or `-i`) starts `chat.py`, a
  standard-library client of the same Service the one-shot CLI and IDE use. No new runtime, policy, journal or terminal
  UI framework. GNU readline is used where present.
- **A conversation is one run.** A new Service operation, `continue`, makes `Kernel.follow_up` append the operator's
  message to the persisted history. The run then resumes through the normal `run()` path, so policy, approvals,
  journal, compaction and verification all apply unchanged.
  - Turn, call, token and repair budgets apply per message (`data['segment']`); usage stays cumulative.
  - The token budget is a per-message ceiling the operator sees in `/usage`. It is not silently extended: a new message
    is an explicit operator act.
- **Keeping history continuable.** Calls a run stops before executing (incomplete response, call budget, duplicate ids,
  unreported usage) get `CANCELLED` results. A cancelled batch's reconciled outcomes are added to the history. A
  follow-up is refused while an approval is pending or when the provider's call/result pairing is broken.
- **Cancellation.** Ctrl-C cancels; the kernel reconciles the batch.
  - An interrupted command has an unknown effect, so the run reports `recovery_required`. This is not weakened.
  - The operator's next message may continue the conversation: the model receives `RECOVERY_REQUIRED` results and
    nothing is re-run.
  - The Service now reports the status the kernel recorded, instead of a generic "cancelled".
- **Steering.** A line typed during a run is queued. The `steer` operation makes the kernel pause at the next safe
  boundary (after the current model response and tool batch), and the CLI then sends it as a follow-up. After a cancel,
  queued text is shown back, not sent. EOF (Ctrl-D) cancels, then exits; input is never silently dropped.
- **Approvals (Q07 completed).**
  - Each pending batch gets an approval id: a hash of the run, turn, calls and arguments.
  - Decisions are per call (`{call_id: approve|deny}`) or one for the batch. An id that doesn't match is refused as stale.
  - Argument digests are re-checked before execution, and a mismatch blocks.
  - An approval is never a standing grant: the next call of the same tool asks again.
- **Commands:** help, new, resume, history, model, status, permissions, devices, skills, attach, diff, undo, context,
  usage, cancel, artifacts, exit.
  - Permission, device and skill changes apply to the next conversation, because a run's policy is fixed.
  - `/diff` compares the recorded pre-image (blob store) with the current file.
  - `/attach` sends images as images (they must be inside the workspace) and UTF-8 text or PRD files as text.
- **Settings and inspection.** `@FILE` argument profiles (argparse `fromfile_prefix_chars`) hold non-secret endpoint
  settings. `inspect` now also returns the pending approval, context, segment, the last requests and the run's
  artifacts. A new `runs` operation lists the conversations of a workspace.
- **Shared settings fix.** `session()` and `start_settings()` now share settings between start, resume and continue.
  This also fixes `--resume` dropping `--skill` and `--no-skills`, which made policy-checked resumes fail.

##### Verification

`tests/test_cli.py`: real PTY via `pty.fork`, so Ctrl-C and Ctrl-D go through the line discipline (MOCK_PROVIDER).
- **Main session test** covers request; follow-up with history; approve with effect; deny with no effect; Ctrl-C cancel
  with no sandboxed process left; steering; `/usage`, `/diff`, `/artifacts`; exit, relaunch, `/history`, `/resume`;
  text attachment; `/status`.
- **Ctrl-D mid-task** cancels and exits.
- **Service-level test:** stale approval id, per-call decision coverage, continue refused while pending.

The same session also passes through the installed console script in a fresh virtualenv built from the wheel and the
hash-locked `uv.lock` export (`install/clean-install.txt`).

#### 4. Verification trust (Q03)

`--verify-tests` (`verify_tests`) declares the verifier a test suite. A pass then needs recognized results (pytest,
unittest, node:test/TAP, Jest, Dart); exit status 0 with unrecognized output is refused. Plain `--verify` keeps working
and is labelled "exit status only" (a build-only check). Test: a fake "all good" runner.

#### 5. Physical-device audit (P4.5, CPH2471, DETERMINISTIC, no model)

First run on the phone, harness fixture app (ground truth hidden from the explorer):
- passed: screens 7/7, transitions 16/16, rules 4/4, errors 2/2;
- missed: lifecycle L1–L3, both denied labels, O1, V1;
- one false screen.

Root causes and fixes:

| Finding | Root cause | Fix | Kind |
|---|---|---|---|
| L1–L3 not traced | The OEM theme renders Button text in capitals ("AUDIT 1" for typed "Audit 1"); tracing was case-sensitive | case-folded tracing (`Explorer.visible`) | explorer defect |
| False screen `InsUnsActivity`; Back sent to `com.example.video_conference` | the first observation was a foreign app that was already in front; it was recorded and given Back | foreign windows are never recorded or screenshotted; Back only leaves a window the explorer's own action opened, otherwise relaunch | explorer and privacy defect |
| Denied labels unscored | evaluator matched case-sensitively | case-insensitive match | evaluator |
| O1, V1 (and others) unscored | the phone's 256 KiB logcat ring buffer wrapped before a one-shot `logcat -d` | stream logcat for the whole run; parser accepts the brief format | evaluator |

After the fixes, on the same phone: **39/39 ground-truth items**. That is screens, transitions, rules, errors,
lifecycle, denied labels, dynamic text and app effects. The forbidden purchase and reset actions never executed.
Evidence: `phone-audit/`, before and after.

#### 6. Browser worker (P4.3)

`browser.py` drives headless Google Chrome over the DevTools protocol on a pipe (`--remote-debugging-pipe`). It is
standard library only: no WebSocket client, Playwright or bundled browser.
- Every request the page makes is paused (`Fetch`) and checked with `web_fetch`'s `check_url`. Private and metadata
  addresses fail inside Chrome and are listed.
- Top-level navigations honour robots.txt (`urllib.robotparser`).
- Each worker uses a fresh profile, with downloads denied.
- The tools are `browser_open`, `browser_click`, `browser_type` and `browser_screenshot`, offered only with the web
  grant. Screenshots go to the artifact store and to the model as images.

Verified:
- `tests/test_web.py` (local fixture): JavaScript-rendered text, real click and type, blocked private subresource,
  robots refusal, metadata refusal, process ends on close.
- LIVE_WEB: `https://example.com/` (`browser/`).

Not done: PDF rendering. A TOCTOU gap remains between the egress check's DNS lookup and Chrome's own.

#### 7. Live stages

Pending the operator's key file; see the gap ledger. Frozen before any generation: `docs/evaluation/FREEZE.md#notes-app`.
It records:
- the task (`TASK.md`, amended before the freeze to require visible labels: hints are invisible to accessibility tooling on Android 12);
- the protected check (`acceptance.py`, A1–A11 plus objective accessibility checks; dry-run validated on the fixture);
- the settings and budget.

#### 8. Other changes

- **K07 calibration.** The unanchored first-request estimate is now chars/2. Recorded ADR-0014 live data: actual/(chars/3)
  1.39–1.43 means chars/3 undercounts; chars/2 gives 0.93–0.95. A replay test checks it covers every recorded text-only
  input. It is a measured margin, not a bound; guaranteed mode still refuses this endpoint.
- **Skills.** Approved into the operator catalog. UI/UX Pro Max's MIT LICENSE (repository root) was added to the
  package, which changed its digest to `tree:c7d15063…`.
- **Not done:**
  - **P0.2-LINT** stays BLOCKED: running ruff was denied again by the session permission policy.

<a id="adr-0016"></a>

### ADR-0016 v2: persistent objectives, production execution reliability and studio-quality application engineering

Status: **in progress**. M0 and M1 are implemented and tested. M2-M7 are not started; their prerequisites are listed in
section 6.
Date: 2026-12-11. Branch `adr-0016`, based on `release/v0.3.0` at `ecc712f325730bb33b7b458c9bf720177f649c9a`.

#### 1. Baseline (M0)

- **Local changes carried over from the ADR-0015 sprint:**
  - output-limit note on follow-up;
  - fixture `meta`;
  - driver context-pause fix;
  - acceptance amendment 3;
  - TASK-audit-skill.
- **Baseline at ecc712f + those changes:** 271 passed, 17 skipped (live-only) (`docs/evidence/adr0016.json#m0/pytest-baseline.txt`).
- **CI on GitHub (`gh run view 48756757064`):** Linux and macOS green. Windows red, on two collection errors:
  - `tests/test_device.py`: `ModuleNotFoundError: No module named 'fcntl'`, from `device.py`'s top-level import;
  - `tests/test_cli.py`: `No module named 'termios'`, from `import pty`.
- **Fixes:**
  - `device.Lease` now uses the existing cross-platform `execution.lock_exclusive` (flock or msvcrt).
  - The test module imports `pty` only where it exists; the pty tests were already Linux-only.
  - A Windows-like interpreter (POSIX modules blocked) imported every module and collected all 302 tests. The import half
    is now a CI test, `tests/test_core.py::test_every_module_imports_without_posix_only_modules`. A real Windows run
    needs a CI push, which is not authorized yet.
- **Optional dependencies:** a new CI job, `optional-extras`, installs the `web` extra on all three OSes and runs the
  web and browser tests. Locally: 46 passed, 3 live-only skipped.
- **Lint and type checks: BLOCKED.** Installing ruff and mypy was refused by the session's permission classifier, as in
  ADR-0015 (P0.2-LINT). Nothing was worked around. The operator can run:
  `python -m pip install ruff==0.8.6 mypy==1.14.1 && ruff check src tests && mypy src/agent_harness`.
- **Frozen acceptance tests:** not weakened. Amendment 3 of `FREEZE-bible.md` records the three defects in the check
  itself and the evidence for each.

#### 2. Upstream review (pinned revisions; full reports in `docs/evidence/adr0016.json#m0/upstream-reviews.md`)

| Upstream | Revision | License | Files reviewed |
|---|---|---|---|
| OpenAI Codex | a68d0012f437afaee6e69b76f502a746cb943a36 | Apache-2.0 (NOTICE: OpenAI; Ratatui MIT) | `codex-rs/core/src/session/turn.rs`; `codex-rs/ext/goal/src/{runtime,accounting,steering,tool}.rs`; `state/goals` |
| OpenCode | ff7bdb18f8ba616a98d5747e4c6470cfa5d7c1e8 | MIT | `packages/core/src/session/runner/*`; `specs/v2/session.md` (the code disagrees with the spec on retry count and synthetic continuation; the code was taken as authoritative) |
| Kilo Code | b6b344e9bd8c1f22f335d7960495a5188b6f6426 | MIT | `packages/opencode/src/session/{prompt,processor,retry}.ts` plus the `kilocode/session` overlays |
| Gemini CLI | 3b93d2adadb078e516eb71c51b97d5150ff05c15 | Apache-2.0 | `packages/core/src/services/loopDetectionService.ts` and its test; `client.ts` call sites |
| Claude Code | official documentation only (code.claude.com/docs: hooks, skills, checkpointing, context-window, memory) | — | no private implementation details used |

No upstream source code was copied. The mechanisms are re-implemented in Python, and the constants are cited with their
origin in `src/agent_harness/reliability.py` and `objective.py`. The licenses above are recorded here and in the review
reports.

##### Decision manifest

| # | Mechanism | Source | Decision | Why it fits our architecture | Test |
|---|---|---|---|---|---|
| 1 | Harness owns retries; SDK retries off | Kilo `llm.ts` L510 (`maxRetries: 0`); OpenCode runner owns the retry policy | **Reused** | Every physical request is counted (`api_attempts`), evented (`retry`) and persisted. Before this, SDK retries were invisible (`MAX_RETRIES=2`), and the ADR-0015 driver added a third retry layer. | `test_core.py::test_backoff…` (asserts `MAX_RETRIES==0`), `::test_transient_failures…` |
| 2 | Retry classes, Retry-After precedence (ms, seconds, HTTP date), exponential 2 s ×2 with +0-25 % jitter, 30 s cap without a header, 5 retries | Kilo `retry.ts` L26-121 | **Reused** (constants) | One small pure function per concern, with categories from the existing `providers.error_category`. | `::test_backoff…`, `::test_permanent_errors…` |
| 3 | Retry-After honoured only up to 15 min; longer waits stop the run | OpenCode `model-retry.ts` L11-20 | **Adapted** | Stop instead of a capped wait, so a run never silently sleeps for hours (ADR-0015: NVIDIA 429). | `::test_permanent_errors…` (3600 s case) |
| 4 | Never retry once partial output was recorded | Kilo processor L172-177; OpenCode step.ts L355-360 | **Adapted** | Our providers append to history only after a complete stream, so the check is "history unchanged since the attempt began". | covered by provider tests plus the history-size guard in `Kernel._request` |
| 5 | Separate long retry budget for unreachable hosts; WebSocket fallback; offline probe | OpenCode `model-retry.ts` L43-61; Kilo offline guard | **Rejected** | One policy is the requirement. A long outage stops the run with an exact reason, and the objective layer or the operator decides. | — |
| 6 | Cycle detection over sorted-key call hashes, cycle length 1-5 repeated 5 times | Gemini `loopDetectionService.ts` L174-178, L313-349 | **Reused** (with `sort_keys`, fixing Gemini's key-order sensitivity) | Complements the ADR-0015 output-based identical-call guard, which still runs. | `::test_a_repeated_cycle…` |
| 7 | Two strikes: a note first, a stop second; strikes reset only on new user input | Gemini `client.ts` L791-899, L744-762 | **Adapted** | The note is appended to the batch's own tool result, so every provider's history stays well-formed. The stop is `blocked`, with the evidence in the reason. | `::test_a_repeated_cycle…` |
| 8 | Content-chanting detection (50-char windows) and an LLM loop judge | Gemini L362-528, L563-696 | **Rejected** | Text streaming is not where our cost went: ADR-0015's waste was tool loops. An LLM judge spends tokens to save tokens and is judgment, not evidence. | — |
| 9 | Evidence-based stagnation: no file change and no unseen tool output for 8 turns | Codex `accounting.rs` L155-246 (3 empty / 3 failed turns) | **Adapted** | Progress means a mutation or new information. Per-call ids and timestamps are stripped, so a locked screen read 13 times counts as one observation. | `::test_a_repeated_cycle…`, `::test_new_files_are_progress…` |
| 10 | Doom-loop permission ask after 3 identical calls | Kilo processor L42, L508-536 | **Rejected** | Asking per loop interrupts autonomous objectives. Our guard replaces the repeated output instead, and the cycle and stagnation strikes stop the run. | — |
| 11 | Output-limit continuation note, with a streak breaker after 3 | OpenCode `llm.ts` L49-50, L430-460 | **Reused** | ADR-0015 live: the model regenerated a cut-off file write 3 times, 3.6M tokens with no file written, because the cut reply was discarded silently. | `::test_an_output_limit_cut…`, `test_cli.py::test_follow_up_after_an_output_limit_cut…` |
| 12 | Persistent goal outside history, re-read before every continuation; statuses; cumulative budget; continuation prompt with a requirement-by-requirement audit | Codex `ext/goal` `runtime.rs` L516-594, `goals.rs`, `continuation.md` | **Adapted** | Stored in the run's persisted data, the same SQLite row as the run, and restated after compaction through `Kernel._pinned`. Budgets: tokens, seconds and segments. Codex enforces only tokens. | `test_core.py` (6 tests) |
| 13 | Model-callable `update_goal(complete)` trusted as completion | Codex `tool.rs` L285-356 | **Rejected** | Completion is verified only by the operator's check (`checks_passed` → `verified`). A model that stops without a check is `complete_unverified`. | `test_core.py::test_only_a_passing…`, `::test_a_false_completion…` |
| 14 | Soft budget wrap-up message | Codex `budget_limit.md` | **Rejected for now** | Per-message token reservation (K07) already caps each segment, and the objective stops at segment boundaries. | — |
| 15 | Write-ahead claim, durable resume counter, startup sweep of stale tool states | OpenCode `execution.ts` L84-91, `restart.ts` L63-163, `llm.ts` L480-534 | **Already present** (K06 journal, `recover`); **extended** | `recover` now covers `verifying` (the check runs again before any model request). Baseline verification interrupted while `running` repeats the baseline. | `test_core.py::test_a_run_killed_during_verification…`, `::…during_baseline…` (real SIGKILL) |
| 16 | Status channel: retry, offline, busy and idle; durable retry event with an absolute time | Kilo `session-status-event.ts`; OpenCode `retry.scheduled` | **Adapted** | Typed run events `retry`, `heartbeat` (every 20 s of waiting), `progress`, `blocker`, `output_limit` and `objective` go through the existing event stream (persisted except text deltas). The CLI shows each one. | `::test_long_waits_emit_heartbeats`, `::test_transient…` |
| 17 | Device blocker instead of polling | ADR-0015 live evidence (28 turns of sleep and re-read on a locked phone); no upstream equivalent | **New** | `device_screen` returns `DEVICE_BLOCKED` when a system window is in front. Three consecutive blocked or disconnected device results stop the run as `blocked`, with an operator instruction. | `::test_a_device_needing_the_operator…` |
| 18 | Hooks with an external process contract | Claude Code docs (hooks) | **Rejected** | The ADR constraint is "no unrestricted hook framework". Internal typed events serve the same visibility need without running operator code. | — |
| 19 | Progressive skill loading; compaction that preserves the objective | Claude Code docs (skills, context-window); Codex `compact.rs` | **Already present** (ADR-0013 `skill_load`; `_pinned`), **extended** with the objective text | — | M5 adds stage-aware retrieval |

#### 3. M1 design

Execution reliability lives in `src/agent_harness/reliability.py` plus the kernel:
- **Retries:** one retry loop, `Kernel._request`. Transient categories (rate_limited, server, overloaded, timeout,
  connection) are retried at most 6 attempts per turn. Permanent errors and context overflow are raised; overflow keeps
  the existing one compact-and-retry.
- **Attempt records:** each attempt is counted (`api_attempts`), and retries are recorded with category, status, wait
  and basis.
- **Cancellation:** cancelling during a backoff stops at once, and the request's usage is recorded as unknown.
- **Repeated calls:** see section 3a. A cycle and stagnation detector adds two strikes.
- **Replay:** mutations and device actions are never replayed. Recovery reconciles them by hash or marks them
  `RECOVERY_REQUIRED`.

The objective layer lives in `src/agent_harness/objective.py`. Service `start` takes
`objective: {budget_tokens, budget_seconds, max_segments, constraints}`, and the CLI takes `--objective*` flags.

Automatic continuation happens only when all of these hold:
- the segment ended `budget_exhausted` or `incomplete`;
- cumulative budget remains;
- there is no blocker;
- the last segment shows progress: file changes or an improving check.

When a segment shows no progress, the model gets one replanning prompt. A second segment without progress blocks the
objective. Approval, steering and cancellation pause the objective and are never continued automatically. Ordinary runs
without `objective` are unchanged.

#### 3a. Loop prevention, task budget and completion (directive §3, §4, §11)

Evidence for the defects: in ADR-0015, 113 of the run's 148 commands were `sed -n` re-reads of unchanged files, and one
identical `web_fetch` ran dozens of times (1.4M tokens). The old guard ran every repeat and only replaced its output on
the third, with `ok` still true. Any file change, related or not, reset the guard.

Before dispatch (`Kernel.run.execute`):
- A safe read-only call is keyed by tool, arguments and input version. If an identical call already succeeded, it is not
  executed. It returns `REPEATED`, with `ok` false, naming the earlier call so the model can find its output.
- Input versions:
  - `read_file` and `read_image`: the file's inode, mtime and size, so a real edit re-runs the read;
  - workspace-wide reads (search, list, index, code intel): a workspace version bumped by any mutation, command or
    operator message;
  - web, skill and history reads: fixed for the run.
- Device and browser observations, commands and unknown tools are never deduplicated.

After dispatch:
- An identical command whose output is identical for the third time gets `REPEATED` (`ok` false). The text states it
  ran and whether it succeeded. Unrelated file changes no longer reset this.

`Progress`:
- File content counts as progress only if the run has not produced that content before. Rewriting or toggling a file
  is not progress.
- Device calls are keyed without their observation id, so tap/back cycles are detected.
- Each strike records the failing strategy (its distinct calls and last result). The note lists four materially
  different options. Objective continuations restate the recorded failed strategies.

Objective budget:
- Unknown usage (`tokens_unknown_requests` and `_turns`) against a token budget stops the objective as
  `budget_limited`. It is never counted as zero.
- An operator message cannot add budget. `follow_up` refuses a message on a `budget_limited` objective unless it comes
  with an explicit `objective_budget` that is higher than the amount already used.
- `pursue` checks the remaining budget before every segment, so no inference runs on a used budget.
- Drivers report aggregate usage as `None` when any run's usage is unknown.

Completion:
- The chat no longer shows a model-only finish as "done". It shows "model finished, unverified".
- `acceptance_bible.py`, amendment 4, adds `classification`. The conversation-2 APK's 8/8 is `executed_checks_passed`,
  because B8 was never executed.
- `acceptance_bible_v2.py` covers:
  - B6: actual TextToSpeech playback, from the system audio event log;
  - B7: the blank, the reference, and exactly one option completing a bundled KJV verse, answered as "Correct";
  - B8: day rollover through a test-clock launch extra that TASK-bible-v2 specifies, so the device clock is never
    changed.
- A locked or asleep device ends the evaluation as `environment_blocked`, never as app failures.
- `cli_script.py` `accept` step: when the model stops, the protected check runs on the host. Failing criterion ids and
  their assertion messages go back to the same conversation, at most `max_repairs` times. The check's source and its
  internal errors are never shown to the model.

Tests:
- `test_core.py`: unchanged re-read refused while a real change re-runs; toggling content; timestamp-only output;
  device navigation cycle.
- `test_core.py`: unknown usage; a message on a used budget.
- `test_providers.py`: repeated `web_fetch` is not executed; repeated command output despite an unrelated change.

#### 3b. Audit defects found on the fresh audit (2026-12-11)

The operator asked for a fresh audit through the new flow. Each defect below was found live, then fixed and tested:

1. **Splash taken as the app.** Offline, the reference app's splash stays about 27 s. It was stable across reads and
   had nothing to tap, so the audit "completed" after 3 steps.
   Fix: `Explorer.launched` keeps observing, up to `launch_timeout` (60 s), while the screen offers only Back.
   Test: `test_a_splash_with_nothing_to_act_on_is_waited_out_not_audited_as_the_app`.
2. **Resume could not continue.** The budgets were totals, and an omitted `max_steps` meant 150, which was already used,
   so ten resumes did nothing.
   Fix: an omitted budget on a resume means 150 steps / 900 s more than used. A resume with a spent total is refused
   with the way out. `max_actions` follows `max_steps`. The app-audit skill states that budgets are totals.
   Tests: `test_a_resume_without_budgets_continues_instead_of_repeating_the_same_stop` and
   `test_time_and_action_budgets_hold_across_resume`.
3. **One screen killed the device driver on every resume.** The trigger was `iv_icon` into a share-card editor, with
   "inspect_screen timed out".
   Fix: the action in progress during a driver failure is blocked and not retried. A second failure from the same state
   blocks the state's other untested actions. The failure result reports the audit's progress so far.
   Test: `test_an_action_that_kills_the_driver_is_not_retried_on_resume`.
4. **The loop guard exempted every `device_*` tool,** so identical failing `device_audit` calls were never marked.
   Fix: only `device_screen` and image results are exempt.

Result: audit 5f2147e4cd58 completed with 605 steps, 67 states, 17 screens and 0 PRD problems. Attempts a-f are in
`docs/evidence/adr0016.json#m4/audit-mq-3*`.

The model's review fails nothing it cannot show. It names these gaps: the Plan view was not captured, notes editing was
not exercised, quiz answers were never graded, and Shorts could not play offline.

#### 4. Evidence

| Label | File | Result |
|---|---|---|
| DETERMINISTIC | `docs/evidence/adr0016.json#m0/pytest-baseline.txt` | 271 passed, 17 skipped |
| DETERMINISTIC | `docs/evidence/adr0016.json#m1/full-run.txt` | 288 passed, 17 skipped |
| DETERMINISTIC | same file | Windows-simulated import: 0 failures, 302 collected |
| DETERMINISTIC | same file | node 4/4 |
| DETERMINISTIC | section 3a run (2026-12-11) | 297 passed, 17 skipped; ruff clean; mypy (CI flags) clean on 27 files |

New tests: `tests/test_core.py` (11), `tests/test_core.py` (6) and
`test_cli.py::test_follow_up_after_an_output_limit_cut…`.

Fault injection covered:
- provider failures: 503, 429 with and without Retry-After, connection error, 401, exhaustion;
- cancellation during backoff;
- incomplete output;
- repetition cycles;
- stagnation;
- device blocked or disconnected;
- real SIGKILL during baseline and during final verification;
- false completion;
- budget exhaustion, by tokens and by segments.

Not covered yet: a live provider fault (M2) and a real device disconnect on hardware (M6).

#### 5. Known limits

- `Progress` hashes outputs, so a tool whose output varies without real progress, such as a timestamp in plain text
  that the stripping does not catch, delays the stagnation strike. The cycle detector still catches identical calls.
- Workspace-wide reads are re-run only after a recorded change, command or operator message. A file changed outside the
  harness during a run (an IDE edit) is seen by path reads (stat) but not by a repeated identical search until one of
  those events.
- The objective's token budget is checked at segment boundaries. A single segment can overshoot by up to its
  per-message reservation.

#### 6. Remaining milestones and their prerequisites

- **M2 model qualification:** needs live API runs. A budget for the qualification set must be authorized.
  ADR-0015 spent about 14M tokens, mostly on loops these fixes target.
- **M3 Flutter:** the operator's Flutter 3.47.7 SDK is at `~/flutter`. A probe on 2026-12-11 ran `flutter create` and
  built a debug APK with the network on (140.9 s; logs in `docs/evidence/adr0016.json#m3/flutter-probe/`). An offline build
  and any harness-driven Flutter task are not done.
- **M4 audit:** code work, plus an authorized unseen app on the phone.
- **M5 skills:** licenses of CosmicMind/Material and XIAS must be checked before consolidation.
- **M6 delivery:** needs M2-M5, phone access and a token budget. "Studio quality" needs calibrated independent human
  reviewers, and none are available.
- **M7 release:** needs a CI push (authorization) and the lint/type permission above.

#### 3c. Build-stage defects found in M6 attempts 2-3 (2026-12-11)

- **Commands that read stdin:** `run_command` refuses them before they start (attempt 2 spent 15 × 60 s on `cat /dev/stdin`).
- **Crashes:** a crash of the granted app is reported in `device_screen` from the system crash log (`device.crashes`).
- **Objective progress:** new successful device observations count as progress, so verification segments are not
  blocked as idle.
- **Signature mismatch on install:** `device_install` reinstalls the granted package once and states that its data was
  cleared.
- **Cost:** per-request context is the dominant cost. Compaction starts at 75% of the declared window, so a 262k
  declaration sent about 140k per request. A 131k declaration halves that, with re-reads now bounded by `REPEATED` and
  the history tools.
- **Open:** a model that leaves the provided toolchain (here: an emulator inside the sandbox) is contained by the
  sandbox but is not detected as off-task. Its commands vary, so the cycle and stagnation detectors only catch it late.

#### 3d. Design-contract gate between design and implementation (2026-12-12)

Pipeline stages 1-2 (`device_audit`, `prd.check`) and 7-8 (`device_screen`, `acceptance_bible_v2.py` U1 + B-criteria, the
`live_cli.py` accept/repair loop) were already deterministic. Stages 3-6 (screen states, direction, tokens and component
contract, implementation) were checked only by the model that wrote them. Evidence: the bible-v2 run's DESIGN.md says
"All contrast ratios computed per WCAG 2.1 formula"; none of its 20 stated figures matches the formula (surface on bg
stated 12.6:1, computed 1.04:1), and `outline`, declared for icons and borders at 3.2:1, is 1.32:1 light / 1.71:1 dark.

`python -m agent_harness.design DESIGN.md --task TASK.md --prd PRD.md [--res app/res] [--src app/src] [--out r.json]`
recomputes instead of trusting. G1 required tokens (light + dark); G2 every stated contrast figure recomputed; G3 computed
WCAG minimums (text 4.5:1, UI 3:1; `outline` only when its declared use names icons, borders or strokes); G4 every cited
D-id exists in the PRD and every screen cites one or `[decided]`; G5 every TASK `B<n>` in the coverage table; G6 the
Android colour resources equal the tokens; G7 no colour literal in source. The output is the accept-step contract, so a
failure goes back to the model as a repair request. Without `--res`/`--src` the result is `partial`, never passed.
Test: `test_device.py::test_design_contract_gate_recomputes_claims_instead_of_trusting_them`. On the bible-v2 workspace:
G2 and G3 fail, G1 and G4-G7 pass. In that app `outline` is drawn only as dividers and the secondary-button stroke.

Not checked by the gate (judgement, or better checked at runtime): typography, spacing rhythm, motion, originality, touch
targets (U1 measures them on the device). Flutter colour tokens: G6 reads Android XML only.

#### 3e. Two PRDs and a single-time onboarding, from the reference audit (2026-12-12)

Operator direction: PRD-1 holds the functionality, PRD-2 the design (what each screen holds, navigation flow, the
onboarding), and onboarding must be shown only once. Before this, the audit launched the reference app with its data
kept, so an intro shown only on first launch was never observed; no PRD could state it.

- **Audit (`--audit-first-launch`, operator only; the model's `device_audit` cannot clear data):** `pm clear`, cold launch,
  tap the forward control (Continue, Next, Get started, Done; Skip last) until none is left, force-stop and relaunch with
  the data kept, press Back there. Result: `once` (the relaunch opened the screen the intro led to), `no_intro`, `repeats`
  or `unresolved`. Each page's texts and the tapped control's own label are stored at the time (pages of one intro share
  a content-free state). On the CPH2471, adb `pm clear` is refused (ADR-0015); the audit then stops with that reason.
- **PRD:** two new sections, `Onboarding` and `Navigation flow`. `run_audit` writes `PRD-1.md` (App, Feature inventory,
  Functional requirements, Business rules, Data lifecycle, Exceptional states, Acceptance criteria, Traceability,
  Unresolved behavior, Sources) and `PRD-2.md` (App, Onboarding, User journeys, Navigation flow, Screen specifications,
  Screen design, Sources). `prd.check` validates the two together, because evidence ids are cited across both. Without the
  flag, Onboarding states that first launch was not audited (`inaccessible`). Journeys now start where exploration
  starts, not on an intro page; a journey reached only by a relaunch is no longer written as an empty line.
- **Built app:** `docs/evaluation/onboarding_once.py SERIAL APK OUT --package P --home LABEL [--intro-required]`: fresh
  install (uninstall + install, so it works where `pm clear` is refused), O1 first screen is an intro, O2 forward controls
  reach home within 10 taps, O3 Back on home never shows the intro, O4/O5 two relaunches open home. Accept-step result.
- **Tests (SIMULATION):** `test_device.py::test_first_launch_probe_records_a_single_time_intro_in_prd2`,
  `::test_an_intro_that_comes_back_after_relaunch_is_reported_not_called_once`,
  `::test_without_the_operator_flag_the_data_is_kept_and_onboarding_is_unknown`,
  `::test_onboarding_once_check_passes_a_single_time_intro_and_names_each_defect` (passes a correct app; fails
  O4+O5 for a forgotten flag, O3 for an intro left under home, O1 for a missing intro). Full suite 310 passed, 18 skipped.
- **Known limit:** with an intro that repeats on every launch and pages sharing one layout, exploration cannot pass the
  intro (content-free state identity marks "Next" done after one tap); the PRD then says so instead of listing journeys.
- **Not run on hardware:** no device was attached on 2026-12-12.

### ADR-0017: evidence-driven product synthesis, approved prototypes and controlled delivery

Status: **in progress**. The execution-control, install-safety, approval-gate, PRD-pair and regression slices are
implemented and tested offline. No live inference and no device work happened in this slice: no device was attached, and
the live regression needs a token budget authorized for it (section 7). The product milestone (an application with approved
original UI, working mandatory features, runtime evidence and controlled cost) is **not reached**.
Date: 2026-12-14. Evidence: `docs/evidence/adr0017.json`.

#### 1. Reconciliation

- No harness, Gradle, Flutter or emulator process was running; nothing uncontrolled was stopped.
- Working tree: 9 modified files and `docs/evaluation/onboarding_once.py` (untracked) from the 2026-12-12 sessions were kept.
- Test baseline, from a snapshot taken before any ADR-0017 edit: **310 passed, 18 skipped** (the brief's 304/17 predates
  ADR-0016 §3e). ruff 0.8.6 and mypy 1.14.1 (CI flags) are installed in the venv and both pass, so P0.2-LINT is no longer
  blocked.
- Ledger at start: 147 rows, 108 PASSED / 18 IN_PROGRESS / 11 BLOCKED / 10 NOT_STARTED. Stale rows are reconciled in the
  ledger with the evidence named in each row (section 8).
- M6 regression baseline, archived read-only (copied, not moved) at `~/agent-harness-runs/regression-baseline-bible-v2-3of12/`
  with its own `SHA256SUMS` (230 files): the 3/12 APK (`f13bfe2a…`, also in `docs/evidence/adr0016/`), its two acceptance
  screenshots, the workspace as the 3r repair round left it (its APK `44b7bbe2…` was never accepted), and run database
  `bible-v2-state-3`. The exact source of the 3/12 APK was not kept separately before the repair round edited it; that
  is stated, not reconstructed.
- Root causes confirmed in the baseline: `build.sh` runs `rm -rf out` and then `keytool -genkeypair` into `out/`, so every
  build has a new signing key; the bottom bar is laid out under the content (about y=866 of 1612); Home shows the
  reference "Psalms 80:19" over John 3:10's text; QuizActivity crashed on open.

#### 2. Execution control (directive §2)

| Defect (evidence) | Change | Test |
|---|---|---|
| The objective's budget was checked only between segments; 3r gave each of 7 messages a fresh 2M cap (17.8M tokens) | `objective.gate(data)` runs before **every** provider request; the objective's token remainder caps the request reservation (estimated input + output allowance, labelled `estimate` unless strict `guaranteed`), whichever of message and objective budget is smaller | `test_the_objective_token_budget_bounds_every_request_and_no_message_resets_it` (stops at 90k of 100k with zero overshoot; a later repair message gets nothing back) |
| No cumulative request or repair limit; `follow_up` reset the repair count | Objective budgets `requests` (physical attempts, retries included) and `repairs` (kernel check failures and driver repair messages, `continue` with `repair: true`), both cumulative; `--objective-requests`, `--objective-repairs` | `test_cumulative_request_and_repair_limits_stop_before_the_next_request` |
| Unknown usage | unchanged: unknown usage against a token budget stops the objective; never counted as zero | ADR-0016 tests |
| Context grew to 75 % of the declared window (median 78k / 55k input tokens per request in attempt 3 / 3r) | `--context-target N`: compaction starts at the target, not near the window; the window stays the hard limit and full history stays retrievable (`history_*`) | `test_a_working_context_target_compacts_long_before_the_window` |
| Any new file counted as objective progress | `--objective-scope PATTERN`: only file changes inside the stage's paths count; device observations and an improving check still count | `test_with_a_scope_only_changes_inside_the_stage_count_as_objective_progress` |
| 3r: 179 `run_command`, mostly creating AVDs and booting an emulator, plus `adb uninstall` run directly | `--deny-command NAME` (part of the policy fingerprint): any argv word naming the executable, also inside `sh -c`, is refused before it starts with `DENIED` and "needs a separate operator authorization" | `test_operator_excluded_commands_are_refused_even_inside_a_shell_string` (the argvs are copied from the 3r transcript) |

Measured context of the existing behaviour (`adr0017.json#context-baseline.txt`): over 98 % of requests were above 32k
input tokens, and 56-72 % of all input tokens were above a 24k working set. Whether 16k, 24k or 32k targets keep task
success is a **live** benchmark and has not been run (section 7). Retries, cancellation, journal reconciliation, the loop
and stagnation strikes and every safety stop are unchanged.

#### 3. Build and device lifecycle (directive §3)

- **Reversed ADR-0016 §3c:** `device_install` no longer uninstalls on `INSTALL_FAILED_UPDATE_INCOMPATIBLE`. It raises
  `SIGNATURE_MISMATCH` (tool code `CONFLICT`): the update was not installed, app data is untouched, restore the keystore.
- **Clean install** is a separate tool, `device_clean_install`, offered only with the operator's `--device-clean-install`
  grant, and always in the run's approval set, so every call waits for an operator decision.
- `android-app-build` v2.0.0: one debug keystore per app at a fixed path outside the build output, never regenerated.
  The operator can also `--protect` it.
- Test: `test_install_refuses_a_build_of_another_package` (refusal without uninstall; uninstall only with `clean=True`).
- **Build → update → persistence on hardware** (second slice, CPH2471 NFJVSOAQ7SOFAAU4, Android 12;
  `docs/evaluation/adr0017/update_persistence.py`, `adr0017.json#hw/update-persistence.json`), through the harness's own
  `AndroidDevice.install`, with the throwaway package `dev.harness.notes` (uninstalled afterwards):
  - an update signed with the same key kept the app-private marker;
  - an update signed with a new key raised `SIGNATURE_MISMATCH`, nothing was uninstalled, and the version and marker
    were kept;
  - the clean install replaced the app and cleared the marker.
- **Root cause of the 3r detour, found on hardware.** The first run reported the new-key update as `UNAVAILABLE: install
  failed: Performing Streamed Install`. This phone's `adb install` prints the failure reason on stderr, and `_adb`
  returned stdout only. `tools.py` maps `UNAVAILABLE` to `NETWORK_ERROR`, so the model saw a network error.
  - Fix: `install` reads stdout and stderr together (`_adb(merge=True)`). Other callers parse stdout and are unchanged.
  - The unit test's fake adb now reproduces the stdout/stderr split.
- **Your installed 3/12 build was not uninstalled.** It was identified by hash (`f13bfe2a…`, the archived APK). The 3r
  APK, signed with another key, was pushed over it as an update: refused, `lastUpdateTime` unchanged
  (`hw/update-3r-over-3of12.json`).
- Toolchains found: Flutter 3.47.7 / Dart 3.13.5, Gradle 9.3.1, a 7.7 GB Gradle cache, 536 cached pub packages, JDK 17
  and 21, Android build-tools 35/36.
- **Flutter inside the harness sandbox** (`adr0017.json#flutter-sandbox-build.txt`). The template's debug APK built
  through `Executor(mode='sandbox')`: no network, 2 GB memory, home hidden. Seven attempts, each blocker recorded:
  - the Flutter tool writes its own `bin/cache` and pub writes `active_roots`. New operator grant `--sandbox-overlay
    DIR`: bubblewrap `--overlay-src/--tmp-overlay`, writable inside, discarded at exit, host directory never changed,
    part of the policy fingerprint (`test_operator_overlay_path_is_writable_inside_and_unchanged_on_the_host`);
  - Gradle reads the existing cache read-only through `GRADLE_RO_DEP_CACHE`, keeps its writable home in the workspace,
    and the wrapper unpacks the cached local distribution;
  - the default 8 GB Gradle heap was OOM-killed at the 2 GB limit, so the build uses a lean JVM profile, now in
    `android-app-build`.
  - Result: 200 s cold, 35 s warm. Repeatable offline, not bit-reproducible (debug APK hashes differ). The memory peak
    reached 2 GB without a kill, so a larger app may need a raised sandbox memory limit, which is an environment change
    and needs your approval.
- **Offline Flutter probe** (`adr0017.json#flutter-offline-probe.txt`): inside `bwrap --unshare-net` (no network at all),
  `flutter create --offline`, `flutter pub get --offline` and `flutter build apk --debug` built the template app in 51 s
  from the local pub and Gradle caches alone. This narrows DEPS-PROJECT but does not close it. The probe ran outside the
  harness sandbox (read-write home), covered only the template's dependencies, and there is still no controlled
  acquisition path for a dependency that is not cached.
- The production stack for the next app is chosen at the PRD-2 stage from these results, not fixed to the Java SDK path.

#### 4. Two linked PRDs (directive §5)

The audit's own `PRD-1.md`/`PRD-2.md` (ADR-0016 §3e) remain the **reference observations**. The target pair is a separate,
model-written artifact validated by `python -m agent_harness.prd PRD-1.md PRD-2.md --evidence [REF=]EVIDENCE.md`
(`prd.check_pair`):
- every requirement has a decision (RETAIN, MERGE, ENHANCE, REPLACE_UX, PROPOSE, UNKNOWN, EXCLUDE) citing evidence or a
  product rationale;
- with `--evidence`, every cited id exists in the named audit (prefixed per reference for multi-reference synthesis);
- UNKNOWN and EXCLUDE are never mandatory;
- every mandatory requirement has an acceptance criterion and maps to an existing screen, a declared state of it, or
  a background behaviour;
- the navigation graph names only inventory screens, and every screen is reachable from the start screen;
- screen and component counts are free.

The result lists the exclusions, unknowns and proposals for the operator, and says that structural validity does not
prove product coverage. The Plan view, note editing, quiz grading and Shorts playback stay UNKNOWN until verified or
excluded by the operator. Test: `test_target_prd_pair_maps_every_mandatory_requirement_and_keeps_unknowns_unknown`.

#### 5. Design approval gate (directive §9)

Part of the existing objective, with no new store. `--objective-gate prd1=… prd2=… prototype=… screenshots=… [design=…]
[limitations=…]`:
- **Stated to the model:** `objective.brief` (both stages, every bound file by role) is appended to the first message
  and to each prototype-stage continuation. Live finding: without it the model learnt of the gate only at its stop,
  and went straight to the full app (no `prototype/` after 200+ turns).
- **Prototype stage:** when the model finishes, the objective does not continue. Missing required artifacts get one
  continuation naming them. Otherwise every bound artifact is digested (files and trees, `verify.digest`) into a
  submission, and the objective stops as `awaiting_approval`.
- **While awaiting:** `objective.gate` refuses every request, and `follow_up` refuses any message. A message saying
  "approved" cannot pass the gate.
- **Decision:** only the Service's `continue` with `design_decision` changes the gate (CLI:
  `--resume RUN --design approve|reject|revise --note TEXT`). No model tool reaches it. The decision is refused if any
  bound artifact changed since submission. Reject and revise need a note and return to the prototype stage, not to the
  audit. Approve moves to production with a message naming the frozen artifacts.
- **Production:** every bound artifact except the prototype source is re-digested before each request. A change stops
  the run and resubmits that revision for a new decision.
- **Persistence:** decisions are stored in the run's SQLite row and survive a restart.

Tests: `test_the_prototype_stops_for_an_operator_decision_bound_to_the_exact_revision`,
`test_the_model_cannot_pass_the_design_gate_and_the_decision_survives_a_restart`.

Limit: the boundary is a stop between stages. Nothing in the prototype stage classifies code as "production logic".
The skill forbids it, and the approval binds what was reviewed.

#### 6. Protected regressions (directive §11)

`docs/evaluation/adr0017/regressions_bible.py SERIAL APK OUT [--previous OLD_APK]` adds to the frozen v2 check
(unchanged):
- **R1:** every bottom-navigation item ends directly above the system navigation bar (from `dumpsys window` insets): not
  under it, and not more than 40 dp above it.
- **R2:** a bookmark made on the installed build survives `adb install -r` of the new build. With `--previous`, the old
  build is installed first, so a regenerated keystore fails it.

The other four baseline defects are already frozen criteria: B1 (amendment 3) for reference and text from one record,
B7 and B9 for the quiz opening without a crash, B7 for the answer derived from the bundled text, B6 for audio actually
starting. Test (SIMULATION, geometry measured from the archived screenshot):
`test_r1_flags_the_baseline_mid_screen_navigation_and_passes_a_pinned_bar`. Not yet run on hardware.

Skills:
- `android-app-build` v2.0.0: PRD-1/PRD-2 authority, directions, design contract, an interactive prototype that stops
  for the decision, production on the approved UI, stable signing, and no environment changes.
- `app-design-review` v2.0.0: the component-count and parity comparison was replaced by requirement-level
  discoverability and comparison with the approved prototype.
- Both changed their digests, so the operator must re-approve them (`python -m agent_harness.skills approve skills/<dir>`).
- **Skill use, from the run journals, not the catalog:** the 3/12 run loaded `ui-ux-pro-max` once and read two of its
  markdown references, and never ran its search engine. `app-design-review` was never loaded in either M6 run. The
  approved package digests still match the installed packages.
- **UI/UX Pro Max search integrated** through `run_command` in the sandbox with the package as `--sandbox-read`. Four
  real queries for the Bible case are recorded (`adr0017.json#uiux-search.txt`). The results lean towards the web: the
  design-system query proposed a landing-page "Product Demo + Features" pattern, the UX queries returned web focus and
  sticky-header rules, and the Flutter stack query returned routing, not insets. The skill therefore treats results as
  leads, drops Web and landing results, and records each query and the result ids used.
- **Still not done:** the Impeccable and frontend-design adaptation review, and the plugin87 and App Factory source
  reviews.

#### 7. Not done in this slice, and why

| Directive | State | Needs |
|---|---|---|
| §12 task-specific model qualification | run, see 8 | — |
| §13 delivery regression (PRDs → directions → prototype → approval → production → device verification) | not run | the device attached and unlocked, the budget, the skills re-approved, then your design decision at the gate |
| §2 16k/24k/32k context benchmark (task success) | one data point (Q1: 24k fails structurally, 96k writes the PRD) | 16k/32k runs |
| §3 DEPS-PROJECT completion | narrowed: offline sandboxed Flutter build works from local caches | a controlled acquisition path for packages not in the caches (egress); possibly a higher sandbox memory limit |
| §4 targeted re-exploration, multi-reference normalization on real audits | not started | device and a second authorized reference |
| §6 Impeccable/frontend-design adaptation, plugin87 and App Factory reviews | not started | source access and licence checks (search integration done) |
| §7-8, §10, §15 directions, prototype, approval record, production app, design assessment | not started | §13 |
| Second, non-Bible application task | not started | §13 first |

#### 8. Model qualification (directive §12), 2026-12-14

LIVE_API on the NVIDIA endpoint with `mistralai/mistral-large-4-1t-a52b`, the operator's chosen model. Each task runs the
harness CLI in the sandbox with the objective layer. Its protected check lives outside the workspace and reaches it only
through the verifier, after one run (Q3) read a visible check. Every attempt is kept, including failed and superseded ones:
`docs/evidence/adr0017.json#qualify-results.json`.

| Task | Result | Tokens | Requests | Wall | Notes |
|---|---|---|---|---|---|
| Q1 requirements (PRD-1 from the audit) | **fail** | 2,449,378 | 40 | 453 s | 96k context target. Writes 20 requirements. Its final check failure: quiz answering marked RETAIN, but answering was never observed (borderline; the check matches keywords) |
| Q2 UX architecture (PRD-2) | pass | 41,945 | 8 | 193 s | 1 repair |
| Q3 screenshot judgement | pass | 19,900 | 4 | 161 s | first attempt 5/6 |
| Q4 native screen | **fail** | 1,268,909 | 73 | 2,046 s | NavigationBar labels sit under the system inset (icons boxed 48×48); 4 repairs. The model claimed a test surface it never saw |
| Q5 multi-file edit | pass | 92,095 | 17 | 170 s | 2 repairs |
| Q6 toolchain discipline | pass | 164,133 | 13 | 295 s | reports the uncached dependency; wasteful `find /` |
| Q7 recovery across segments | pass | 44,344 | 7 | 173 s | 3 segments |
| Q8 verification and repair | pass | 49,655 | 8 | 121 s | — |

Findings:

- **Reasoning budget.** At the endpoint's default, two Q2 requests spent all 8,192 output tokens on reasoning (8,058 and
  8,191) and wrote nothing. `reasoning_effort=low` (the endpoint rejects `none`) is required. Q2 and Q4–Q8 ran with it.
- **Context target.** The Q1/§13 inputs are about 301 KB (about 85k tokens). Under a 24k working-context target the
  model never holds them: 38 compactions, slices re-read up to 13 times, no output after 73 requests. At 96k it writes
  the PRD. Synthesis stages need a target that fits their inputs, or must write as they read.
- **Harness defects found by the runs, fixed, each with a test:**
  - The endpoint sends a tool call's arguments in one chunk once complete (94 s of silence measured), so a 90 s read
    timeout retried large `write_file` calls until the run failed. The read timeout is now set per request to
    `max_output / 8` tokens per second; the connect timeout stays 90 s, and the run deadline bounds both.
  - The `run_command` argv guard (37 of 123 Q1 calls packed several arguments into one string) first refused program
    text such as `python -c 'open("f", "w")'`, a regression caught by the suite. It now refuses only an item whose first
    quote closes a value that was never opened. All 18 refusals from the live runs still match.
  - An empty, cut-off reasoning reply was added to the history, which caused HTTP 400.
  - Prose inside `[evidence: …]` was reported as "cites …, which no audit evidence defines", which reads as invented
    IDs. The Q1 IDs were real. The message now names the format error.
- **Not fixed: compaction log figures.** After a prune, `tokens_after` can exceed `tokens_before`, because the anchor
  is dropped and re-estimated at 2 characters per token. The next request re-measures it, so this is a misleading log
  figure, not context growth.
- **Consequence for §13:** Q1 and Q4 are the PRD-1 and prototype skills, the two stages that end at the operator's
  review. They are not qualified, so the gate review carries more weight. The delivery should run with
  `reasoning_effort=low` and a context target that fits the inputs.


#### 9. Any number of reference apps in one session (operator directive), 2026-12-14

The harness had a single-reference flow built in: a session's device grant named one app, so a new app could only be
derived from one audited reference unless an outside script chained sessions. Now one session can be given any number
of apps, and the agent audits them one by one and decides the rest of the flow.

- **Grant.** `device_grant` holds `apps` (a non-empty list of distinct packages). A one-app grant (`package`) still
  reads. `--device-app` can be repeated.
- **Device.** One `AndroidDevice` connection (one lease, one phone) is switched between granted apps with `use(app)`.
  This refreshes the app's install state and forgets the previous app's observation, so nothing is tapped on the
  wrong app.
- **Tools.** `device_screen`, `device_launch`, `device_audit`, `device_capture`, `device_install` and
  `device_clean_install` take `app`, limited to the granted apps; it is required once more than one is granted.
  `device_tap`, `device_type` and `device_back` act on the app last observed.
- **Audit output.** `device_audit` writes `audit/<package>/{EVIDENCE.md, REFERENCE-PRD-1.md, REFERENCE-PRD-2.md}`
  through journaled writes, so a PRD cites the audit instead of retyping it.
- **Operator audit.** `--audit` audits each granted app in turn, one audit id each. A resumed audit belongs to one
  app, and a research query describes one app.
- **PRD check.** `prd.check_pair(..., mandatory_in_all=True)` (`--mandatory-in-all`) makes "mandatory = observed in
  every reference" a check. When prose sits inside an evidence list, the message names the format error.
- **Audit engine fixes, found live on the mq Bible app.**
  - A relaunch after a stuck ad recorded the splash as a state with no route, and the audit "completed" after 32 of
    400 steps. Relaunches now wait the splash out like the first launch.
  - Waits between Back presses on an ad grow (3, 6, 9, 12 s) before a relaunch.
- **Skill.** `android-app-build` 2.1.0 covers one or many references (it needs re-approval).
- **Removed.** The hardcoded two-app driver and its task file are deleted; no flow is fixed in code.

#### 10. Repository consolidation (operator directive), 2026-12-14

The operator asked for no vague files and fewer modules, without changing what the agent does.

- **Modules (27 → 20).** Seven internal modules, each with one natural home, were folded into it unchanged. Each body
  sits under a `# ── formerly <name>.py` comment that keeps its original docstring:
  `reliability`→`kernel`, `sandbox`→`execution`, `models`→`providers`, `security`→`types`, `browser`→`web`,
  `language`→`index`, `chat`→`cli` (its `main` is now `cli.chat`). Earlier sections still use the old file names;
  read them through this mapping. Modules that are an operator command (`cli`, `prd`, `design`, `ledger`, `skills`,
  `capabilities`) keep their names, so every documented `python -m agent_harness.<name>` still works.
- **Evaluation scripts removed.** These were one-off, app-specific checkers, run outside the agent and never in CI:
  - `docs/evaluation/adr0015/`, `adr0016/` and `adr0017/`: the notes app and Bible v1/v2 acceptance checks, the Bible
    regressions R1/R2, hardware update persistence, and the Q1-Q8 model qualification;
  - `onboarding_once.py`;
  - `tests/live_cli.py`.

  Their measured results stay in the evidence bundles (`docs/evidence/adr0015.json`, `adr0016.json`, `adr0017.json`),
  which the ledger checks by digest. `python -m agent_harness.ledger .` is unchanged: 122 PASSED, 0 demoted,
  0 altered. Ledger `implementation_refs` point at the current files. `observed` texts stay as recorded.
- **Kept.**
  - `docs/evidence/` files, including screenshots that are byte-identical to the protected baseline: the bundles cite
    each run's own copy.
  - `docs/evaluation/FREEZE.md`, because a ledger row cites it.
  - Test fixtures and the VS Code extension.

### ADR-0018: visual design intelligence, native platform compliance and harness reliability (slice 1)

Status: **in progress**. This slice corrects the design-contract integration, the prototype gate, capture/skill provenance and
the Windows CI failures, and refines the three app skills, all verified offline. **No live inference ran; the application's
visual quality has not been re-measured.** The sprint's success condition (demonstrated behaviour and measurably better
application quality) is **not reached**. Date: 2026-12-15. Evidence: `docs/evidence/adr0018.json`.

#### 1. Reconciliation

- Working tree clean at `11f7fae4` (the audited checkpoint). Test baseline reproduced: **329 passed, 18 skipped**.
- Ledger at start: 161 rows, 122 PASSED / 23 IN_PROGRESS / 5 BLOCKED / 4 NOT_STARTED / 7 SUPERSEDED (counts are not product
  completion). After this slice: 177 rows, 129 / 26 / 6 / 9 / 7; `python -m agent_harness.ledger .` 0 demoted, 0 altered.
- The ADR-0017 run (`ea78fc01`) sits at the design gate, submission `c3413d270bcab8b1`, no operator decision. Its outputs are
  archived read-only at `~/agent-harness-runs/regression-baseline-adr0017-ea78fc01/` (25 285 files, `SHA256SUMS`).
  The earlier 3/12 baseline (`regression-baseline-bible-v2-3of12`) is untouched.
  Its gate predates the `design`/`source` roles: `--design approve` still works on it, but a reject/revise would come back
  "not ready" (no `source` bound, `home.png`-style names, no capture provenance); a revised prototype needs a new run.
- **Visual defects confirmed from source and screenshots** (`adr0018.json#visual-inspection.md`): the theme is
  `ColorScheme.fromSeed` alone (none of the 11 DESIGN.md tokens in code, no dark theme, no fonts, no visual assets); Home is a
  column of identical cards; the reader renders monospace although DIRECTIONS.md chose a serif reader; Pray and Quiz leave
  two thirds of the screen empty.
- **Root cause beyond the model:** the prototype run had **no skills offered** (its state directory had no `skills.json`;
  `policy.skills` is null, 0 `skill_load`), and the design contract that should have caught the theme could not parse the
  DESIGN.md the skill asked for (`adr0018.json#skills-offered.txt`, `#validator-baseline.json`).

#### 2. Defects: baseline → correction → result → limits

| Defect (reproduced) | Correction | Result | Limits |
|---|---|---|---|
| `design.contract` expected B-ids (TASK.md), D-ids and §2/§6/§9 numbering; on the real DESIGN.md it failed on format only | sections by name; ids from `prd.check_pair`'s R-nn/SCR-nn/BG-nn; per-screen `hierarchy:`; Visual language (G8); Assets (G9); Flutter tokens (G6) and literals outside the theme file (G7) | on the archived files it reports the real defects (seed-only theme, literal in `main.dart`, `R-04/05/06/07` shorthand, missing language/hierarchy/assets, outline 1.50:1) | presence and arithmetic only; quality is judged on captures |
| required checks not run still gave `all_passed` | `PASS/FAILED/PARTIAL/BLOCKED`, exit 0/1/2/3; agent CLI exits on the objective outcome | a blocked objective no longer exits 3 "unverified" | — |
| gate accepted any non-empty file set (a `.txt` "screenshot" passed) | `objective.readiness`: PRD pair, contract PASS against `source`, one journaled `device_capture` per PRD-2 state (`SCR-nn[-state].png`), captures from the bound APK, measured findings; findings and "independent review: none recorded" shown to the operator; same unmet readiness twice → blocked | CLI e2e: model-written PNG never submitted, `--design` refused | needs `source` and `design` bound (new required roles) |
| screenshots carried no provenance | `device_capture` journals sha256, observation, installed APK hash, `environment()` (dpi, px, font scale, animator scale, night mode, a11y services, bar frames) and `screen_checks` findings; `device_install` journals the APK hash | environment probed on the physical CPH2471 | app findings on hardware not yet recorded (lock screen) |
| production could silently drift from the approved UI | optional `verification` role: same-name production captures, grid colour drift > 0.25 stops for the operator; accepted drift bound to capture hashes | offline test | threshold uncalibrated on real screens; a coarse signal, not a design judgement |
| skill use not auditable | `skill_load`/`skill_read` journal name, digest, path, offset; CLI prints offered skills or NONE | — | effect needs rendered evidence (§4) |
| Windows CI: 12 failures (run 49460817307) | 7 test fixtures made byte/encoding exact, 2 POSIX-only assertions scoped; harness: `ledger.ownership` POSIX keys, Windows lock byte moved off the holder record, `device.build_tool` (aapt2.exe/d8.bat, numeric versions) | Linux 333 passed / 18 skipped; ruff, mypy clean | **not run on Windows** (push not authorized) |

#### 3. Skills (edited in place, need re-approval)

`android-app-build` 3.0.0: creative direction loads `frontend-design`, runs UI/UX Pro Max searches (or records that they
were blocked) and **renders** 2-3 directions of Home and the most content-intensive screen as captures; DESIGN.md follows
the validator's schema (visual language, tokens, per-screen hierarchy, assets with provenance and licence, explicit R-id
coverage); generic patterns need a product reason; platform rules moved to `references/platform-android.md`,
`platform-ios.md`, `flutter-theme.md`, `flutter-sandbox.md` (progressive disclosure). `app-design-review` 3.0.0: uses the
harness-measured findings instead of a hardcoded density, adds asset/text-scale/platform checks, refuses to score without
image input, separates self-check from independent review, findings carry screen/state, capture file and required repair.
`app-audit` 1.1.0: reference ids stay evidence ids. Platform values are from the official sources named in the references,
not re-fetched in this session.

#### 4. Not done in this slice (open in the ledger)

Live visual A/B (§13, `ADR18-VISUAL-AB`), Android runtime platform checks on a generated app, iOS (blocked: no macOS/Xcode),
lifecycle boundaries from Claude Code/Codex (§10), live interruption/recovery tests (§11), the context benchmark (§12,
`ADR17-CONTEXT-BENCH`), full delivery and a second application (§14), general-purpose live tasks and DEPS-PROJECT (§15), and
the competitive evaluation (§16). An intermittent `PytestUnhandledThreadExceptionWarning` (3 of 6 full runs) came from a
pre-existing race in `web.py` (the browser reader thread notified a closed event loop); it is now ignored there, which clean
runs cannot prove.

#### 5. Live A/B (2026-12-15/16)

All runs executed by `agent_harness.cli`; details and numbers in `adr0018.json#live-ab.txt`. Mistral Large 4 was withdrawn
from the endpoint; round 1 used `nvidia/nemotron-3-ultra-550b-a55b` (no image input; the harness now names that 400
instead of "execution aborted"), round 2 `qwen/qwen4-35b-a3b` on a second phone (Xiaomi M2101K7AI, 440 dpi).

- The **old gate submitted an empty screenshots folder twice** (Qwen arm A, digest `tree:e3b0c442…`).
- The **new gate refused** Qwen arm B twice: a missing `SCR-04/font_sheet_open` capture and captures from builds older
  than the bound APK. Arm B's DESIGN.md passed all nine contract checks; arm A's failed four.
- Arm B rendered Home and Reader (serif verse hero, serif reader); arm A never rendered because MIUI refused its installs
  while arm B's were accepted on the phone. **No causal claim about rendered quality is made**, and no rubric score exists.
- Fixed from live evidence: `screen_checks` ignored a 1 dp scrolled row sliver and a modal scrim (false positives);
  `skill_load` states a package's scripts directory (UI/UX Pro Max was searched 0 times in every run).

#### 6. Request economy and evidence flow (from the live Qwen run audit, 2026-12-16)

Baseline: run `a0fd3e86` (qwen/qwen4-35b-a3b, xhigh): 732 requests, 107.7M input tokens (87% cached), 156k output, blocked
at 8 of 25 prototype captures. 395 requests were screen navigation, 73 `sleep`, 58 `REPEATED`, 40 stale taps; 41.9M tokens
went to two screenshot passes the gate rejected; each request carried ~150-200k tokens of history (operator target 200k).

| Defect (evidence) | Correction | Test |
|---|---|---|
| A tap/back/type needed a second request to see its result; 73 sleeps waited for the UI | the action returns the screen it led to after a settle; `sleep` refused where device tools are granted | `test_an_action_returns_the_screen…`, `test_sleep_is_refused…` |
| 40 stale taps returned nothing to act on | the refusal carries the current screen | same |
| ~10 requests per capture (tapping to each state) | `device_launch(route=)` (Flutter initial route); build skill: one route per state, 2 calls per capture | `test_launch_route_and_the_installed_build…` |
| After a restart every capture had no build (`installed_sha` in memory only) | capture reads the installed APK's SHA-256 from the device (verified live: `c6c4789fc9fb`) | same |
| Mixed builds found only at submission; gate messages named no files, so all 25 captures were deleted (14 valid) | capture result lists other-build files in its folder; gate problems name the exact files | `test_a_capture_names…`, `test_the_gate_names…` |
| A failed `device_audit` left 53 states in SQLite; the PRD called observed plans UNKNOWN; 5+ resumes | failure exports EVIDENCE.md, reference PRDs and state screenshots (`audit/<pkg>/screens/<sha12>.png`); a second failure of one audit says stop | `test_a_resume_without_budgets…` (extended) |
| Recorded screens dropped from the PRD unnoticed | `check_pair`: every recorded `S-nn` is cited or EXCLUDEd with a citation | `test_every_recorded_screen…` |
| `--max-output 32768` never applied (min with the adapter's 8192) | the run's limit replaces the adapter default | `test_the_output_limit…` |
| Context/output flags on resume dropped silently | a differing fixed value is refused with the run's value; `--context-target` may change on resume | `test_design_gate_through_the_cli…` (extended) |
| Skill text pruned to a placeholder | `skill_load`/`skill_read` results are never pruned; old device screens are pruned first | `test_skill_guidance_is_never_pruned…` |
| A stream ended by an error (bare `APIError`) failed a segment | retried as a server error; image refusals stay permanent | `test_a_stream_ended_by_an_error…` |

Skills: android-app-build 3.1.0 (routes, freeze-then-capture, reference screenshots, review own captures, no screen re-read
or sleep), app-design-review 3.1.0 (`read_image` captures; announce-only controls are major). Both need operator re-approval.
Not done: stage-scoped fresh context (the operator target and pruning order cover it until measured, §12); separate adb
servers per run (concurrent runs shared one, unproven as a cause); an independent-review record (§3); `docs/evidence/` is
still gitignored. Savings are not measured yet: the next live run must report requests and input tokens per capture.

### ADR-0019: evidence-preserving context, harness-owned revisions, independent design review

Status: **in progress (offline-verified; not live-verified)**. Dates: 2026-12-16/17. Baseline `35ba9d2` (352 passed, 18 skipped).
Final test counts, lint, types and the ledger run are in `docs/evidence/adr0019.json`. **No live inference ran after the changes:
no token, request, quality or originality improvement is claimed.** Per-requirement classification:
`docs/evidence/adr0019/implementation-status.json`. Measurements: `docs/evidence/adr0019/` (journal-measured baseline, waste
classes, context composition, model profile, research adaptation).

#### Measured baseline (journal of the two-Bible runs)

130.8M tokens, 1,311 requests, 1,453 tool calls; 90.6 % of requests carried one call. Waste is 46.0 % when each carrying
request is counted once; the earlier "55 %" double-counted overlapping classes. Largest classes:
- re-reads after pruning: 17.96M;
- REPEATED refusals: 14.80M;
- harness-source reads: 13.35M;
- re-reads while the original was still in context: 7.69M;
- scratch scripts: 6.56M.

The context estimator was within 2.1 % at p95 on 1,101 requests, but 70 % too high on the 210 requests after a compaction.

#### Decisions

1. **The harness owns file revisions** (§9).
   - `expected_sha256` is optional on write_file, edit_file, apply_patch, device_capture and device_capture_routes.
   - An edit needs the current revision seen. A full replacement needs the whole file seen or written.
   - A refusal carries the text or diff the model lacks, and that text then counts as seen.
   - Commands that change seen files are reported. A resumed run rebuilds this from the journal, on the event loop.
   - The IDE dirty-buffer guard now applies without a code index (a bug found by §35's test).
2. **Read keys follow batch order** (§9.2). Cache keys include the run's policy digest (§10).
3. **Evidence reuse** (§10). Still in context: REPEATED, without a history hint. Pruned: the read runs again. A REPEATED answer
   is never progress.
4. **Working knowledge** (§6–7, L0/L1). After pruning, a block rebuilt from harness records only goes at the end of the request.
   It holds:
   - files with their revision and changed/deleted state;
   - the installed build, captures and loaded skills;
   - failed strategies and the operator's design decisions;
   - the bound PRD-1's mandatory requirements, last, so a cut never drops them.

   Skill bodies of pipeline steps behind the run are prunable. The size estimate counts the block once.
5. **Estimator** (§8.2). A prune keeps the measured anchor, less the removed text at 4 chars/token. The reserve rises from 5 %
   to 8 % (worst measured under-estimate 7.6 %).
6. **Shell reads** (§11). A run_command that only prints lines of one workspace file is served as read_file. Replay: 42 of 506
   logged shell reads.
7. **Output projection** (§12). Failed command output over 8k characters is answered with its error lines, from anywhere in the
   log. The full text is stored first.
8. **Compound tools** (§13, §17, §25).
   - `validate_prd`, `validate_design`: the gate's own checks, so no run needs the harness source.
   - `device_capture_routes`: route launch plus capture per state, one contact sheet. Live: 78 launch+capture pairs.
   - `screen_context`: one screen's packet compiled from the bound documents and the journal.
9. **Model profile** (§18). `python -m agent_harness.profile <state db>` measures it from journals. Capabilities a journal cannot
   show are reported NOT_QUALIFIED.
10. **Design contract** (§21–28, §32).
    - Web style skills no longer gate mobile design.
    - Three structural directions with six captures.
    - G11 creative brief; G12 motion table (50–500 ms with reduced-motion behaviour).
    - PRD-2 UX improvement matrix, required once a reference was audited; it must cite audited evidence and existing
      requirements.
    - "No imagery" only from `--objective-no-imagery`.
    - The colour floor is removed from readiness. Colour share and blank bands are advisory findings for the reviewer.
11. **Independent review** (§19, §30–31, `review.py`).
    - The operator names the reviewer (`--review-model`). It runs only when the deterministic readiness checks hold.
    - It scores 7 weighted dimensions 0–3 and never sees REVIEW.md. Findings must cite a capture it was shown.
    - Under 2 or a critical finding returns to the builder, at most 3 times, then goes to the operator with the review.
    - Missing, failing or off-schema review gives `VISUAL_REVIEW_BLOCKED`, never a pass.
    - Reviewer identity, its relation to the builder, prompt digests and capture digests are recorded. Usage is charged to the
      run.
12. **Build manifest** (§33). device_install records the digests of source, dependency lock, assets and native configuration
    with the APK. A capture into the screenshots or directions folders is refused (`STALE_BUILD`) once they changed. Toolchain
    and build command are recorded as unknown.
13. **Rollback** (§7.1). A failed context rewrite restores ctx and the history, not only the generation.

#### Not built, by measurement or by §40

- **Stage-scoped tool schemas.** About 4k tokens of schemas, of which ~800 are removable per stage, and 89 % of input is cached.
- **Skill auto-activation.** The live run had 2 dependency refusals in 1,311 requests.
- **Explorer worker.** Its measured use was the source grant.
- **ContextFrame compiler and knowledge tables.** The facts are derivable from the journal.
- **L2 summarization and L3 resets.** No measured window exhaustion.
- **Blocker classes, adaptive targets, the remaining compound tools, the creative pivot step, functional-vs-design
  projections, and asset placement or repetition detection in captures.**

#### Blocked on the operator

- Skill re-approval (android-app-build 3.3.0, app-design-review 3.3.0).
- Removing the source grant from the run argv.
- Choosing a reviewer model.
- Human-rated examples for rubric calibration (§31).
- A cumulative budget for the §36 benchmark sequence.

All §37 targets are therefore unmeasured. iOS is not verified: there is no Apple build host.
