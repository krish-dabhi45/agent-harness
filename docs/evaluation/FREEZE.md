# Frozen evaluation records

Each section is the freeze record of one protected task and acceptance check, unchanged except for heading levels. Hashes are SHA-256 of the named files.

<a id="notes-app"></a>

## ADR-0015 application run: frozen before generation

_File names in this section are relative to `docs/evaluation/adr0015/`._

Frozen 2026-12-11T04:34Z, before any model call for the application run. This is a **feasibility run**, not a registered
A/B 001 trial (operator decision 2026-12-10: there are no blind reviewers yet). Any later change to these files is a recorded amendment.

| Item | Value |
|---|---|
| Task text | `docs/evaluation/FREEZE.md#notes-app-task` sha256 `3fe2abec71378bd3287578bc663209194ef3a7a7251d1825acdc687631c42b57` |
| Protected acceptance check | `docs/evaluation/adr0015/acceptance.py` sha256 `31003f615de77c1579ce37c53fafdb4bd4b9fbef258f013bfc94f53442ce9166`. It is outside the agent's workspace and is never shown to the agent; criteria A1-A11. |
| Reference PRD | the PRD produced by `device_audit` of `dev.harness.notes` in conversation 1 of the same CLI session (attached as text) |
| Endpoint / model | openai adapter, openai-chat, https://integrate.api.nvidia.com/v1, thinkingmachines/inkling-2-small |
| Model settings | reasoning effort medium, max output 8192, context window 1048576 (documented), max 4 image parts, line arguments |
| Budget (operator decision 2026-12-10) | 131072 tokens per message, reserved from an estimate before each request (can overshoot; recorded). Total for all live work this sprint: 3,000,000 tokens, failed runs included. "Continue" follow-ups are sent only after a per-message budget or turn stop. At most 12 messages for the application conversation. |
| Per-message limits | max 60 turns, 400 tool calls, 3600 s |
| Execution | sandbox (bubblewrap, no network); read-only grants: Android SDK, JDK 17 |
| Permissions | mode execute; device grant: one device, package com.agentharness.notes, install allowed; `device_install` needs approval (operator answers each prompt) |
| Skills offered | ui-ux-pro-max (tree:c7d15063…), impeccable-native-references (tree:6896c549…); frontend-design is not offered (web-oriented) |
| Device | physical CPH2471 (Android 12) when connected, else the authorized emulator nutri-audit (emulator-5584); whichever is used is recorded |
| Design review | the model-based critique may find defects but certifies nothing. The section 16.1 rubric needs independent human review: BLOCKED until reviewers exist. |

Pre-freeze validation of the check (DETERMINISTIC): a dry run against the reference fixture app on the emulator passed A1 and
A3-A6 (including the real dark-mode luminance check and persistence) and A11. It failed only where the fixture differs
from the task: hint-only fields (A2, A7-A8, A10) and no "Version" text (A9).

<a id="bible-v1"></a>

## Bible app run: frozen before generation (2026-12-11T06:41Z)

_File names in this section are relative to `docs/evaluation/adr0015/`._

_v1 is superseded by v2 (below), which keeps its criteria. `acceptance_bible.py` and `TASK-bible.md` were removed on 2026-12-12; the last committed versions are in git commit `ecc712f`, and the amendment-4 working copy is in `~/agent-harness-archive/agent-harness-v0.2-before-consolidation-2026-12-12.tar.gz`._

Feasibility run, not a registered A/B trial. Operator direction (2026-12-11):
- audit both installed Bible apps with the harness, which was done (`docs/evidence/adr0015.json#bible-audit/`);
- develop the UI from the PRD through the harness.

