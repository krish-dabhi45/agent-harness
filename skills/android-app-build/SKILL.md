---
name: android-app-build
description: Build an original native Android app from PRD-1 (functional) and PRD-2 (UX/design) - design directions, an interactive prototype that stops for the operator's design decision, then production on the approved UI, with device evidence for every claim. Load at the start of any app-building task.
license: MIT (see ../LICENSE; rules adapted from app-factory by Krish Dabhi, MIT)
metadata:
  version: 2.1.0
---

# Building an app from two PRDs

The stages are fixed. A stage is done only when its exit check holds. The harness, not you, decides when the prototype is approved.

## 0. Sources of truth

1. **PRD-1** (functional authority): feature IDs, business rules, data, persistence, permissions, states, errors and acceptance criteria. Every mandatory ID is built and proven.
2. **PRD-2** (UX authority): information architecture, navigation graph, screen inventory, states, components, tokens, typography, motion, accessibility. It is *our* design, not any reference's.
3. **TASK.md**, when present: extra mandatory IDs and exact labels.
4. **Your decisions:** anything none of these names goes in DESIGN.md as `[decided: <reason>]` before you write code for it.

Lines marked `UNKNOWN`, `inaccessible` or `Unresolved` stay unknown. Never fill them from memory.
There may be one reference app or many. Audit each granted app with `device_audit` (name it with `app`; one at a time, never two at once); each audit writes `audit/<package>/EVIDENCE.md` and its reference PRDs. With several references, prefix every cited id with its app (`[evidence: <app>:S02, <other>:E07]`) and validate with `prdcheck.sh … --evidence <app>=audit/<package>/EVIDENCE.md` once per app. When the task asks that mandatory means "observed in every reference", add `--mandatory-in-all`.
Functional parity with the references is mandatory for the selected requirements. Their screen count, component count, layout and navigation are not targets. Never copy their colours, icons, artwork, wording of their own content or brand.

## 1. Read cheaply

- `read_file` with line ranges, `search_code`, `list_files`. Never print a large file twice.
- After one read of each PRD, write `NOTES.md`: mandatory IDs, screens and states from PRD-2, unknowns you will not build. Work from NOTES.md after that.
- Large known data (texts, catalogues): copy or convert it with one deterministic command or script. Never retype it and never re-extract it in later turns.

## 2. Stage A: directions (DIRECTIONS.md). Exit: 2-3 directions compared, one recommended

For the main flows, write materially different directions: different hierarchy, navigation model or primary interaction, not only a different palette. Compare them on product fit, information hierarchy, task efficiency, accessibility, platform fit, distinctiveness and build cost. Recommend one and say why. Record the source and usage rights of any visual reference or asset.

Design guidance (`skill_load`, this stage and Stage B only): `ui-ux-pro-max`, `impeccable-native-references` for platform conventions. Avoid generic card grids and decoration without a job.

UI/UX Pro Max search, when the operator grants its package with `--sandbox-read`: `run_command` `python3 <package>/scripts/search.py "<query>" --domain <typography|color|ux|style> --max-results 3`, or `--stack flutter|jetpack-compose`. In DIRECTIONS.md, list each query and the result ids you used; the run journal keeps the full output. Its data leans towards web and landing pages, so drop any result whose platform is Web or whose pattern is a landing-page section, and say you dropped it. A search result is a lead, never a requirement; platform behaviour (navigation, insets, back) follows `impeccable-native-references` and the framework's own documentation.

## 3. Stage B: design contract (DESIGN.md). Exit: every section filled

1. Tokens (light and dark): `token | light hex | dark hex | use`, at least `bg surface surface-alt ink ink-muted brand on-brand accent success danger outline`. Contrast of every pair you use, computed (4.5:1 text, 3:1 large text/icons). The harness recomputes every figure (`agent_harness.design`); a stated figure that is wrong fails the gate.
2. Type scale (5-6 styles), spacing (4 dp grid), shapes, elevation.
3. Components: anatomy, size (targets at least 48×48 dp), states, content-description rule.
4. Screens: components top to bottom, each screen citing the PRD-2 screen and the PRD-1 IDs it serves.
5. Motion (300 ms or less; reduced motion = none), empty/loading/error text, system insets (status bar and gesture/navigation bar).
6. Coverage: every mandatory PRD-1 ID mapped to a screen, state or background behaviour.

## 4. Stage C: interactive prototype. Exit: every screen/state captured, then STOP

