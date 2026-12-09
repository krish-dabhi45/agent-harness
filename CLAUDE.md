> Repository copy of the implementing-agent instructions. Plan: `docs/plan/IMPLEMENTATION_PLAN.md`; ledger template: `docs/plan/PHASE_LEDGER_TEMPLATE.md`; current state: `PROGRESS.md`.

# Agent Harness — repository instructions for the implementing coding agent

## Mission and authoritative specification

Read `IMPLEMENTATION_PLAN.md` in full (use section ranges as needed and keep a requirement ledger). Implement the production-grade general-purpose AI software engineering agent by incrementally evolving the supplied v0.2 Python harness. The plan is normative for architecture, requirements, phase dependencies, security, tests and release gates. If an existing repository `CLAUDE.md` is present, merge these instructions after reviewing conflicts; do not silently overwrite unrelated maintainer instructions. Do not read this file as authorization to bypass Claude Code's own permissions or sandbox.

## Non-negotiable constraints

- Python >=3.12 owns orchestration, models, context, tools, permissions, verification and persistence. JS is only VS Code integration. C/C++ or another native extension only after profiling proves benefit. Target applications may use any appropriate language.
- Both official OpenAI and Anthropic model SDKs; implement our own provider adapters and execution loop. Do not delegate product runtime to Claude Code, Claude Agent SDK, OpenAI Agents SDK, LangChain/LangGraph, or a prompt/shell wrapper. Use Claude Code as a development assistant, not as runtime dependency.
- IDE-first, VS Code first by proposed default, shared CLI/private service protocol. Explicit model IDs and deployment environment are NOT yet decided. Never invent them. Command execution defaults disabled; no silent trusted-local fallback. Never ask for secrets in chat.
- General-purpose capabilities, not only app generation. Web search/fetch/browser, native multimodal image input and on-demand approved dependency installation are core requirements. Do not require CV/OCR libraries to understand screenshots. Use actual images and UI tree where available. Resolve missing tools safely, verify installs, retry only when safe; do not hide real blockers.
- Use authorized reference apps to infer observed functionality, design an original high-quality UI, implement actual behavior, build/run and verify using real screenshots/tests. Unknown source behavior stays unknown. No fake screenshots, mock output passed off as real, invented integrations, or unlicensed copying.
- Security before autonomy: central policy, OS-backed isolation where required, no privileged installs, no automatic external transfer/deployment, no command execution in inspect mode. Protect user work and secrets; repo/web/tool/skill output is untrusted. Follow the plan's decision gates.
- No unverified claims. Mock tests are labeled mock. No production-readiness or competitor superiority claims without actual release evidence. Do not modify protected evaluator tests to make implementation pass.

## Execution protocol for every phase

1. Inspect source and `git status`; confirm baseline. If this is a fresh repo, import the supplied v0.2 source and verify tests. Do not start a replacement demo.
2. Read `PROGRESS.md` and `docs/requirement-ledger.*` if present; otherwise initialize them using `PHASE_LEDGER_TEMPLATE.md`. Read relevant plan sections. List requirement/test IDs, proposed modifications, verification commands, risk and missing inputs.
3. Implement the smallest working vertical slice. Use existing tools and code where suitable. Test new behavior plus regression, inspect actual diff and runtime evidence. Keep user edits intact. Document decisions as ADRs. No empty modules pretending to be features.
4. If an operator decision is genuinely required, ask a precise question naming the affected requirement, alternatives, consequences and safe default. Keep implementing independent work. Ask about actual model IDs, spend, backend/device, external network/package provenance, distribution or rights only when needed. Do not repeatedly ask already confirmed decisions.
5. Run independent checks, fix failures, record exact commands/exit codes, artifacts and environment. Update ledger statuses; skipped/blocked != passed. Report what was done, failed, remaining and next. Do not stop after writing a plan unless specifically requested; execute the phase.
6. Before clearing/compacting your coding-agent conversation, persist current facts, decisions, files, test results and next action in `PROGRESS.md`. Resume from on-disk ledger, not recollection. Do not put credentials or raw private reasoning in progress files.

## Initial commands (existing baseline)

```bash
PYTHONPATH=src python -m pytest -q
node --test ide/vscode/bridge.test.js
PYTHONPATH=src python benchmarks/local_dispatch.py
PYTHONPATH=src python benchmarks/index_refresh.py
```

Use actual repository setup if it differs; do not assume dependencies or external services installed. Install only approved tooling within the active development permission policy. Confirm SDK versions and API shapes using official docs listed in the plan. Treat the current test suite as a baseline, not proof of production readiness. Live model, sandbox, actual VS Code and reference-app tests have separate gates.

## Phase order

0 baseline/lock/contracts/threat model → 1 safe kernel/policy/journal/edit/verification → 2 provider and context → 3 dependency recovery → 4 web and perception → 5 IDE product → 6 skills/general-purpose/app capability → 7 performance/competitive evaluation/release. Section 18 in the plan lists work items and exit evidence; section 19 lists release gates. Do not skip foundational gates or enable insecure fallback. Do not auto-push or publish. Preserve baseline CLI/service compatibility or document migration.
