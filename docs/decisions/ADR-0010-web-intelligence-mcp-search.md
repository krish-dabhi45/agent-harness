# ADR-0010: Web intelligence: Exa and Parallel hosted MCP replace Brave as the default search

- Status: accepted (maintainer directive "Phase 4 Amendment — Production Web Intelligence", 2026-12-10). Scope: P4.1 search and P4.2 fetch only.
- **Verified:** offline (44 tests replaying recorded real protocol payloads) and live (anonymous smoke tests plus a 20-query evaluation on 2026-12-10).
- **Not verified:** agent tasks with a live model; free-tier limits beyond what was observed.
- Code: `src/agent_harness/web.py` (new), `tools.py` (`web_search`, `web_fetch`; Brave kept as an optional adapter), `ide.py` (shared gateway, grant), `cli.py`, `ide/vscode/extension.js`, `pyproject.toml` (optional extra `web = ["mcp==2.3.0"]`), `uv.lock`.
- Tests: `tests/test_web.py` (offline, MCP-W01–W19), `tests/test_web_live.py` (MCP-W20, opt-in `AGENT_HARNESS_LIVE_WEB=1`), fixtures `tests/fixtures/web/{exa,parallel}.json`.
- Evaluation: `benchmarks/web_eval.py`, evidence in `docs/evidence/phase4-web/`.

## Reference audit (Kilo Code, commit `ab82cc1e44dedcca6280cf30f57e539e9ffa266b`)
Inspected: `packages/core/src/tool/websearch.ts`, `packages/core/src/tool/webfetch.ts`, `packages/opencode/src/tool/websearch.ts`, `packages/opencode/src/tool/mcp-websearch.ts`, `packages/opencode/src/kilocode/tool/websearch-kilo-exa.ts`.
- **Reused (principles):** Exa and Parallel through their hosted MCP servers; read-only tools behind a permission check; bounded response bodies (Kilo: 256 KiB search, 5 MiB fetch); per-call deadlines (25 s search, 30 s fetch); textual-content-only fetch; HTML reduced to text.
- **Not reproduced:**
  - **Provider selection** by `checksum(sessionID) % 2`. Here selection is deterministic: `auto` means Exa, then Parallel.
  - **The Kilo authenticated Exa gateway.**
  - **Sending `session_id` to Parallel.** It is never sent here, nor is `client_model`.
  - **The Exa key in the URL** (`?exaApiKey=`). The documented `x-api-key` header is used instead.
  - **A spoofed browser User-Agent.**
- **Kilo shortcuts replaced:**
  - **No MCP lifecycle:** Kilo sends a single stateless `tools/call`, with no `initialize` or `tools/list`. Its Exa arguments (`type`, `livecrawl`, `contextMaxCharacters`, no `objective`) do not satisfy the schema Exa published on 2026-12-10 (`query` and `objective` required, `additionalProperties: false`).
  - **No destination checks:** `webfetch.ts` has no private-address or DNS-rebinding checks.

## Decisions
1. **Providers and endpoints (fixed, https):**

   | Provider | Endpoint | Allowlisted tools |
   |---|---|---|
   | Exa | `https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa` | `web_search_exa`, `web_fetch_exa` |
   | Parallel | `https://mcp.parallel.ai/mcp?tools=web_search,web_fetch` | `web_search`, `web_fetch` |

   Parallel documents `search.parallel.ai/mcp` as legacy, so the current unified endpoint is used. Any other tool a server lists is ignored. Server tool descriptions and `instructions` are never shown to the model, and `listChanged` notifications cannot register anything.
2. **Transport:** the repository had no MCP support, so the official Python MCP SDK is pinned at 2.3.0 as an optional extra.
   - **Already in the SDK:** protocol negotiation (`2025-11-25` negotiated with both servers), JSON and SSE responses, request correlation, `notifications/cancelled` when a request is abandoned, the SSE event size limit, and redirects followed only within the endpoint's own origin.
   - **Added by the harness:** an overall deadline per call, a 1 MB cap on any MCP HTTP response (JSON bodies included), recording of HTTP error statuses (the SDK reports every status ≥ 400 except 404 as one generic error), argument validation against the discovered `inputSchema` before sending, optional arguments only when the schema declares them, and one reused session per provider held by a background task (verified: 1 `initialize` for N calls).
