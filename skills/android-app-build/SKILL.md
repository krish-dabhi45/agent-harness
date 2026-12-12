---
name: android-app-build
description: Build an original native Android app from TASK.md and an audit PRD.md (with its Screen design section) without inventing requirements - design contract first, one rendered screen before the rest, device evidence for every claim. Load at the start of any app-building task.
license: MIT (see ../LICENSE; rules adapted from app-factory by Krish Dabhi, MIT)
metadata:
  version: 1.0.0
---

# Building an app from a PRD

Every line is a requirement. The order of stages is fixed. A stage is done only when its exit check holds.

## 0. Sources of truth (read these first, nothing else decides scope)

1. **TASK.md** holds the mandatory requirements, with IDs (B1, B2, …) and exact visible labels. Every ID is built.
2. **PRD.md** holds the reference app as audited.
   - `## Screen design` gives the structure of each reference screen, as `D<nn>` blocks: components, sizes in dp, layout, and the visual tone.
   - `## Functional requirements` and `## Acceptance criteria` give the behaviour.
   - Lines tagged `inaccessible` or listed under `Unresolved behavior` are unknown. Never fill them from memory.
3. **Your own decisions.** Anything that is in neither file is written in DESIGN.md as `[decided: <reason>]`, before you write code for it.

Never add a screen, feature, setting or text that none of the three names. Never copy the reference app's colours, icons, illustrations, wording of its own content, or brand. Its structure and information hierarchy are the bar to meet or beat, not to trace.

## 1. Read the inputs cheaply

- Use `read_file` with line ranges, `search_code` and `list_files`. Never print a whole large file twice.
- After reading PRD.md once, write `NOTES.md` with:
  - the TASK IDs;
  - every D-id, its screen, and its 3-8 main components;
  - the unknowns you will not build.

  From then on, work from NOTES.md.
- Copy data files exactly as the task says (for example `cp` through `run_command`). Never retype data.

## 2. Stage A: design contract (DESIGN.md). Exit: every section below is filled in

Load `ui-ux-pro-max` and `impeccable-native-references` with `skill_load` **in this stage only**. Read only the parts you need: palette, typography, component and accessibility guidance.

DESIGN.md has exactly these sections:

1. **Positioning:** 2-3 sentences on who the app serves and the one main job of each screen.
2. **Tokens** (light and dark): a table `token | light hex | dark hex | use`, with at least these tokens:
   - `bg`, `surface`, `surface-alt`, `ink`, `ink-muted`, `brand`, `on-brand`, `accent`, `success`, `danger`, `outline`.

   For every text/background pair you use, write the contrast ratio: at least 4.5:1 for body text, at least 3:1 for large text and icons. Compute it; do not estimate.
3. **Type scale:** 5-6 named styles (display, title, headline, body, label, caption), each with sp, weight and line height.
4. **Spacing and shape:** a 4 dp grid with the values you use (for example 4, 8, 12, 16, 24, 32), screen side margin, card radius, button radius and elevation.
5. **Components:** one entry per component, each with:
   - its anatomy;
   - its size in dp (touch targets at least 48×48 dp);
   - its states: default, pressed, disabled, selected, focused;
   - its content description rule.

   Include at least: app bar, bottom navigation (if the reference has one or you decide one), card, list row, primary button, secondary button, chip, icon button, progress indicator, empty state, error state.
6. **Screens:** for each screen you build, the components top to bottom, with sizes. Each screen lists the PRD `D<nn>` it answers, or `[decided]`. Then a parity table:

   ```
   | reference component (D-id line) | our component | same / better / omitted [decided: why] |
   ```

   Every reference navigation structure (bottom bar, tabs, app bar actions) has a row.
7. **Motion:**
   - durations of 300 ms or less;
   - what animates and why;
   - the reduced-motion behaviour (`Settings.Global.ANIMATOR_DURATION_SCALE == 0`: no animation).
8. **States:** the empty, loading and error text for every list and screen that loads data.
9. **Coverage:** every TASK ID mapped to the screen and component that satisfies it.

## 3. Stage B: one screen rendered before the rest. Exit: screenshot reviewed, defects fixed

1. Write the shared UI code first:
   - colours in `res/values/colors.xml` and `res/values-night/colors.xml` (tokens only);
   - spacing and sizes in `res/values/dimens.xml`;
   - one `Ui.java` (or `ui/` package) that builds every component from DESIGN.md §5.

   Screens never contain hex colours or literal sizes; they call `Ui` and read resources.
2. Build Home (the first screen) completely, then build, install, launch, and take `device_screen` with `screenshot: true`.
3. Review that screenshot against DESIGN.md §6 and `app-design-review`'s objective checks:
   - targets of at least 48 dp, from the bounds in `device_screen`;
   - no clipped or overlapping text;
   - the hierarchy reads in the intended order;
   - contrast as computed.

   Fix every defect before building another screen. A major visual problem found here is cheaper than on the last screen.

## 4. Stage C: remaining screens, one at a time. Exit for each: its TASK IDs proven on the device

For each screen, in this order:
1. Write its code.
2. Build.
3. Install (approval).
4. Launch and navigate to it with `device_tap`.
5. Read it with `device_screen`.
6. Check every TASK ID it covers. Then go Back and check that the previous screen is intact.

Record each proof in `VERIFY.md` as:
`B3 | observation <id> | element line that shows it | pass/fail`

A requirement without an observation id is **not verified**. Never write "verified" for it.

## 5. Writing code without losing it

- **Output limit:** a response that is too long is cut and discarded, so none of its tool calls run. Keep files at 250 lines or fewer. Write a larger file in parts: `write_file` the first part, then `edit_file` to append. One file per response.
- **One source per value:** every persisted key, intent extra, preference name and file name is produced by exactly one function in one class (for example `Store.chapterKey(book, chapter)`, with its parser `Store.parseKey(key)` beside it). Every reader calls those functions.

  Before finishing, `search_code` for each literal separator and key prefix. Any second construction or parse elsewhere is a defect.

  ADR-0015 shipped a bookmark list that stored "John 3" and parsed it on "-".
- **Directions:** icons that point (chevrons, arrows) are checked in the screenshot. A list row's forward chevron points right in LTR.
- **Build errors:** fix exactly the error the compiler printed, rebuild, and repeat. Do not rewrite working files.
- After any edit, re-read only the changed range.

## 6. Device rules

- Use `device_screen` to see; act only through `device_tap`, `device_type` and `device_back` on the current observation id.
- Request a screenshot only when judging appearance: at most 4 images per request.
- A `DEVICE_BLOCKED` result means a lock screen or system window. Try `device_back` or `device_launch` once. If it stays, stop and report that the operator must unlock the device. Never wait and retry, and never use `sleep`.
- Never interact with another app.

## 7. Finish

Run the build one last time, install, and walk every TASK ID again with `device_screen`.

The final reply contains:
- the files and the build command;
- the VERIFY.md table;
- the requirements not verified, and why;
- the `[decided]` lines;
- the known defects.

Never call the app finished, polished or production-ready. State what the evidence shows.