- Build in the target framework, so production keeps these components and screens.
- Realistic fixture data; every prototype-only behaviour is labelled in code (`// PROTOTYPE:`) and listed in `LIMITATIONS.md`.
- All approved-scope screens and navigation work by tapping. A static image is not a prototype.
- Navigation bars sit in their safe region (above the gesture/navigation bar), not under the content and not mid-screen.
- Build, install, walk every major journey, and capture each screen and state with `device_screen` (`screenshot: true`) into the screenshots folder the objective names. Write `PROTOTYPE.md`: screen/state inventory → screenshot file → PRD-2 screen → PRD-1 IDs.
- Objective checks per screen: touch targets, labels, nothing clipped or under the system bars, contrast as computed.
- If image input is not available to you, say that visual review is blocked. Never claim to have judged a screenshot you did not see.
- Then finish your reply. The harness freezes PRD-1, PRD-2, DESIGN.md, the prototype and its screenshots and waits for the operator. Do not start production logic in this stage.

## 5. Stage D: production (only after the harness says APPROVED)

- Keep the approved components, screens and navigation. Replace fixture data and every `PROTOTYPE:` item with real state, persistence and logic. Never discard and regenerate the approved UI.
- Do not edit PRD-1, PRD-2, DESIGN.md or the approved screenshots: a change voids the approval and stops the run for a new review.
- One PRD-1 ID (or a small group) at a time: implement, build, install, prove it on the device, record it.
- One source per value: each persisted key, intent extra and file name is built and parsed by one function. Content shown together (a reference and its text, a question and its answer) comes from the same record.
- No fake outcomes: a button that "plays audio" starts playback; a quiz answer is computed from the content.

## 6. Build and install rules

- **Signing:** one debug keystore per app, created once at a fixed path outside the build output (for example `signing/debug.keystore`), reused by every build. A build script must never delete or regenerate it.
- Installs are updates (`device_install`); app data must survive them. `SIGNATURE_MISMATCH` means the keystore changed: restore it. Never uninstall to get around it; a clean install is the operator's decision.
- Use only the toolchain the task provides. If the build or the device fails, report the exact error. Never create emulators, install SDKs or toolchains, or run adb yourself.
- **Flutter (offline, in the sandbox):** the operator grants `~/flutter` and `~/.pub-cache` as `--sandbox-overlay` and `~/.gradle`, the Android SDK and the JDK as `--sandbox-read`. There is no network: use only packages already in the pub cache, and never add a dependency the cache lacks (report it instead). The build script exports `ANDROID_USER_HOME=$PWD/.android` (the debug keystore then stays in the workspace; inside the sandbox `$HOME` is new for every command, so without it every build gets a new signing key and no update installs), `GRADLE_USER_HOME=$PWD/.gradle-home`, `GRADLE_RO_DEP_CACHE=<the operator's absolute .gradle/caches path>` (inside the sandbox `$HOME` is `/tmp/home`, so write absolute paths) and `GRADLE_OPTS='-Xmx64m -XX:+UseSerialGC'`. It points `android/gradle/wrapper/gradle-wrapper.properties` `distributionUrl` at the cached local Gradle zip the task names, and keeps `android/gradle.properties` at `org.gradle.jvmargs=-Xmx640m -XX:MaxMetaspaceSize=320m -XX:ReservedCodeCacheSize=128m -XX:+UseSerialGC -XX:TieredStopAtLevel=1`, `kotlin.compiler.execution.strategy=in-process` and `org.gradle.daemon=false`, because the sandbox allows 2 GB of memory in total. Then `flutter pub get --offline` and `flutter build apk --debug`.
- Build errors: fix exactly the reported error, rebuild, repeat. Do not rewrite working files.
- Output limit: files of 250 lines or fewer; write larger files in parts. One file per response.

## 7. Device rules

- See with `device_screen`; act only with `device_tap`, `device_type`, `device_back` on the current observation id.
- At most 4 screenshots per request, only when judging appearance.
- `DEVICE_BLOCKED`: try `device_back` or `device_launch` once, then stop and report that the operator must act. Never sleep and retry.
- A reported crash: fix the cause in the source; relaunching will crash again.

## 8. Evidence and finish

`VERIFY.md`: `<ID> | observation <id> | element line or screenshot that shows it | pass/fail`. A requirement without an observation id is not verified.

The final reply lists the build command, the VERIFY.md table, unverified IDs and why, the `[decided]` lines and the known defects. Never call the app finished, polished or production-ready: the protected checks and an independent review decide that.
