# Threat model (Phase 1 snapshot, 0.3.0.dev0)

Scope: single local Linux user, VS Code extension or CLI, private stdio transport, no listening port. Not a multi-tenant or hostile-code certification. Reviewed against plan section 9; residual risks are listed, not hidden.

## Assets
User workspace files and uncommitted work; secrets in the workspace, environment and home directory; provider API keys; local state (transcripts, journal, index, pre-image blobs); host integrity.

## Trust boundaries
1. Operator (CLI flags / VS Code modal) → Service: only the operator grants modes, backends and budgets. Model output and webview messages are never grants.
2. Service (Python control plane, holds provider keys) → tools → workspace.
3. Service → command backend (`disabled` default; `sandbox` = bubblewrap + seccomp + cgroup scope, verified by self-test and adversarial tests, see ADR-0005; `trusted-local` = host user, NOT isolation; `docker` = unverified).
4. Service → external services: model provider (operator consent), Brave search (opt-in).
5. Untrusted inputs: repository content, tool/command output, web results, model output, images.

## Threats, controls, status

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
| Hostile code via commands | `sandbox` backend (ADR-0005): namespaces, read-only root, hidden home/run/tmp, seccomp, no network, no caps, cgroup memory/tasks limits, scope kill, self-test gate with no fallback | Tested by 14 adversarial tests (`tests/test_sandbox.py`). Residual: shared kernel; workspace mounted directly; protected paths only if pre-existing; no disk quota. `docker` backend still unverified. |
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