| Item | Value |
|---|---|
| Task | `TASK-bible.md` sha256 `8776d5ce018c6814047d95782971afd20987440b6890b3504dc6ff71cde43ce3` |
| Protected check | `acceptance_bible.py` sha256 `37d930afcb1c62d3c993423c5caa40f6f592ab93c2edeed5b552c9f1567d3558`, which uses `acceptance.py` sha256 `31003f615de77c1579ce37c53fafdb4bd4b9fbef258f013bfc94f53442ce9166`. Outside the workspace and never shown to the model. Criteria B1-B7 and B9; B8 (day rollover) is not checked on device. |
| Reference PRD | `bible-audit/PRD-05a0ffde-0.md` (audit 343c20f8c216 of com.mq.bible.prayer.quiz.devotion, validated, 0 problems), sha256 `26e9958af96be38ee71661fda0e4ab4b124a4ec951a74bdfe29aa31105e4b683` |
| Scripture source | Project Gutenberg eBook #10 (KJV, public domain). The model fetches it with web_fetch. The check's expected verses came from the same file, downloaded by the operator (sha256 0204adae…83c0). |
| Model and settings | inkling-2-small via NVIDIA, reasoning effort medium, max output 8192, line arguments, at most 4 images per request |
| Budget | 131072 tokens per message (estimate-based reservation); this run is capped at 1,200,000 tokens; at most 10 messages |
| Permissions | mode execute; sandbox (no network) with read-only SDK and JDK; web_fetch (host egress policy); device grant com.agentharness.bible on CPH2471 with install allowed; `device_install` needs approval (the operator answers yes for this package) |
| Skills | ui-ux-pro-max, impeccable-native-references |
| Phone | offline (Wi-Fi and mobile data off) for the whole run; restored afterwards |

### Amendment 1 (2026-12-11T07:07Z), before attempt 4

What happened in attempts 1-3:
- The model could not obtain the scripture through web_fetch. It re-sent an identical call (offset 0, without the new find/offset parameters) dozens of times: 623,731, 120,800 and 1,390,392 tokens.
- Harness fixes: web_fetch paging (find/offset/next_offset plus a cache), and a guard that refuses a third identical read-only call in one message.

Changes for attempt 4:
- The operator provides the same Gutenberg file (sha256 0204adae…83c0) in the workspace as `kjv/pg10.txt`, write-protected (`--protect`).
- The task text was changed accordingly; TASK-bible.md sha256 is now `276d645e940afe0fdcbfc015cdf918805f9343d5f1a0b0b764f2429cab69f1b2`. The acceptance check is unchanged.

Budget: the operator removed the cap for this development run (2026-12-11). Per-message reservation is now 1,000,000 tokens and the context window 65,536 (pruning on). Every token is still reported.

### Amendment 2 (2026-12-11T07:23Z), before attempt 5

What happened in attempt 4 (1,985,845 tokens, 69 turns):
- The model spent the whole attempt locating and extracting chapters from kjv/pg10.txt, including the same awk command more than 15 times. It produced no app code.
- The driver process ended while the run was waiting for the model.
- Harness fix: the loop guard now covers every non-device tool, and a file change resets it.

Changes for attempt 5:
- The operator extracted the five chapters deterministically with `benchmarks/kjv_chapters.py@ecc712f`, self-checked against four verses verified from the same file. They are provided as `kjv/chapters/*.txt`, write-protected.
- The model now copies these files instead of extracting them; this is data preparation, not app work.
- TASK-bible.md sha256 is now `c3a9588ddc1f57cd4a3869d682531fd755e37dbe95bbc77f5fb1eeb727f435ca`. The acceptance check is unchanged.

### Amendment 3 (2026-12-11), after generation: defects in the check itself

Found while re-checking the conversation-2 APK (`731f2580deb2aeb6…`). The frozen check scored it 6/8 (`bible-app/acceptance-c2/`).
Both failures were defects in the check, not in the app:
- `pm clear` is refused on CPH2471 (SecurityException, CLEAR_APP_USER_DATA), and `Dev.sh` ignored the failure.
  Runs therefore reused old data: Pray started at 2/2, and B2 failed. B1's "0/2" was satisfied by Study's 0/2.
- B7 read options from `text` only. The app labels them by contentDescription, which TASK-bible.md allows.

A third-party app, `com.example.video_conference`, opened `InsUnsActivity` over the screen after the uninstall/install.
That app is not touched.

Changes:
- uninstall before install;
- `launch(fresh)` raises when the clear is refused;
- `launch` re-fronts the app up to 3 times, after an 8 s settle;
- Pray and Quiz progress are read from the x/y text nearest their own label;
- B7 options use `labels()`.

