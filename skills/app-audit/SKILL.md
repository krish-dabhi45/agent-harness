---
name: app-audit
description: Audit an authorized reference Android app with device_audit and judge the resulting PRD - coverage of every screen and state, the Screen design section, unknowns kept as unknowns, never a fact without device evidence. Load before calling device_audit.
license: MIT (see ../LICENSE; adapted from app-factory app-dev-without-prd audit rules by Krish Dabhi, MIT)
metadata:
  version: 1.2.0
---

# Auditing a reference app

Report only what the device showed. What the device did not show is "not observed" or "inaccessible". It is never
guessed, never filled from general knowledge of similar apps, and never taken from the app's store page as fact.

## 1. Safety

- Before calling `device_audit`, the phone is offline if the app shows ads. The operator decides this; ask if it is
  unknown.
- Never tap these, and never ask the explorer to:
  - ads;
  - sign-in or account creation;
  - purchases or subscriptions;
  - share, send or rate actions.
- Only the granted package is explored. Another app in front is never touched.

## 2. Run

1. Call `device_audit` with `max_steps` of at least 300 and `max_seconds` of at least 1500.
2. If it stops with status `blocked` or `budget_exhausted`, call it again with the same `audit_id`. That resumes it.
   `max_steps` and `max_seconds` are totals for the whole audit, so a resume after `budget_exhausted` passes larger values
   (for example 250 more steps and 1500 more seconds than already used).
3. Stop when one of these holds:
   - two consecutive resumes add no new screen or state;
   - the status is `completed`.

## 3. Judge the PRD it returns (`prd_problems` must be empty; that alone is not enough)

Check each item and write the result in `AUDIT-REVIEW.md`:

| Check | Rule |
|---|---|
| Screens | Every screen in `Screen specifications` has at least one `D<nn>` block in `Screen design`. |
| Distinct states | Screens that host several views (tabs, bottom navigation) have one `D<nn>` per view. A view reachable from a bottom bar item but missing is a coverage gap. |
| Components | Each `D<nn>` names its navigation bars, cards, grids, primary actions and progress indicators, with sizes in dp. If sizes are in px, the audit predates density capture: re-audit. |
| Unknowns | Every `inaccessible` item and every `Unresolved behavior` line stays an unknown. List the ones that matter for the product's main job. |
| Requirements | Functional requirements and acceptance criteria describe behaviour that changes what the user sees. "No visible change" lines are not requirements. |
| Main job | Name the 2-4 journeys that make up the app's main job, for example prayer → Amen → result, or Bible → book → chapter → read. State which of them the audit reached end to end and which it did not. |

## 3a. Look at the reference as a designer

The audit result attaches `audit/<package>/screens/SHEET-1.png`: every screen design numbered by its `D-nn`. `read_image` the
other sheets, and the full screenshot of each main-journey screen (`REFERENCE-PRD-2.md` names it under its `D-nn` block).
Add to `AUDIT-REVIEW.md`, per main-journey screen: `D-nn | job | works: <function to keep> | fails: <what is wrong, as seen>`.
Describe only what the image shows; this feeds the `reference:` and `improve:` lines of DESIGN.md.

## 4. Report

Reply with:
- the audit id and status;
- screens and states;
- the coverage gaps from section 3;
- the main journeys reached and not reached;
- the path of the PRD artifact.

Never describe a screen the audit did not reach.

## 5. What the audit feeds

The reference PRD's `S`, `E` and `D<nn>` ids are **evidence** ids. The target PRD-1 (`R-nn`) and PRD-2 (`SCR-nn`, `BG-nn`)
cite them; they never become the target's own ids. The reference's measured tone, density and components inform what the
product must do, not how ours looks: its colours, icons, illustrations and wording are never copied into DESIGN.md or the app.