3. **Search gateway:** `web_search(query, purpose, provider, count≤10)`.
   - **purpose:** `technical` (default), `documentation`, `design_research` or `application_research`. It selects a fixed objective text sent with the query.
   - **provider:** `auto`, `exa`, `parallel`, or `brave` (only when an operator Brave key is configured).
   - **auto:** Exa first, then Parallel. Fallback happens only on `RATE_LIMITED`, `UNAVAILABLE`, `TIMEOUT`, `MALFORMED` or `EMPTY`, only while at least 3 s of the 25 s deadline remain, and only within the per-run query budget (default 30, `AGENT_HARNESS_WEB_BUDGET`). A rate-limited provider is skipped for `Retry-After` (30 s if none, at most 120 s).
   - **Explicit provider:** never falls back. A query is never sent to both providers.
   - **Cache:** results are kept 10 minutes per (provider, purpose, query, count) and reported as cached with their original retrieval time.
4. **Retrieval:** `web_fetch(url, mode, provider, max_chars)`.
   - **direct mode:** an SSRF-safe HTTP GET (plan section 12.1).
     - **Policy:** http/https on default ports only; no credentials in the URL; no secrets in the URL; hostnames must contain a dot and must not be `.local`/`.internal`-style.
     - **Addresses:** every resolved address must be globally routable (loopback, RFC 1918, ULA, link-local, CGNAT, metadata, unspecified and IPv4-mapped forms are rejected). The connection is pinned to the checked address, with `Host` and TLS SNI set to the original name.
     - **Redirects:** each hop is re-validated, at most 5.
     - **Limits:** 5 MiB decoded, 30 s; text content types only; HTML reduced to text with the stdlib parser (no scripts run). It returns status, content type, redirect chain, ETag/Last-Modified, raw and text SHA-256, and a raw-response artifact.
   - **provider mode, or auto after an unusable direct result** (no text, or under 200 characters from HTML): Exa `web_fetch_exa` or Parallel `web_fetch`, labelled `provider_extract`. The same URL policy runs first, so a denied destination is never forwarded.
   - Search excerpts, original HTTP responses and provider extractions are labelled as distinct kinds.
5. **Authentication:** anonymous by default, even when `EXA_API_KEY` / `PARALLEL_API_KEY` are set. A key is used only for providers listed in `AGENT_HARNESS_WEB_AUTH` (Exa: `x-api-key` header; Parallel: `Authorization: Bearer`). It is never put in a URL. Nothing switches to paid use automatically.
6. **Outbound data:** queries over 400 characters, queries containing a likely secret, and queries containing the workspace or home path are refused, never silently rewritten.
7. **Permissions:** the operator grant is unchanged (`web_search: true` in the IDE or service, `--enable-web-search` in the CLI). Brave is no longer required. Package-origin authorization (ADR-0008) is separate.
8. **Provenance:** each result records provider, tool, query, purpose, retrieval time, attempts (with latency), the raw provider response as a run artifact (readable through `history_read` after compaction) and its SHA-256. Fields a provider did not return are omitted; Exa's `Published: N/A` is not reported as a date.
9. **Brave:** kept only as the existing optional adapter (needed by the protected v0.2 test). It is never part of `auto` when an MCP provider is enabled.
10. **Context7 and TinyFish are not added** (evaluation below).

## MCP-W tests (defined here; the amendment named the IDs but no definitions existed in the repository or plan)
| ID | Requirement | Test |
|---|---|---|
| W01 | Protocol negotiation: `initialize` with version and client info, `notifications/initialized`, session id reused | `test_w01_w04_w05_…` |
| W02 | Tool discovery; only allowlisted tools kept; missing tool → provider unavailable | `test_w02_…` |
| W03 | Arguments validated against the discovered schema; undeclared optional args dropped; invalid args never sent | `test_w03_…` |
| W04 / W05 | JSON and SSE response handling with the real recorded payloads | `test_w01_w04_w05_…[json/sse]` |
| W06 / W07 | Concurrent calls correlated on one reused session | `test_w06_w07_…` |
| W08 | Total deadline → TIMEOUT; abandoned request sends `notifications/cancelled` | `test_w08_…` |
| W09 | Response size bound | `test_w09_…` |
| W10 | Fixed https endpoints; cross-origin redirect refused | `test_w10_…` |
| W11 | Rate limit → fallback, provider cooldown | `test_w11_…` |
| W12 / W13 | 5xx, tool errors, empty and malformed (schema-invalid) results → classified, fallback | `test_w12_w13_…`, `test_w13_…` |
| W14 | Explicit provider never falls back; budget enforced before sending | `test_w14_…` |
| W15 | Secrets, local paths and transcript-sized queries refused; no session metadata sent | `test_w15_…` |
| W16 | Anonymous by default; key only with opt-in, as a header | `test_w16_…` |
| W17 | Provenance, raw artifact hash, no invented metadata, cache labelling | `test_w17_…`, `test_parse_exa_…` |
| W18 | Destination policy (20 denied forms incl. IPv6, encoded, DNS→private, mixed answers, metadata), address pinning, redirect re-validation, size and type limits, provider extraction never used for a denied URL | `test_w18_…` (24 cases) |
| W19 | Journaled read-only call; raw result is a run artifact; found and read back via `history_list`/`history_get`/`history_read` | `test_w19_…` |
| W20 | Live anonymous Exa and Parallel search and fetch; auto search; direct fetch | `tests/test_web_live.py` |