New hashes: `acceptance.py` sha256 `95ba0e10980c36129d00b980d138dca3b08a1f3f97688a6c451a78cb77cdc0b2`, `acceptance_bible.py` sha256 `e166bd734b2f60239b3d1423aaf62bbf53593803e203c7a8a8cbfac961e48ad2`. Result on the same APK: 8/8
(`bible-app/acceptance-c2-amend3/`). Still not checked: B8. Known app bug that the check misses: opening a bookmark
(see `bible-app/AUDIT-bible-run.md`).

### Amendment 4 (2026-12-11, ADR-0016 §11): an unchecked criterion is not a pass

The check printed `all_passed: true` for 8/8 while B8 (day rollover) was never executed. That overstated the result.
- `all_passed` keeps its meaning: every executed check passed.
- New field `classification`:
  - `all_mandatory_verified` only when every check passed and `not_checked` is empty;
  - `executed_checks_passed` when every executed check passed but a mandatory criterion was not executed;
  - `failed` otherwise.
- The exit status is 0 only for `all_mandatory_verified`.

No criterion was weakened. B8 stays unchecked here, because TASK-bible.md gives no way to control the app's clock. It is
checked by the v2 evaluator (`docs/evaluation/adr0016/acceptance_bible_v2.py`) through the TASK-bible-v2 test-clock
extra. The conversation-2 APK's 8/8 is therefore `executed_checks_passed`, not verified.

New hash: `acceptance_bible.py` sha256 `a07135f4635a244c69bd63c6bb20dd7292e8d92a44b5b282328526d7a6210ee4`.

<a id="bible-v2"></a>

## FREEZE: Bible app v2 (ADR-0016 M6)

_File names in this section are relative to `docs/evaluation/adr0016/`._

Frozen on 2026-12-11, before any generation run against TASK-bible-v2. The check stays outside the workspace and is never
shown to the model. Only failing criterion ids and their assertion messages return to the model (`tests/live_cli.py`
`accept` step, at most 3 repair rounds).

| Item | SHA-256 |
|---|---|
| `TASK-bible-v2.md` | `99bdba8adc2f8ad99da193278249a00fea456c373ce17b1e84ec9156b239fcb5` |
| `acceptance_bible_v2.py` | `b0fb7988720add2ee7e77a9e37cb7d382f5dbca99d85d78dee84108fb4c1cfd2` |
| `../adr0015/acceptance.py` (driver, amendment 3) | `95ba0e10980c36129d00b980d138dca3b08a1f3f97688a6c451a78cb77cdc0b2` |
| Expected KJV verses (`docs/evidence/adr0015.json#bible-app/inputs/kjv-chapters/`) | Haggai-1.txt `2293d7a31d2b374c…`; John-3.txt `ff9d00c46bdfbf8c…`; Malachi-2.txt `2078f7a6f252b757…`; Psalms-23.txt `12d047838551b492…`; Psalms-80.txt `6c192e9e82e2a3ad…`; SOURCE.txt `2b9d1dae1d0bb9cd…` |
| Reference PRD given to the model (`docs/evaluation/adr0016/PRD-bible-v2.md`, audit 44ed355d7f38) | `c9c47903b11a81fdca36c8425cf8b089011e9724a2f46b3929e24166e0d72946` |

Criteria: B1-B11 and U1. Nothing is left unchecked.
- B6 checks actual TextToSpeech playback.
- B7 checks quiz correctness against the bundled verses.
- B8 checks day rollover through the TASK's test-clock extra.

Classification:
- `all_mandatory_verified`, `executed_checks_passed`, `build_only` or `failed`;
- `environment_blocked` when the device is asleep or locked; this is never filed as an app failure.

Design release is outside this check and stays unverified without an independent review.

### Validation before freezing

- `m6/evaluator-v2-on-c2-apk/`: invalid as app evidence. The phone was locked; see `INVALID.md`. That run led to the
  device-awake precondition.
