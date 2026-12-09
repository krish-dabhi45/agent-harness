# ADR-0002: CLI and IDE share one Service, policy and workspace lock; read-only default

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