## Live observations (2026-12-10, anonymous, Linux, `docs/evidence/phase4-web/`)
- Discovered: Exa `exa-search-server 3.7.0`, Parallel `Parallel MCP`; both negotiated protocol `2025-11-25` and answered with SSE. Schema hashes are in `eval.json`.
- Smoke (`live-smoke.txt`, 3 passed): search with session setup took 1.6 s (Exa) and 2.7 s (Parallel); provider fetch 384 ms (Exa) and 556 ms (Parallel).
- Evaluation (`eval.json`, 20 queries × {exa, parallel, auto}, count 5, 0.5 s apart). Scores are automatic proxies, not human grading:

| | Exa | Parallel | auto |
|---|---|---|---|
| answered | 19/20 (1 × HTTP 503, explicit → no fallback) | 20/20 | 20/20 |
| primary source in top 3 | 0.947* | 0.90 | 0.95* |
| primary share of top 5 | 0.65 | 0.65 | 0.67 |
| version string in a top-3 primary result | 1.0 (3/3) | 1.0 | 0.8** |
| key term in top 3 | 1.0 | 1.0 | 1.0 |
| multi-source items with ≥2 expected domains | 1.0 | 0.67 | 0.67 |
| latency p50 / p95 (warm session) | 506 / 1,632 ms | 1,115 / 1,431 ms | 569 / 2,176 ms |
| est. tokens returned per query (chars/4) | ~1,700 | ~2,400 | ~1,900 |
| fallbacks / rate-limited attempts | 0 / 0 | 0 / 0 | 6 / 6 |

  - \* T4 counted as a miss because the corpus listed `docs.pydantic.dev`; Pydantic's documentation is now on `pydantic.dev/docs`, which is where the results were. The corpus is corrected for future runs; the numbers above are as run.
  - \*\* U3 missed only because the official W3C URL spells the version `WCAG22`.
  - Parallel's debugging misses (D2, D3) returned third-party blogs instead of Stack Overflow or official docs.
  - In the `auto` run, the first 13 queries used Exa. After that, 6 Exa attempts were refused (an HTTP 429 and the resulting cooldown), and all 6 succeeded on Parallel. That run came directly after the 20-query Exa run in the same evaluation. The exact limit was not determined, and neither vendor documents numeric anonymous limits.
- Provider benchmarks are not used as measurements of this harness. Agent task success with research is not measured: it needs live model inference.

## Context7 and TinyFish (evaluated, not integrated)
- **Context7** (`https://mcp.context7.com/mcp`, anonymous, `Context7 4.9.8`; tools `resolve-library-id(libraryName, query)` and `query-docs(libraryId, query, version, language)`):
  - **Results:** on the 5 documentation items, key term 5/5 and version 2/2. That is equal to Exa on those proxies.
  - **Latency:** 3.9–11.3 s per item (resolve 2.1–9.8 s plus docs 1.5–1.8 s), against Exa's 0.5 s median.
  - **Decision:** no demonstrated benefit on this corpus, so it is not integrated. Its `version` parameter is the reason to re-evaluate if version-pinned API lookups fail with the baseline.
- **TinyFish** (`https://agent.tinyfish.ai/mcp`, from its docs):
  - **Access:** requires an account, via OAuth or an API key; anonymous use is not documented.
  - **Images:** it has no image search; `fetch_content` can only list the image links on a fetched page.
  - **Free allowance:** documented free search allowance figures disagree between its pages (12,000 per day versus 500 per hour).
  - **Decision:** not evaluated live (no account) and not integrated. Image discovery was the reason to consider it, and that is not offered.

## Gaps and limits
- No research-driven agent evaluation with a live model and independent grading (blocked on model credentials).
- Anonymous quotas are unknown and can change; this run hit Exa's limit within one evaluation. Sustained use needs an operator key decision (`AGENT_HARNESS_WEB_AUTH`), which may incur cost.
- Exa keyless access needs a direct IPv4 connection (Exa docs); proxied or IPv6-only hosts get 403, which is handled as `UNAVAILABLE` → fallback.
- Direct fetch: no PDF parser, no JavaScript rendering (the browser is Phase 4.3), and no robots.txt handling.
- The plan's "explicit dev-local grant" for private destinations is not implemented: private destinations are always refused.
- Brave remains an optional adapter only.
- The MCP SDK brings server-side packages (starlette, uvicorn, sse-starlette) into the optional `web` extra.
