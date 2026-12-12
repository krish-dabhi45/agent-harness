---
name: app-design-review
description: Evidence-only review of a built Android app's UI against its DESIGN.md, TASK.md and the reference PRD's Screen design - objective checks first, then a scored rubric where every score cites a screenshot and an element line. Load when reviewing or self-checking screens.
license: MIT (see ../LICENSE; adapted from app-factory app-qa sections 7-8 by Krish Dabhi, MIT)
metadata:
  version: 1.0.0
---

# Reviewing an app's design

A finding without evidence is not filed. Evidence is an observation id from `device_screen`, plus the element line or the
screenshot area it refers to. A model's score is judgement, not proof: report it as such.

## 1. Reach every screen and state

For each screen in DESIGN.md §6, reach it on the device through the app's own navigation, then capture it with
`device_screen` and `screenshot: true`. Capture these states as well, when the app has them:
- empty, for example no bookmarks;
- filled;
- selected or checked;
- error.

A screen you cannot reach is a **major** finding.

## 2. Objective checks (from the element list; no judgement)

Check each of these per screen and record the result:

| Check | Rule | Severity if broken |
|---|---|---|
| O1 touch target | every clickable element is at least 48×48 dp. px ÷ (density ÷ 160); CPH2471 has density 320, so ÷ 2 | major |
| O2 label | every clickable element has text or a content description | major |
| O3 inside the screen | no element's bounds extend past the screen width or under the system bars | major |
| O4 required labels | every TASK label for this screen appears in the element list (case ignored) | critical |
| O5 contrast | each text/background token pair in DESIGN.md is at least 4.5:1 (body) or 3:1 (large text, icons); compute it from the hex values | major |
| O6 parity | every row of DESIGN.md's parity table marked same or better is present on the device | major |
| O7 back | Back from this screen returns to the screen it came from, with data intact | major |
| O8 direction | forward chevrons and arrows point the way navigation goes; check the screenshot | minor |

## 3. Rubric (judgement, each score with evidence)

Score each dimension from 1 to 5. Every score cites at least one observation id and the specific thing seen, for
example "obs 3f2a… home: three progress tiles share one row, 104 dp each, labels below the numbers".

1. Information hierarchy and navigation
2. Visual coherence and spacing: the 4 dp grid, one side margin, consistent card radius
3. Originality: not a recolour of the reference, and not a generic template
4. Typography and contrast
5. Responsive layout: nothing clipped, long text wraps
6. Interaction feedback, motion and reduced motion
7. Accessibility: labels, targets, focus order
8. Empty, loading and error states

**Pass:**
- mean score of at least 4.0;
- every dimension at least 3;
- no open critical or major finding.

A model-only review cannot certify "studio quality". Say that an independent human review is required.

## 4. Comparison with the reference

Use the PRD's `## Screen design` blocks (`D<nn>`) to compare. For each reference screen, compare the component kinds
and their count:
- navigation bars and their items;
- cards and grids;
- primary actions;
- progress indicators.

A reference capability that the app omits without a `[decided]` line in DESIGN.md is a **major** finding.

"Better" must be shown by evidence, never asserted. Acceptable evidence:
- a larger touch target;
- higher contrast;
- fewer steps to a task;
- a state the reference lacks.

## 5. Findings format

Write one line per finding in `REVIEW.md`:

`<critical|major|minor> | <screen> | <check or dimension> | <what is wrong> | obs <id> | <fix>`

Fix critical and major findings before finishing. Then reinstall, re-capture the screen and close each finding, citing
the new observation id.