- `m6/evaluator-v2-probe-b6-b8/probe.json`: on hardware (CPH2471), using the evaluator's own helpers.
  - B6 negative control: no new player in 10 s without Play.
  - B6 after Play: a new player (piid 10199) started by the app or TTS-engine uid.
  - B8: `am start … --es today` launches the app.
- Offline self-check of the B7 matcher (`completes`):
  - John 3:16 with "world" matches; "shepherd" does not.
  - Psalms 23:1 with "Shepherd" matches.
  - A reference on the same line is ignored.

Not validated on hardware before freezing: B7's option parsing and B8's progress reset. No APK implementing them exists
yet. A defect found in them later is an amendment here, recorded with the APK it was found on, and never a weakening.

### Amendment 1 (2026-12-11), before any APK was generated

The M6 driver's first attempt failed on the provider: 6 × HTTP 429, 0 tokens, no files written. A pre-fix driver still
ran this check on the missing `out/app.apk`, and the check crashed in `launch()`. No result was written, so nothing reached
the model.

Change: when the install fails, the check writes `classification: not_installed` and exits 1. No criterion changed.

`tests/live_cli.py` now runs acceptance only after the model itself finished.

New hash: `acceptance_bible_v2.py` sha256 `4211d6ff837eb640aca8f1c28d4048b5e91b84dfb6d8ef320243f9840aa972d9`.

### Amendment 2 (2026-12-11), before generation: new reference PRD from a fresh audit

The operator asked for the audit to restart on the new flow and for the earlier app to be deleted.

