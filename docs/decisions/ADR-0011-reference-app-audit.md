# ADR-0011: Reference-app audit: Android device backend, autonomous exploration, structured PRD

- Status: accepted for the scope below (maintainer directive "promote P4.5 and the reference-app auditing portion of P6.4", 2026-12-10).
- Scope: Android only. One backend: Maestro `maestro mcp` for screen reads, adb for actions. Exploration, persisted evidence and the PRD. Not in scope: original UI/UX generation, functional-parity builds, project dependency provisioning, browser verification and iOS execution. These remain mandatory later requirements (plan section 18, P4.3, P6.4 design half, P6.5).
- **Verified live** on emulator `sdk_gphone64_x86_64`, Android 15 (AVD `nutri-audit`, booted `-read-only`), with the controlled fixture app `tests/fixtures/android/notes`:
  - device backend comparison;
  - autonomous audits through the harness CLI (`--audit`) and through `run_audit`;
  - PRD validation;
  - the app's own effect log (FixtureGT) as independent ground truth.
- **Verified offline:** 14 tests in `tests/test_device_audit.py`.
  - The normalization tests use hierarchies recorded from the emulator.
  - The explorer fault tests drive a **simulated** notes app written from the fixture's source.
- **Not verified:**
  - model reasoning with a live model;
  - the model-driven baseline arm (both need model keys);
  - a third-party reference app;
  - a physical phone;
  - macOS and Windows hosts.

## Upstream audit (revisions inspected 2026-12-10; all licenses permissive)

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

## Backend measurement and selection

The same emulator, the same fixture screen, the same tap target, and the processes the benchmark itself started (`benchmarks/device_backends.py`, `docs/evidence/phase4-device/backends.json`):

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

## Decisions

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

## Limits (known, not hidden)

- **Occlusion:** elements covered by another view (as the fixture's first build was, under the action bar on Android 15 edge-to-edge) are tapped where they are reported. The tap then lands on the covering view, which the audit records as an event with no visible change.
- **Input values:** the explorer types one test value per field (`Audit <n>`). Valid formats beyond that need the model step or `--audit-input FIELD=TEXT`.
- **Lifecycle naming:** records are named by the field they were typed into, not by a domain noun.
- **Settings persistence:** whether a toggle (Dark mode) persists across visits is not yet stated as a lifecycle line. The ground-truth item L4 measures this gap.
- **Scrolling:** only single swipes on scrollable containers; long lists are not paged to the end.

## Results (2026-12-10, live unless marked)

**Setup:**

- **Device:** emulator `sdk_gphone64_x86_64`, Android 15, 3 GB guest RAM, 2 cores.
- **App:** the notes fixture, with data cleared before each run.
- **Ground truth:** `tests/fixtures/android/notes/ground_truth.json`, written from the fixture source (not from audit output).
- **Independent check:** the fixture's own `FixtureGT` logcat records every effect the audit caused.
- **Evidence:** `docs/evidence/phase4-device/audit-eval.json`.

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

**Through the harness CLI** (`--audit`, `docs/evidence/phase4-device/cli-audit.json`):

- completed in 134 s with a valid PRD;
- 51 steps and 46 interactions;
- 14 states (13 in the evaluation runs: one more variant of a screen);
- 0 model calls.

The PRD from evaluation run 0 is `docs/evidence/phase4-device/PRD-notes-fixture.md`; its evidence index and `prd.json` sit next to it.

**Device tools through the tool layer** (no model; `benchmarks/device_tools_live.py`, `device-tools-live.json`). All 7 checks passed:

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

**Simulated (offline, `tests/test_device_audit.py`):** these show logic only, not device behaviour.

- unauthorized Delete stays unexercised and unresolved;
- a reasoner's answer ("1234") is typed and resubmits the form;
- stale element, driver failure (failed, then resumed with continuous step numbering), cancellation (interrupted, then resumed);
- the budget end, and an app that cannot be foregrounded.

## Comparison with a model-driven baseline: blocked

`benchmarks/audit_eval.py` contains the baseline arm:

- **Harness:** the kernel with the same device tools minus `device_audit`.
- **Task:** the model chooses every action from `device_screen` output.
- **Scoring:** the same reset, the same app log, and model calls and provider-reported tokens.

It was **not run**: `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` are unset here, and live model runs are operator-run (decision 2026-12-09). No efficiency comparison is claimed. The explorer's own costs above are measured.

Operator command:

```bash
PYTHONPATH=src .venv/bin/python benchmarks/audit_eval.py <serial> <notes.apk> --runs 3 --provider <openai|anthropic> --model <id from --list-models>
```

## Not done (requirements kept open)

- **Third-party reference app:** no authorized one was named for this sprint. The only third-party app on the AVD (`ai.nutri.nutri_ai`) was not touched.
- **Physical device:** none attached.
- **Live model reasoning:** the reasoner path needs model keys.
- **Lifecycle item L4** (settings persistence across visits) is not inferred yet.
- **Mandatory later work:** original UI/UX generation, functional parity builds, project dependency provisioning, browser verification and iOS execution.
