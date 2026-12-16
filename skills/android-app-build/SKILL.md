---
name: android-app-build
description: Build an original native mobile app (Android first; Flutter or native) from PRD-1 (functional) and PRD-2 (UX) - creative direction with rendered alternatives, a validated design contract with visual language and assets, an interactive prototype that stops for the operator's design decision, then production on the approved UI, with device evidence for every claim. Load at the start of any app-building task.
license: MIT (see ../LICENSE; rules adapted from app-factory by Krish Dabhi, MIT)
metadata:
  version: 3.0.1
---

# Building an app from two PRDs

The stages are fixed. A stage is done only when its exit check holds. The harness, not you, decides when the prototype is
ready and when it is approved: it recomputes everything below from the files and from its own journal.

## 0. Sources of truth

1. **PRD-1** (functional authority): `R-nn` requirements, business rules, data, states, errors, acceptance criteria. Every mandatory `R-nn` is built and proven.
2. **PRD-2** (UX authority): `SCR-nn` screens with their states, `BG-nn` background behaviour, the navigation graph, the requirement mapping. It is *our* design, not any reference's.
3. **Your decisions:** anything none of these names goes in DESIGN.md as `[decided: <reason>]` before you write code for it.

One identity everywhere: cite `R-nn`, `SCR-nn`, `BG-nn` exactly (never `R-04/05`, never a range). Lines marked `UNKNOWN`, `inaccessible` or `Unresolved` stay unknown.
Several reference apps: audit each with `device_audit` (one at a time), prefix cited evidence with its app (`[evidence: <app>:S02]`), validate with `prdcheck.sh … --evidence <app>=audit/<package>/EVIDENCE.md`; `--mandatory-in-all` when mandatory means "observed in every reference".
Functional parity is mandatory for the selected requirements; the references' screen count, layout, navigation, colours, icons, artwork, wording and brand are never targets and never copied.

## 1. Read cheaply

- `read_file` with line ranges, `search_code`, `list_files`. Never print a large file twice.
- After one read of each PRD, write `NOTES.md` (mandatory ids, screens and states, unknowns). Work from it after that.
- Large known data: convert it with one deterministic command or script. Never retype it.

## 2. Stage A: creative direction (DIRECTIONS.md). Exit: alternatives rendered and compared, one recommended

1. Load `frontend-design` (direction and originality) and `ui-ux-pro-max` (its header names its scripts directory), then search it for this product: `python3 <scripts directory>/search.py "<product type and mood>" --domain style|color|typography --max-results 3`, and `--stack flutter` (or `jetpack-compose`). Drop results whose platform is Web or that are landing-page patterns, and say so. List each query and the result ids you adopted or rejected, and why. If the package is not readable in the sandbox, write that the search was blocked; never claim results you did not get.
2. Read the platform reference for the target: `skill_read android-app-build references/platform-android.md` (and `platform-ios.md` when iOS is a target), plus `impeccable-native-references` `references/android.md` / `ios.md`.
3. Write 2-3 directions that differ in **composition, hierarchy or primary interaction** (not only palette). For each: personality, what the eye meets first on Home and on the most content-heavy screen, colour roles, type, iconography, imagery and why the product needs it (or why it does not).
4. **Render them.** Build the Home screen and the most content-intensive screen of each direction in the target framework (a switch in a debug-only file is enough), install, and `device_capture` each as `directions/<dir>-SCR-nn.png`. A direction that exists only as prose is not an alternative.
5. Compare the captures on product fit, hierarchy, task efficiency, accessibility, platform fit and distinctiveness, citing the files. Recommend one. Record the source and licence of every visual reference and asset.

Generic is a defect unless DESIGN.md gives a product reason: a Home made of equal-weight cards in a column; one tint for every surface; default typography for a reading or display-heavy product; icons with no colour role; empty two-thirds of a screen.

## 3. Stage B: design contract (DESIGN.md). Exit: `python3 -m agent_harness.design` exits 0

