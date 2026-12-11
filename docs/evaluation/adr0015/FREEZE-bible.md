# Bible app run: frozen before generation (2026-12-11T06:41Z)

Feasibility run, not a registered A/B trial. Operator direction (2026-12-11):
- audit both installed Bible apps with the harness, which was done (`docs/evidence/adr0015/bible-audit/`);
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

## Amendment 1 (2026-12-11T07:07Z), before attempt 4

What happened in attempts 1-3:
- The model could not obtain the scripture through web_fetch. It re-sent an identical call (offset 0, without the new find/offset parameters) dozens of times: 623,731, 120,800 and 1,390,392 tokens.
- Harness fixes: web_fetch paging (find/offset/next_offset plus a cache), and a guard that refuses a third identical read-only call in one message.

Changes for attempt 4:
- The operator provides the same Gutenberg file (sha256 0204adae…83c0) in the workspace as `kjv/pg10.txt`, write-protected (`--protect`).
- The task text was changed accordingly; TASK-bible.md sha256 is now `276d645e940afe0fdcbfc015cdf918805f9343d5f1a0b0b764f2429cab69f1b2`. The acceptance check is unchanged.

Budget: the operator removed the cap for this development run (2026-12-11). Per-message reservation is now 1,000,000 tokens and the context window 65,536 (pruning on). Every token is still reported.

## Amendment 2 (2026-12-11T07:23Z), before attempt 5

What happened in attempt 4 (1,985,845 tokens, 69 turns):
- The model spent the whole attempt locating and extracting chapters from kjv/pg10.txt, including the same awk command more than 15 times. It produced no app code.
- The driver process ended while the run was waiting for the model.
- Harness fix: the loop guard now covers every non-device tool, and a file change resets it.

Changes for attempt 5:
- The operator extracted the five chapters deterministically with `benchmarks/kjv_chapters.py`, self-checked against four verses verified from the same file. They are provided as `kjv/chapters/*.txt`, write-protected.
- The model now copies these files instead of extracting them; this is data preparation, not app work.
- TASK-bible.md sha256 is now `c3a9588ddc1f57cd4a3869d682531fd755e37dbe95bbc77f5fb1eeb727f435ca`. The acceptance check is unchanged.
