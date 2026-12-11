# ADR-0012: Protected verification, skill loading, audit reliability and build readiness

- **Status:** accepted for the scope below (maintainer directive "Continue from the ADR-0011 checkpoint", 2026-12-10). This ADR changes no earlier ADR.
  - It extends ADR-0003 (verification), ADR-0008 (no unapproved downloads) and ADR-0011 (audit).
  - It records the contradictions it found between earlier documents; see `docs/gap-ledger.md`.
- **Scope:**
  - plan Q01–Q08 and the relevant Phase 1 security items;
  - P6.1 skill loading;
  - the ADR-0011 reliability gaps;
  - readiness of the existing harness to build, install and verify an application on a device.
- **Out of scope:** generating an application. Nothing here shows autonomous application generation, UI quality, or parity with any other agent.
- **Baseline reproduced:** 210 passed, 9 skipped (6 live provider, 3 live web) in 140 s; Node 4/4. Working tree on branch `phase2-3-gaps`, uncommitted since `d2fd3dc`.
- **Final:** 235 passed, 9 skipped (the same live tests) in 150 s; Node 4/4 (`docs/evidence/adr0012/{pytest,node}.txt`).

## 1. Verification (Q01–Q08)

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

## 2. Skills (P6.1 X01/X02, S07 for skills)

**Upstream inspection** (local clones; nothing installed or run from them; `docs/evidence/adr0012/skills-eval.json`):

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

## 3. ADR-0011 reliability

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

## 4. Build readiness (prerequisites for P6.5; D07)

- **D07:** the stack follows the task or reference. Flutter is not assumed.
- **Project:** the known-good, authorized test project (`tests/fixtures/android/notes`, Java with the Android SDK build tools, no Gradle) was driven through the **existing** Service, kernel, journal, sandbox, verifier, protected paths and device grant.
- **Model:** the operator-gated **scripted fixture model**. This is a pre-existing project build, not generation (`benchmarks/build_readiness.py`, `docs/evidence/adr0012/build-readiness.json`).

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

## 5. Gate check for the next increment (original application generation, real device, design-skill A/B)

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

## Evidence

All under `docs/evidence/adr0012/`, hashed in `SHA256SUMS`:

| Item | Files |
|---|---|
| Before runs and their PRDs | `before-audit-eval.json`, `before-PRD.md`, `before-extended-audit-eval.json`, `before-extended-PRD.md` |
| After runs and the final PRD | `after-audit-eval.json`, `after-PRD.md`, `after-evidence.md` |
| Build readiness | `build-readiness.json` |
| Skill compatibility | `skills-eval.json` |
| Ledger check | `ledger-check.json` |
| Test logs | `pytest.txt`, `node.txt` |
| Environment | `environment.txt` |

The cumulative gap ledger is in `docs/gap-ledger.md`.
