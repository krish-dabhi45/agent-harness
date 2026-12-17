# DESIGN
## Creative brief
- product identity: a pocket ledger for one person's daily spending, where the month's total is the first thing read
- primary user goals: record an expense in under ten seconds and see how much of the month's budget is left
- emotional goal: relief at a glance that spending is under control, with overspending flagged without alarm
- central visual idea: each category owns a colour field, so the list reads as coloured bands of where money went
- visual metaphor: a paper receipt roll whose printed bands thicken as a category grows through the month
- interaction signature: a single floating add button that opens straight onto the amount keypad with today preselected
- negative patterns: no grey card stacks, no purple gradient dashboard, no chart that hides the total behind a tap

## Visual language
- personality: calm and exact, a ledger that never shouts, money in tabular figures
- colour: neutral paper surfaces with one green brand for confirmed money and red only for overspend
- typography: a tabular-figure sans for amounts at display size, regular weight for labels
- iconography: outlined category glyphs from one icon library at 24 dp, filled only when selected
- imagery: one original empty-state illustration on SCR-01/empty, nothing decorative elsewhere
- composition: the month total dominates the top third, the list below it, the add action bottom right
- density: comfortable rows of 64 dp so amounts scan in one column
- feedback: a saved expense slides into the list top with a brief highlight of its row
- motion: 200 ms ease-out transitions, none when the system asks to reduce motion
## 1. Tokens
| bg | #FAFAFA | #121212 | use |
| surface | #FFFFFF | #1E1E1E | use |
| surface-alt | #F5F5F5 | #2A2A2A | use |
| ink | #1D1D1D | #E8E8E8 | use |
| ink-muted | #666666 | #AAAAAA | use |
| brand | #2E7D32 | #81C784 | use |
| on-brand | #FFFFFF | #1D1D1D | use |
| accent | #C62828 | #EF9A9A | use |
| success | #2E7D32 | #81C784 | use |
| danger | #C62828 | #EF9A9A | use |
| outline | #767676 | #8A8A8A | use |
## 4. Screens
- SCR-01 Expenses (R-01, R-02): reference: ref:D01; improve: the month total is a small label among equal rows -> a large total heads the screen; hierarchy: month total first, category totals second, the list third
- SCR-02 Add expense (R-01): reference: none (new screen); improve: entry starts on an empty form with no default -> the amount field is focused with today preset; hierarchy: the amount field first, category chips second, Save last
## Assets
| id | purpose | placement | format | source | licence | path | sha256 | theme | a11y |
{assets}
## Motion
| M-01 | add button tapped | the keypad sheet rises from the button so the entry feels attached to it | 200 | sheet appears without movement |
| M-02 | expense saved | the new row slides into its day group and the month total counts to the new value | 150-250 | row and total update in place |

## 6. Coverage
| R-01 | SCR-02 |
| R-02 | SCR-01, BG-01 |
