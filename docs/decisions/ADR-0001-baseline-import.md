# ADR-0001: Baseline import, local VCS, reproducible dev environment

- Status: accepted (implementing agent, reversible). Date: 2026-12-09.
- Context: supplied v0.2 tree had no VCS. Plan P0.1 requires a recorded commit/digest.
- Decision: content digest of the unmodified tree `306c81bd06182357b65bd1fa60b667ea4cb16d42fbbbc527a71da79086a587c7` (sha256 over sorted per-file sha256 lines, excluding `.git`/`__pycache__`); local `git init` with one baseline commit `950840c`. No remote, no push. Subsequent changes are left uncommitted for maintainer review (agent commit attempts were denied by the session permission policy).
- Dev environment: `uv venv --python 3.12 .venv` + `uv pip install -e '.[providers,test]'` (Python 3.12.16, the plan's CI minimum; host system Python is 3.14.4).
- Lockfile (`uv lock`) and lint (`ruff`) were attempted and denied by the session permission policy → BLOCKED, maintainer action needed.
- Baseline finding: `test_real_edit_and_verify` failed on this host (stale `.pyc` written into the workspace by the verifier). Fixed in product code (`PYTHONDONTWRITEBYTECODE=1` for command backends), test unchanged.
