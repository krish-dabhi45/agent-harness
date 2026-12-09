# ADR-0008: Capability registry and dependency provisioning

- Status: accepted (maintainer directive "Proceed to Phase 3", 2026-12-09). Implemented and verified offline on Linux x86_64 (trusted-local and sandbox backends). No external registry has been authorized or contacted.
- Code: `src/agent_harness/capabilities.py` (extended in place; v0.2 catalogs still load), `tools.py` (`run_capability`, `run_command` recovery, journal hook, reconcile), `execution.py` (`derive`, `verified`, exact exec-failure detection, `lock_exclusive` moved here), `state.py` (schema v4 `provisioning` table), `types.py` (error codes), `kernel.py` (recovery reads the provisioning journal), `ide.py` (resolver also for `sandbox`).
- Tests: `tests/test_dependencies.py` (30). Benchmark: `benchmarks/dependencies.py`. Operator guide: `docs/dependencies.md`.

## Decisions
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

## Measured (Linux x86_64, local artifacts, `docs/evidence/phase3/bench-dependencies.json`)
| Mechanism / backend | Cold provision + run | Install stage | Warm resolve p50 / p95 | Cached run p50 | Cache entry / artifacts |
|---|---|---|---|---|---|
| wheel, trusted-local | 3,050 ms | 2,995 ms | 2.67 / 3.43 ms | 26.8 ms | 27,381 / 3,620 B |
| wheel, sandbox | 3,214 ms | 3,110 ms | 2.54 / 2.86 ms | 54.1 ms | 27,315 / 3,620 B |
| npm (2 packages), trusted-local | 370 ms | 315 ms | 2.26 / 2.57 ms | 26.4 ms | 2,154 / 557 B |
| npm, sandbox | 578 ms | 457 ms | 1.15 / 1.60 ms | 54.8 ms | 2,142 / 557 B |
| archive, trusted-local | 3.3 ms | 0.7 ms | 0.51 / 0.74 ms | 1.3 ms | 447 / 152 B |
| archive, sandbox | 64 ms | 0.8 ms | 0.65 / 0.87 ms | 29.0 ms | 435 / 152 B |

Wheel installs are dominated by two pip process starts (install, check). Warm resolution includes full re-hashing of the cache entry. Crop task (MOCK model): with recovery, 0 dependency failures were shown to the model; without the resolver, 1 was (each costs a real model at least one more call, which was not measured with a live model).

## Not implemented / gaps
- Real PyPI or npm registry use: needs operator authorization of the external sources.
- npm provenance (Sigstore) attestations; PEP 740 for indexes other than ones serving PEP 691 JSON with `provenance`.
- System packages (apt), Rust/Cargo and C/C++ build dependencies; install plans for compilers and browsers.
- Target-project dependency installation, which needs untrusted-manifest handling and an egress policy. **Maintainer decision 2026-12-09:** it waits for the Phase 4 egress policy.
- zip archives; a configurable trusted path (fixed system directories; Windows uses PATH).
- macOS and Windows paths are written but not executed. The sandbox is Linux x86_64 only.
- **trusted-local residual risk:** if the harness is SIGKILLed mid-install, the installer subprocess (own session) can outlive it. Its unpublished entry is discarded by the next run, but only after that process exits. In the sandbox, bubblewrap `--die-with-parent` kills it.
