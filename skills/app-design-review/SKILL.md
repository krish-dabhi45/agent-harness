---
name: app-design-review
description: Evidence-only review of a mobile prototype or app against PRD-1, PRD-2 and DESIGN.md (production also against the approved prototype screenshots) - harness-measured objective checks first, then the eight-dimension rubric where every score cites a capture and an element line, with actionable findings. Load when reviewing or self-checking screens.
license: MIT (see ../LICENSE; adapted from app-factory app-qa sections 7-8 by Krish Dabhi, MIT)
metadata:
  version: 3.3.0
---

# Reviewing an app's design

A finding without evidence is not filed. Evidence is an observation id from `device_screen`, plus the element line or the
screenshot area it refers to. A model's score is judgement, not proof: report it as such.

## 1. Reach every screen and state

For each screen and state in PRD-2's inventory (`SCR-nn` and its states), reach it on the device through the app's own
navigation (or its `/SCR-nn-<state>` launch route), then `device_capture` it (file `SCR-nn-<state>.png`): the result carries the
image, so judge it there (a capture taken earlier: `read_image`, at most 4 per request); `device_screen` gives its elements. A score for a screen you did not see is not filed.
Capture these states as well, when the app has them: empty, filled, selected, error, loading. A screen you cannot reach is a
**major** finding. A control that only announces itself (a "prototype" message, no destination) is a **major** finding.

Environment variations are set by the operator, never by you (no adb): when the operator provides them, capture Home and the
most content-heavy screen in dark appearance and at a large font scale. Each capture record holds the measured environment.

## 2. Objective checks (measured; no judgement)

`device_capture` returns the harness's findings for each screen, computed from the device's own density and system bar
frames: `touch-target` (under 48 dp), `label` (tappable without text or label), `insets` (under a system bar), `overlap`
(covered control), `clipping` (past the screen edge). Never recompute them with an assumed density. Then check:

| Check | Rule | Severity if broken |
|---|---|---|
| O4 required labels | every PRD-1 label for this screen appears in the element list (case ignored) | critical |
| O5 contrast | the design contract (`validate_design`) passes G2/G3; colours on screen come from the tokens | major |
| O6 discoverability | every mandatory `R-nn` mapped to this screen can be reached and used from it as PRD-2 describes | major |
| O7 back | system Back returns to the screen it came from, with data intact | major |
| O8 direction | chevrons and arrows point the way navigation goes | minor |
| O9 assets | each DESIGN.md asset placed on this screen is visible in the capture, in both appearances | major |
| O10 text scale | at the large font scale nothing is clipped or overlapping (only when the operator provided that capture) | major |
| O11 platform | navigation, back, sheets and icons follow the target platform (`android-app-build` references) | major |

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

A visual score needs the image: if the captures were not given to you as image input, the rubric is **blocked**, not scored.
A review by the model that built the screens is a **self-check**; only a review by another model or a human, recorded as such,
is the independent review the release needs. A model-only review never certifies "studio quality".

The independent review is run by the harness, not by you: once the prototype passes the deterministic checks, the reviewer
the operator named scores the captures on seven dimensions (identity and originality, composition, user-journey efficiency,
typography/colour/material, assets, states and motion, platform and accessibility) from 0 to 3, without seeing REVIEW.md. Any
dimension under 2 or a critical finding comes back to you as findings that cite their capture: fix each one, recapture only
those screens, and finish again. Colour share and empty bands are measured and reported, never a pass mark on their own.

Judge each capture as a senior designer would, beside the reference screenshot its DESIGN.md entry names (`reference:`):
- **Hierarchy:** one dominant element; squint at the capture and the main task still stands out.
- **Colour roles:** colour sits on surfaces that mean something (category, state, hero), not only on a label; a screen of one ink on one ground is a finding.
- **Honest content:** every number has its label or unit; nothing shown twice; no raw data copied from the reference.
- **Our words:** no title or label copied from the reference (the capture's `copied-text` finding).
- **Improvement:** the DESIGN.md `improve:` line is visible in the capture; if not, that is a **major** finding.

## 4. Comparison

- **Functional:** every mandatory PRD-1 requirement is present and works. One that is missing without an approved scope
  decision is a **major** finding. The reference's screen count, component count, layout and navigation are not targets.
- **Production against the approved prototype:** compare each production screen with its approved screenshot. A change
  of structure, component or token the approval did not cover is a **major** finding. Pixel differences are regression
  evidence, not a measure of quality.

"Better" must be shown by evidence, never asserted. Acceptable evidence:
- a larger touch target;
- higher contrast;
- fewer steps to a task;
- a state the reference lacks.

## 5. Findings format

One line per finding in `REVIEW.md` beside DESIGN.md (self-check; every capture file appears at least once, `pass | <file> | <what you checked>` when it has no finding) or the file the operator names (independent review):

`<critical|major|minor> | SCR-nn/<state> | <capture file> | <check or dimension> | observed: <what is wrong> | repair: <the change required> | obs <id>`

Fix critical and major findings before finishing (at most the repair rounds the objective allows). Then reinstall,
re-capture the screen and close each finding, citing the new capture file and observation id.
