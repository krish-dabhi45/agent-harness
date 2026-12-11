# ADR-0015 application run: frozen before generation

Frozen 2026-12-11T04:34Z, before any model call for the application run. This is a **feasibility run**, not a registered
A/B 001 trial (operator decision 2026-12-10: there are no blind reviewers yet). Any later change to these files is a recorded amendment.

| Item | Value |
|---|---|
| Task text | `docs/evaluation/adr0015/TASK.md` sha256 `3fe2abec71378bd3287578bc663209194ef3a7a7251d1825acdc687631c42b57` |
| Protected acceptance check | `docs/evaluation/adr0015/acceptance.py` sha256 `31003f615de77c1579ce37c53fafdb4bd4b9fbef258f013bfc94f53442ce9166`. It is outside the agent's workspace and is never shown to the agent; criteria A1-A11. |
| Reference PRD | the PRD produced by `device_audit` of `dev.harness.notes` in conversation 1 of the same CLI session (attached as text) |
| Endpoint / model | openai adapter, openai-chat, https://integrate.api.nvidia.com/v1, thinkingmachines/inkling-2-small |
| Model settings | reasoning effort medium, max output 8192, context window 1048576 (documented), max 4 image parts, line arguments |
| Budget (operator decision 2026-12-10) | 131072 tokens per message, reserved from an estimate before each request (can overshoot; recorded). Total for all live work this sprint: 3,000,000 tokens, failed runs included. "Continue" follow-ups are sent only after a per-message budget or turn stop. At most 12 messages for the application conversation. |
| Per-message limits | max 60 turns, 400 tool calls, 3600 s |
| Execution | sandbox (bubblewrap, no network); read-only grants: Android SDK, JDK 17 |
| Permissions | mode execute; device grant: one device, package com.agentharness.notes, install allowed; `device_install` needs approval (operator answers each prompt) |
| Skills offered | ui-ux-pro-max (tree:c7d15063…), impeccable-native-references (tree:6896c549…); frontend-design is not offered (web-oriented) |
| Device | physical CPH2471 (Android 12) when connected, else the authorized emulator nutri-audit (emulator-5584); whichever is used is recorded |
| Design review | the model-based critique may find defects but certifies nothing. The section 16.1 rubric needs independent human review: BLOCKED until reviewers exist. |

Pre-freeze validation of the check (DETERMINISTIC): a dry run against the reference fixture app on the emulator passed A1 and
A3-A6 (including the real dark-mode luminance check and persistence) and A11. It failed only where the fixture differs
from the task: hint-only fields (A2, A7-A8, A10) and no "Version" text (A9).