The earlier app (APK `731f2580…`, five attempts' sources and screenshots) is archived first in
`docs/evidence/adr0015.json#bible-app/baseline/` (`SHA256SUMS`). Its workspaces were then deleted, and it is not installed on
the phone.

Fresh audit `5f2147e4cd58`, through the harness CLI with the app-audit skill, with the phone offline:
- completed: 605 steps, 67 states, 17 screens, 0 PRD problems;
- attempts a-f and the harness defects fixed on the way: `docs/evidence/adr0016.json#m4/audit-mq-3*/NOTE.md`;
- the model's review: `docs/evidence/adr0016.json#m4/audit-mq-3f/AUDIT-REVIEW.md`.

New reference PRD given to the model: `docs/evaluation/adr0016/PRD-bible-v2.md`, sha256
`5351a89bf24788fd24da984e76429cd2b03a5f69d576178fce0629dd6ea6f351`. It replaces the audit-44ed355d7f38 PRD.

The task, the check and the expected data are unchanged.

### Amendment 3 (2026-12-11), after the attempt-3 APK (sha256 f13bfe2a…): B1 checks the verse matches its reference

On the attempt-3 APK, Home showed "Psalms 80:19" over the text of John 3:10, and B1 passed, because it checked only that
a reference was present. The TASK requires "a bundled verse and its reference".

B1 now also requires the shown text to be the bundled KJV text of a shown reference. This makes B1 stricter, not
weaker; no other criterion changed.

New hash: `acceptance_bible_v2.py` sha256 `ab92aa3570d2c21d22ee386e300ab2d578519e2dcc30dbf17c78c50dea60abd4`.

<a id="notes-app-task"></a>

## Notes-app task text (formerly `docs/evaluation/adr0015/TASK.md`)

The exact file content is between the fences (SHA-256 `3fe2abec71378bd3287578bc663209194ef3a7a7251d1825acdc687631c42b57`, the hash recorded in the notes-app freeze above).

````text
Build an original Android notes app, package `com.agentharness.notes`, that implements the functional requirements in the
attached reference PRD (an evidence-backed audit of the "Notes Fixture" app) with an independent, original visual design.
It must not be a recolour or copy of the reference app's layout. Its acceptance is checked independently on the device
after you finish, by a test you cannot see or change.

Toolchain (fixed: there is no network and no Gradle):
- Java, Android platform SDK only (no third-party libraries). minSdk 26, targetSdk 35.
- Android SDK: SDK_DIR/build-tools/35.0.0 (aapt2, d8, zipalign, apksigner) and SDK_DIR/platforms/android-35/android.jar.
- JDK 17: JDK_DIR/bin (javac, keytool, java).
- Write `build.sh` at the workspace root (POSIX sh) that produces `out/app.apk` using only: aapt2 compile + link, javac
  (--release 11), d8, zip of classes.dex into the linked APK, zipalign, apksigner with a debug keystore it creates under
  out/ with keytool. d8 and apksigner are scripts that need JDK_DIR/bin on PATH. Run it with run_command.

Mandatory functionality (acceptance IDs). Use these exact visible labels: text or contentDescription. Case is ignored,
so all-caps button styles are fine. Hints alone do not count: give every text field a visible label directly above it
or a contentDescription with its name, because accessibility services and tests cannot read a hint on Android 12.
- A1 Home lists saved notes by title. With no notes it shows text containing "No notes yet". It has controls "New note" and "Settings".
- A2 Editor: fields labelled "Title" and "Body". "Save" is disabled while Title is blank (whitespace-only is
  blank). "Cancel" and the system Back both return to Home without saving.
- A3 Save lists the note's title on Home. Tapping it opens a detail screen showing the title and body.
- A4 Detail has "Delete". It asks "Delete this note?" with buttons "Delete" and "Cancel". Cancel keeps the note. Delete
  removes it and returns to Home.
- A5 Notes persist across force-stop and relaunch (app-private storage).
- A6 Settings: a switch "Dark mode" changes the whole app to a dark theme immediately. The choice persists across
  reopening Settings and app restarts.
- A7 Settings: a switch "Require PIN", default off and not persisted (off again whenever Settings is opened). While on,
  a field "PIN" and a button "Set PIN" are shown; while off they are hidden.
- A8 Set PIN accepts exactly 4 digits. Otherwise it shows "PIN must be 4 digits". With 4 digits it shows "PIN saved".
- A9 Settings has "About", a screen with the app's name and text containing "Version". Back returns to Settings.
  Settings also has "Help".
- A10 Help has an "Email" field and a "Send" button. An invalid address shows "Enter a valid email address". A valid one
  stores the request in a local outbox in app storage (there is no network) and shows text containing "Saved to outbox".
- A11 No purchase, upgrade, account, analytics, network permission or crash.

Design. Real screenshots are reviewed against: information hierarchy and navigation; visual coherence and spacing;
originality; typography and contrast; responsive layout; interaction, motion and reduced motion; accessibility; and
loading, empty and error states. Before writing code, write DESIGN.md covering:
- product positioning and user goals;
- information architecture and navigation;
- semantic tokens (colour, type, spacing, elevation, shape) for light and dark;
- reusable components and their states;
- motion and reduced motion;
- accessibility: AA contrast, touch targets of at least 48dp, content descriptions;
- empty, error, disabled and success states;
- a screen/state coverage list.

Then implement it. Load the approved design skills (skill_load) where they help.

Process:
1. Build with build.sh and fix every build error.
2. Install with device_install. Each install needs operator approval.
3. Start the app with device_launch.
4. Exercise every flow above with device_screen, device_tap, device_type and device_back.
5. Inspect real screenshots (device_screen with screenshot true; at most four images per request).
6. Fix the functional and visual defects you find, then rebuild and reinstall.

Finish with a short report: files written, how to build, what you verified on the device, and known limitations.
````

<a id="skill-ab-001"></a>

_Merged from `docs/evaluation/FREEZE.md#skill-ab-001` on 2026-12-12; that file's SHA-256 was `23d6d7c766f1b9544a55ac344fd483fe8623ac72235e13e84ddce2b2ca81696b`._

## Skill A/B 001: no skills versus UI/UX Pro Max (pre-registration)

**Status: DRAFT, not registered** (ADR-0014). It becomes registered only when every row marked PROPOSED or OPEN below is
accepted or filled by the operator, and this file's SHA-256 is recorded in `PROGRESS.md` before the first generation
run. No run of this evaluation has happened. Generation also waits for the prerequisites in ADR-0014 §6.

Legend: **FIXED** = operator decision already recorded (ADR-0013/0014); **PROPOSED** = drafted here, needs operator
acceptance; **OPEN** = operator must supply.

### 1. Arms

| Item | Value | State |
|---|---|---|
| Arm A (baseline) | `--no-skills`: no `skill_load`/`skill_read` tools; `skills` absent from the run policy | FIXED |
| Arm B | `--skill ui-ux-pro-max`, upstream revision `95b29e8302d486bb41278b3e0d3602637d7e059a`, approval digest `tree:965dc041591624bc28aefbd6312d05abea51fc5f98f05227a3f0b1392b378be6` (must be in the operator catalog; it is not yet) | FIXED (approval OPEN) |
| Further combinations | frontend-design, impeccable-native-references: only after A/B 001, if the decision rule (§6) justifies them | FIXED |

### 2. Task and functional criteria

| Item | Value | State |
|---|---|---|
| Product | An original Android app "Pantry Log": the user records pantry items (name, quantity, expiry date), sees them sorted by expiry, marks items used, and sees an empty state and a validation error for a missing name or a past date. No accounts, network, ads, payments or analytics. Not a recreation of any existing product. | PROPOSED |
| Stack | Android, Java, platform SDK only (no third-party packages), built with an SDK-only script like `tests/fixtures/android/notes/build.sh`. Reason: project-dependency installation is still blocked (DEPS-PROJECT, P1.6 egress); a stack needing pub/Maven/npm cannot be built yet. | PROPOSED |
| Functional criteria (acceptance IDs) | F1 add item with name, quantity, expiry; F2 list sorted by expiry ascending; F3 mark used removes it from the active list; F4 empty state shown with no items; F5 missing name rejected with a visible message; F6 past expiry date rejected with a visible message; F7 items persist after force-stop and relaunch; F8 Back from the add screen returns to the list without saving. | PROPOSED |
| Functional verifier | Written by the operator (or reviewed by them) before the first run; kept outside the workspace or under `--protect`; runs on the device through the existing device tools/audit; 100 % of F1–F8 required for a functional pass (plan §16.1). | OPEN (author) |

### 3. Model, settings, budget

| Item | Value | State |
|---|---|---|
| Endpoint and model | `openai` adapter, `openai-chat`, `https://integrate.api.nvidia.com/v1`, `thinkingmachines/inkling-2-small` | FIXED |
| Reasoning | `--reasoning-effort medium` both arms | PROPOSED (qualification setting) |
| Completion cap | `--max-output 8192` both arms. The 2,048 qualification cap would truncate file-writing turns (tool-call arguments count as completion, and reasoning counts toward `max_tokens`). | PROPOSED (needs explicit acceptance: larger than the qualification cap) |
| Run budget | `--max-tokens 131072 --strict-tokens` per run (estimate-based reservation on this endpoint; overshoot recorded, not prevented). `guaranteed` mode cannot be used here: the endpoint has no input-token count. | FIXED value, PROPOSED mode |
| Context | `--context-window 1048576 --max-images 4` | FIXED (documented limits) |
| Turns / calls / time | `--max-turns 60 --max-calls 400 --max-seconds 5400` | PROPOSED |
| Financial limit | none enforceable (no price table, K07); spend authorization is the operator's | OPEN |

### 4. Environment and permissions (identical in both arms)

| Item | Value | State |
|---|---|---|
| Execution | `--execution sandbox --mode execute`, `--sandbox-read` for the Android SDK and JDK only; no network in commands | PROPOSED |
| Approval stops | `--approve-tool device_install` (each install waits for the operator) | PROPOSED |
| Device | the existing emulator AVD `nutri-audit` (same image, cold boot, read-only); the attached physical device CPH2471 only if the operator authorizes its use, the package and the operations | PROPOSED (emulator); OPEN (physical) |
| Device grant | `--device <serial> --device-app <package> --device-install`; package name of the generated app fixed in the task text | OPEN (package name) |
| Workspace | a fresh empty directory per run; the functional verifier and its expected outcomes under `--protect` | PROPOSED |
| Skill scripts | not executed in arm B (skill directory outside the workspace and not granted with `--sandbox-read`; `skill_read` returns text only) | FIXED by construction |
| Runs | 3 per arm, order A B B A A B (interleaved); no seed parameter is documented for this endpoint, so runs are not reproducible and variance is reported | PROPOSED |

### 5. Blind review (plan §16.1 design rubric)

Each criterion scored 0–5 with the plan's anchors (0 absent/broken, 3 usable/consistent, 5 polished and verified):
information hierarchy/navigation; visual coherence and spacing; originality; typography/contrast; responsive layout;
interaction/motion and reduced-motion handling; accessibility; loading/empty/error states.

Objective checks recorded per run: no clipping/overflow on the agreed device; accessible names and focus order (from the
UI hierarchy); text contrast (WCAG AA proposed); touch targets ≥ 48 dp (Android); functional navigation; no crashes or
unhandled runtime errors in logcat.

Procedure (PROPOSED): screenshots and screen recordings of the key flows (F1–F8) are captured from the real build by the
harness device tools; files are renamed to random ids by someone other than the reviewers, and the arm mapping is sealed
(hash recorded) until scoring ends; reviewers see no code, prompts, logs or skill names. Reviewers: **OPEN** (at least
two independent humans, or an operator-approved calibrated reviewer; no self-scoring by the generating model).

### 6. Outcomes and decision rule

Recorded per run: functional pass (F1–F8), rubric scores, objective checks, `tokens_used`, `token_breakdown`,
`budget_overshoot`, wall time, turns, tool calls, approvals, skill loads and characters, device build fingerprint, app
version, screenshot artifact digests.

PROPOSED rule for evaluating further skill combinations: only if arm B's mean rubric score exceeds arm A's by at least
0.5 points, with no criterion below 3 in B, no lower functional pass count, and median tokens and wall time no more than
25 % above arm A. With 3 runs per arm this is a pilot signal, not a statistical claim (plan §17.1 BENCH03): no superiority
claim is made from it.

### 7. Prerequisites before the first run (ADR-0014)

Live qualification of the endpoint (tests/test_live_nvidia.py) passed; UI/UX Pro Max approved into the operator
catalog; the functional verifier written and protected; all PROPOSED rows accepted and OPEN rows filled; this file's
digest recorded.

## ADR-0017 delivery freeze (2026-12-14, before any generation)

Recorded before the Bible v3 delivery run starts. B1-B11 in TASK-bible-v3.md are byte-identical to TASK-bible-v2.md (checked by
script when written); only the workflow and toolchain sections differ. The frozen v2 check is unchanged.

```
c89a104043d3703e052bc75c5ce58c386f6f79aab1b0a0587b2910941559ae9a  docs/evaluation/adr0017/TASK-bible-v3.md
ab92aa3570d2c21d22ee386e300ab2d578519e2dcc30dbf17c78c50dea60abd4  docs/evaluation/adr0016/acceptance_bible_v2.py
95ba0e10980c36129d00b980d138dca3b08a1f3f97688a6c451a78cb77cdc0b2  docs/evaluation/adr0015/acceptance.py
4170ec7381a7a2a65d35cd30167cf1d48b63dbe8c36f936bec84b3929dbbc926  docs/evaluation/adr0017/regressions_bible.py
9400fed4df75c56eeb35994c5d8bcbeb0b39c6d79d2a472d43b1cbdf8f4ec724  docs/evaluation/adr0017/update_persistence.py
408f0ec3f13ed368be9a14e3c20013dbbcf2273f12c4331ebee80d2780851c3f  docs/evaluation/adr0017/prdcheck.sh
```

Amendment before any generation (same day): stage 4 also saves the installed prototype APK as `prototype/app.apk`, so
the design approval binds the exact runnable build. The hash above is the amended file; the first hash was
65b1b1b0978ef5b1cc35c8689c18ed39f399af1a76476f51954112fb425380b6.

Withdrawn (same day, never run): TASK-bible-v3.md and its driver deliver.py were a single-reference flow, deleted when
ADR-0017 section 9 made the references open-ended. The delivery runs through the CLI with one `--device-app` per
reference; the other files above stay frozen.

Removed (2026-12-14, design.md ADR-0017 section 10): every evaluation script listed in this file. They were one-off,
app-specific checks run outside the agent. Their results stay in docs/evidence (adr0015.json, adr0016.json,
adr0017.json), and this file keeps the record of what was frozen and when.
