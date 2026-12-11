# Skill A/B 001: no skills versus UI/UX Pro Max (pre-registration)

**Status: DRAFT, not registered** (ADR-0014). It becomes registered only when every row marked PROPOSED or OPEN below is
accepted or filled by the operator, and this file's SHA-256 is recorded in `PROGRESS.md` before the first generation
run. No run of this evaluation has happened. Generation also waits for the prerequisites in ADR-0014 §6.

Legend: **FIXED** = operator decision already recorded (ADR-0013/0014); **PROPOSED** = drafted here, needs operator
acceptance; **OPEN** = operator must supply.

## 1. Arms

| Item | Value | State |
|---|---|---|
| Arm A (baseline) | `--no-skills`: no `skill_load`/`skill_read` tools; `skills` absent from the run policy | FIXED |
| Arm B | `--skill ui-ux-pro-max`, upstream revision `95b29e8302d486bb41278b3e0d3602637d7e059a`, approval digest `tree:965dc041591624bc28aefbd6312d05abea51fc5f98f05227a3f0b1392b378be6` (must be in the operator catalog; it is not yet) | FIXED (approval OPEN) |
| Further combinations | frontend-design, impeccable-native-references: only after A/B 001, if the decision rule (§6) justifies them | FIXED |

## 2. Task and functional criteria

| Item | Value | State |
|---|---|---|
| Product | An original Android app "Pantry Log": the user records pantry items (name, quantity, expiry date), sees them sorted by expiry, marks items used, and sees an empty state and a validation error for a missing name or a past date. No accounts, network, ads, payments or analytics. Not a recreation of any existing product. | PROPOSED |
| Stack | Android, Java, platform SDK only (no third-party packages), built with an SDK-only script like `tests/fixtures/android/notes/build.sh`. Reason: project-dependency installation is still blocked (DEPS-PROJECT, P1.6 egress); a stack needing pub/Maven/npm cannot be built yet. | PROPOSED |
| Functional criteria (acceptance IDs) | F1 add item with name, quantity, expiry; F2 list sorted by expiry ascending; F3 mark used removes it from the active list; F4 empty state shown with no items; F5 missing name rejected with a visible message; F6 past expiry date rejected with a visible message; F7 items persist after force-stop and relaunch; F8 Back from the add screen returns to the list without saving. | PROPOSED |
| Functional verifier | Written by the operator (or reviewed by them) before the first run; kept outside the workspace or under `--protect`; runs on the device through the existing device tools/audit; 100 % of F1–F8 required for a functional pass (plan §16.1). | OPEN (author) |

## 3. Model, settings, budget

| Item | Value | State |
|---|---|---|
| Endpoint and model | `openai` adapter, `openai-chat`, `https://integrate.api.nvidia.com/v1`, `thinkingmachines/inkling-2-small` | FIXED |
| Reasoning | `--reasoning-effort medium` both arms | PROPOSED (qualification setting) |
| Completion cap | `--max-output 8192` both arms. The 2,048 qualification cap would truncate file-writing turns (tool-call arguments count as completion, and reasoning counts toward `max_tokens`). | PROPOSED (needs explicit acceptance: larger than the qualification cap) |
| Run budget | `--max-tokens 131072 --strict-tokens` per run (estimate-based reservation on this endpoint; overshoot recorded, not prevented). `guaranteed` mode cannot be used here: the endpoint has no input-token count. | FIXED value, PROPOSED mode |
| Context | `--context-window 1048576 --max-images 4` | FIXED (documented limits) |
| Turns / calls / time | `--max-turns 60 --max-calls 400 --max-seconds 5400` | PROPOSED |
| Financial limit | none enforceable (no price table, K07); spend authorization is the operator's | OPEN |

## 4. Environment and permissions (identical in both arms)

| Item | Value | State |
|---|---|---|
| Execution | `--execution sandbox --mode execute`, `--sandbox-read` for the Android SDK and JDK only; no network in commands | PROPOSED |
| Approval stops | `--approve-tool device_install` (each install waits for the operator) | PROPOSED |
| Device | the existing emulator AVD `nutri-audit` (same image, cold boot, read-only); the attached physical device CPH2471 only if the operator authorizes its use, the package and the operations | PROPOSED (emulator); OPEN (physical) |
| Device grant | `--device <serial> --device-app <package> --device-install`; package name of the generated app fixed in the task text | OPEN (package name) |
| Workspace | a fresh empty directory per run; the functional verifier and its expected outcomes under `--protect` | PROPOSED |
| Skill scripts | not executed in arm B (skill directory outside the workspace and not granted with `--sandbox-read`; `skill_read` returns text only) | FIXED by construction |
| Runs | 3 per arm, order A B B A A B (interleaved); no seed parameter is documented for this endpoint, so runs are not reproducible and variance is reported | PROPOSED |

## 5. Blind review (plan §16.1 design rubric)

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

## 6. Outcomes and decision rule

Recorded per run: functional pass (F1–F8), rubric scores, objective checks, `tokens_used`, `token_breakdown`,
`budget_overshoot`, wall time, turns, tool calls, approvals, skill loads and characters, device build fingerprint, app
version, screenshot artifact digests.

PROPOSED rule for evaluating further skill combinations: only if arm B's mean rubric score exceeds arm A's by at least
0.5 points, with no criterion below 3 in B, no lower functional pass count, and median tokens and wall time no more than
25 % above arm A. With 3 runs per arm this is a pilot signal, not a statistical claim (plan §17.1 BENCH03): no superiority
claim is made from it.

## 7. Prerequisites before the first run (ADR-0014)

Live qualification of the endpoint (tests/test_live_nvidia.py) passed; UI/UX Pro Max approved into the operator
catalog; the functional verifier written and protected; all PROPOSED rows accepted and OPEN rows filled; this file's
digest recorded.
