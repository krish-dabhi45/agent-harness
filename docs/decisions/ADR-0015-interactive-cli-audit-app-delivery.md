# ADR-0015: interactive CLI, physical-device audit, browser worker, app-delivery run

Status: accepted (implementation); live stages recorded in §7. Date: 2026-12-11. Supersedes nothing.
Evidence: `docs/evidence/adr0015/` (kinds: LIVE_API, LIVE_WEB, MOCK_PROVIDER, DETERMINISTIC, BLOCKED).

## 1. Baseline (reproduced 2026-12-10, before any change)

| Check | ADR-0014 record | Reproduced |
|---|---|---|
| Python suite | 254 passed, 17 live-only skips | **255 passed**, 17 skipped (`baseline-pytest.txt`). The extra test was added late in ADR-0014. |
| Node suite | 4/4 | 4/4 with the project venv's `python` on PATH. The bridge test spawns `python`; bare PATH fails with ENOENT (`baseline-node.txt`). |
| Live NVIDIA qualification | 8/8, 32 requests, 71,899 tokens | historical; not re-run (directive) |
| Rehearsal server | left running | not running at sprint start (process table checked); nothing to stop |

## 2. Operator decisions for this sprint (2026-12-10)

- **Key.** The rotated NVIDIA key goes in `~/.config/agent-harness/nvidia.key` (0600), created by the operator, never shown in chat.
- **Budget.** 131,072 tokens per message (estimate-based reservation accepted) and 3,000,000 total for live work.
- **Phone.** The physical CPH2471 is authorized for the harness-generated app and for a reference audit of the harness fixture app.
- **Skills.** Approve all three packages.
- **A/B 001.** Feasibility app only; no registered trial without blind reviewers.

## 3. Interactive CLI (plan P5, CLI priority)

### Decisions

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

### Verification

`tests/test_interactive_cli.py`: real PTY via `pty.fork`, so Ctrl-C and Ctrl-D go through the line discipline (MOCK_PROVIDER).
- **Main session test** covers request; follow-up with history; approve with effect; deny with no effect; Ctrl-C cancel
  with no sandboxed process left; steering; `/usage`, `/diff`, `/artifacts`; exit, relaunch, `/history`, `/resume`;
  text attachment; `/status`.
- **Ctrl-D mid-task** cancels and exits.
- **Service-level test:** stale approval id, per-call decision coverage, continue refused while pending.

The same session also passes through the installed console script in a fresh virtualenv built from the wheel and the
hash-locked `uv.lock` export (`install/clean-install.txt`).

## 4. Verification trust (Q03)

`--verify-tests` (`verify_tests`) declares the verifier a test suite. A pass then needs recognized results (pytest,
unittest, node:test/TAP, Jest, Dart); exit status 0 with unrecognized output is refused. Plain `--verify` keeps working
and is labelled "exit status only" (a build-only check). Test: a fake "all good" runner.

## 5. Physical-device audit (P4.5, CPH2471, DETERMINISTIC, no model)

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

## 6. Browser worker (P4.3)

`browser.py` drives headless Google Chrome over the DevTools protocol on a pipe (`--remote-debugging-pipe`). It is
standard library only: no WebSocket client, Playwright or bundled browser.
- Every request the page makes is paused (`Fetch`) and checked with `web_fetch`'s `check_url`. Private and metadata
  addresses fail inside Chrome and are listed.
- Top-level navigations honour robots.txt (`urllib.robotparser`).
- Each worker uses a fresh profile, with downloads denied.
- The tools are `browser_open`, `browser_click`, `browser_type` and `browser_screenshot`, offered only with the web
  grant. Screenshots go to the artifact store and to the model as images.

Verified:
- `tests/test_browser.py` (local fixture): JavaScript-rendered text, real click and type, blocked private subresource,
  robots refusal, metadata refusal, process ends on close.
- LIVE_WEB: `https://example.com/` (`browser/`).

Not done: PDF rendering. A TOCTOU gap remains between the egress check's DNS lookup and Chrome's own.

## 7. Live stages

Pending the operator's key file; see the gap ledger. Frozen before any generation: `docs/evaluation/adr0015/FREEZE.md`.
It records:
- the task (`TASK.md`, amended before the freeze to require visible labels: hints are invisible to accessibility tooling on Android 12);
- the protected check (`acceptance.py`, A1–A11 plus objective accessibility checks; dry-run validated on the fixture);
- the settings and budget.

## 8. Other changes

- **K07 calibration.** The unanchored first-request estimate is now chars/2. Recorded ADR-0014 live data: actual/(chars/3)
  1.39–1.43 means chars/3 undercounts; chars/2 gives 0.93–0.95. A replay test checks it covers every recorded text-only
  input. It is a measured margin, not a bound; guaranteed mode still refuses this endpoint.
- **Skills.** Approved into the operator catalog. UI/UX Pro Max's MIT LICENSE (repository root) was added to the
  package, which changed its digest to `tree:c7d15063…`.
- **Not done:**
  - **P0.2-LINT** stays BLOCKED: running ruff was denied again by the session permission policy.
