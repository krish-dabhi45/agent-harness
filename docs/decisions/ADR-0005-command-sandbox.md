# ADR-0005: Command sandbox = bubblewrap + seccomp-bpf + systemd cgroup scope (decision D02)

- Status: accepted. Maintainer direction (2026-12-09): use the same sandbox approach as Claude Code and comparable agents, specified exactly.
- Implementation: `src/agent_harness/sandbox.py`, `Executor(mode='sandbox')` in `src/agent_harness/execution.py`. Tests: `tests/test_sandbox.py` (14 real adversarial tests). Evidence: `docs/evidence/phase1/probe-sandbox.json`, `pytest.txt`.

## Sources checked (2026-12-09)
- Claude Code sandboxing docs and `anthropics/sandbox-runtime` (Apache-2.0): Linux = bubblewrap with network namespace removal, optional seccomp blocking Unix-socket creation, a second filter blocking namespace/mount syscalls; macOS = Seatbelt. Network leaves only through host-side HTTP/SOCKS proxies with a domain allowlist that starts empty. Writes limited to the working directory and temp; reads allowed broadly ("no built-in credential deny list").
- OpenAI Codex CLI docs: Linux = bubblewrap + seccomp (Landlock legacy); `workspace-write` default with network off; `.git` and agent config read-only inside writable roots; refuses when the policy can't be enforced.
- Gemini CLI: containers on Linux (not followed: heavier, image management).

## Exact policy (Linux x86_64)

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

## Deviations from the references (deliberate)
- Stricter reads than Claude Code: the home directory is hidden (Claude Code reads it by default and has no credential deny list).
- Resource limits (Claude Code/Codex document none).
- Unconditional no-fallback (Claude Code falls back to unsandboxed unless `failIfUnavailable`).
- Plan §9.2 prefers a staged snapshot/worktree over mounting the real workspace. The references mount the real workspace and so do we, per maintainer direction; mitigations: protected paths, action journal marks every command effect `UNKNOWN`, undo covers file-tool edits only.

## Residual risks (known, documented)
- Linux kernel attack surface remains (shared kernel; not a VM). Not suitable for hostile multi-tenant use.
- Protected paths only if they exist at command start and only at the workspace root (nested `.git`, newly created `.git`/hooks are writable). Same limitation as Claude Code on Linux. Code written into the workspace (scripts, git hooks in new repos, build files) can execute later outside the sandbox when the user runs it.
- `/sys`, `/etc`, `/usr`, `/var` readable (information disclosure only; same as references).
- Disk usage in the workspace is bounded only per file (1 GiB) — no quota.
- No network allowlist proxy yet (Phase 4: HTTP/SOCKS proxy outside the sandbox, bridged via a bind-mounted Unix socket, allowlist + resolved-IP denial as in sandbox-runtime). Until then dependency installs inside the sandbox cannot download.
- x86_64 only; aarch64 needs its own syscall table. macOS (Seatbelt) not implemented.
- Requires a systemd user session (`XDG_RUNTIME_DIR`); headless CI without one → sandbox unavailable (refused, not degraded).