Sections by name (numbering is free); the validator recomputes every claim:
- `## Visual language`: one line each, concrete enough to build from: `- personality:`, `- colour:`, `- typography:`, `- iconography:`, `- imagery:`, `- composition:`, `- density:`, `- feedback:`, `- motion:`.
- `## Tokens`: `| token | light hex | dark hex | use |` for at least `bg surface surface-alt ink ink-muted brand on-brand accent success danger outline`. Text pairs 4.5:1, icons/borders 3:1, both themes; stated ratios are recomputed and a wrong one fails.
- `## Type`, `## Components` (anatomy, size, states; targets at least 48 dp on Android, 44 pt on iOS).
- `## Screens`: one entry per PRD-2 screen, `- SCR-nn <name> (R-nn, …): hierarchy: <first, second, third and why>`, then the components top to bottom and the purpose of each major visual element.
- `## Assets`: `| A-nn | purpose | placement (SCR-nn/state) | format | source | licence | path | sha256 | theme | a11y |`, or `- none: <why this product needs no imagery or custom icons>`. Sources: `icon-library:<name>`, `platform-symbol`, `original-vector`, `native-drawing` (no file: `-` for path and sha256), `user-provided`, `licensed:<terms>`. Image generation is not available unless the operator grants a generation capability; image *input* is not generation. Never download artwork, never use a reference app's or competitor's branding or illustrations. Files: decodable, at most 1 MB, SVG without scripts, event handlers or external references, and referenced by code.
- `## Coverage`: every mandatory `R-nn` on its own, with its screen/state or `BG-nn`.
- Motion 300 ms or less and none under reduced motion; empty/loading/error text; system insets.

Run `python3 -m agent_harness.design DESIGN.md --prd1 PRD-1.md --prd2 PRD-2.md --src <app>/lib` (the harness source is granted read-only). Exit 0 PASS, 1 FAILED, 2 PARTIAL (a check did not run: give `--src`), 3 BLOCKED (PRDs unusable).

## 4. Stage C: interactive prototype. Exit: the harness accepts the submission, then STOP

- Build in the target framework, so production keeps these components and screens. Implement the tokens as the theme (Flutter: `references/flutter-theme.md`); colour literals only in the theme/token file.
- Realistic fixture data; every prototype-only behaviour labelled `// PROTOTYPE:` and listed in the limitations file.
- Every approved-scope screen and state is reachable by tapping. A static image is not a prototype.
- `device_install` the build, then `device_capture` every PRD-2 state as `<screenshots>/SCR-nn-<state>.png` (`SCR-nn.png` for default). Only captures of the installed, bound build count; rebuild = reinstall and recapture. Nothing else goes in that folder.
- Each capture returns the harness's objective findings (touch targets, labels, system-bar overlap, clipping) measured with the device's own density and insets: fix them or list why they stand.
- If image input is not available to you, say that visual review is blocked. Never claim to have judged a screenshot you did not see. Your own review is a self-check, never the independent review.
- Then finish. If the harness answers "not ready", fix exactly what it lists. Do not start production logic in this stage.

## 5. Stage D: production (only after the harness says APPROVED)

- Keep the approved components, screens, assets, typography and navigation. Replace fixture data and every `PROTOTYPE:` item with real state, persistence and logic. Never discard and regenerate the approved UI.
- Do not edit the approved PRDs, DESIGN.md, limitations or screenshots: a change voids the approval.
- One `R-nn` (or a small group) at a time: implement, build, install, prove it on the device, record it.
- One source per value: each persisted key, intent extra and file name is built and parsed by one function. Content shown together comes from the same record. No fake outcomes.
- Before finishing: install the production build and `device_capture` every approved screen state again, same file names, into the verification folder the objective names. The harness compares them with the approved screens; a material change goes to the operator.

## 6. Build and install rules

- **Signing:** one debug keystore per app at a fixed path outside the build output, reused by every build; never deleted or regenerated. Installs are updates; `SIGNATURE_MISMATCH` means the keystore changed: restore it, never uninstall.
- Use only the toolchain the task provides. Never create emulators, install SDKs, run adb, or edit Gradle/AGP versions of a working project. Report the exact error instead.
- Flutter offline in the sandbox: `references/flutter-sandbox.md`.
- Build errors: fix exactly the reported error, rebuild, repeat. Files of 250 lines or fewer; one file per response.

## 7. Device rules

- See with `device_screen`; act only with `device_tap`, `device_type`, `device_back` on the current observation id. At most 4 screenshots per request.
- `DEVICE_BLOCKED`: `device_back` or `device_launch` once, then stop and report that the operator must act.
- A reported crash: fix the cause in the source; relaunching will crash again.

## 8. Evidence and finish

`VERIFY.md`: `<R-nn> | observation <id> | element line or capture file | pass/fail`. A requirement without an observation id is not verified.
The final reply lists the build command, the VERIFY.md table, unverified ids and why, the `[decided]` lines and known defects. Never call the app finished, polished or production-ready: the harness checks and an independent review decide that.
