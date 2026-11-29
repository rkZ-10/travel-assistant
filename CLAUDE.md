# travel-assistant — Claude Code Context

Personal AI assistant for Indian domestic flights: live fare search, fare-rule and passenger-rights
answers with citations, saved preferences, and an eval suite. It's a portfolio project showing MCP
server design, RAG, agent construction and evals. Full docs are in `docs/` (start with
`docs/README.md`; `docs/repo-map.md` explains every file, `docs/development.md` the workflow).
**Keep this file and `docs/` up to date when you change behaviour.**

## Status (2026-10-16)
- [x] MCP server: search (SerpApi Google Flights), status (AirLabs, optional: tools registered only with a key), booking options, policy index build (build_policy_index), 10 tools (8 without AirLabs)
- [x] RAG: airline + DGCA policies, hybrid retrieval, freshness and block-page checks
- [x] Preferences: get/update tools, approval-gated writes
- [x] Agent: Claude Agent SDK planner with code-enforced guardrails and traces
- [x] Evals: 23 cases, deterministic checks incl. ₹ grounding. Latest 2026-10-04: sonnet 22/22 default, 23/23 with --include-heavy (haiku last measured 15/18 on 2026-10-03b) (evals/baselines/README.md)
- [x] Post-baseline fixes: prompt hardening (prefs line, required DGCA call, exact arithmetic), max_price drops unpriced/over-budget + notes. Re-run done (sonnet 18/18)
- [x] React chat UI (ui/) + FastAPI WebSocket backend (travel-agent web) with live tool activity
- [x] Preferences panel (direct edit via REST → MCP bridge); flight cards grounded in search results (by flight number or booking_token), booking redirect to seller (get_booking_options on click only), expiry countdowns
- [x] Web UI Claude access: detects local Claude login, else bring-your-own API key (auth.py, Auth.tsx); key-only mode
- [x] Optional Kafka event stream (docs/kafka.md, decision 17): agent.events/agent.runs/DLQ, fail-open producer, consumers trace-writer, eval-scorer (+ travel-eval --from-kafka), quota-tally, events tail; kafka init/status/lag/dlq
- [x] Publish the MCP server as `india-flights-mcp` (docs/publishing.md, decision 18): 0.1.0 released 2026-11-29 on
      PyPI, the MCP Registry (io.github.rkZ-10/india-flights-mcp) and GitHub release v0.1.0 (.mcpb). Owner runs every
      upload; "Releasing the next version" checklist in docs/publishing.md
- [ ] Release 0.1.1 (built, not uploaded): bundle run mode for tool hints, checkout-only DGCA note, ingest
      "read from file" / "not saved", tests isolated from real data folders,
      build_policy_index tool (background ingest; closes the bundle's no-uv gap)
- [ ] Host travel-mcp as a remote Claude connector so others use it on their own subscription ("option 1")
- [ ] Run scripts/probe_booking.py to confirm airline-direct sellers; use booking fare types in answers
- [x] IX/SG/9I policy sources (IX + SpiceJet = manual saves: robots.txt / JS / empty fetch); ingest honours robots.txt
- [ ] 2026 DGCA refund CAR (manual PDF); Star Air / Fly91 sources
- [ ] Booking via sandbox BookingProvider (no bookable API for individuals in India)

## Layout
```
mcp-server/   travel_mcp: server.py (tools), providers/ (serpapi, airlabs, base CachedHTTP),
              guidance.py (what MCP clients are told), cache.py (SQLite TTL + quota), preferences.py, models.py, rag/ (extract, chunk,
              ingest, index, build (ingest routine + background builder), save_pages, cli). CLIs: india-flights-mcp (= travel-mcp), travel-rag
rag/          manual/ + snapshots/ (gitignored captured pages); the source list is package data:
              mcp-server/src/travel_mcp/rag/sources.yaml
agent/        travel_agent: runner.py, guard.py, hooks.py (guard+timing+events), activity.py (labels),
              prompts.py, trace.py, web.py (FastAPI WS + REST), ui_tools.py (show_flight_cards, web mode),
              mcp_bridge.py (direct MCP client for UI actions), cli.py, evals/, kafka/ (optional event stream:
              envelope, scrub, producer, consumer loop, trace_writer, eval_scorer, quota_tally, tail, admin).
              CLIs: travel-agent, travel-eval
ui/           React 19 + Vite + TS + Tailwind v4 chat; state.ts reducer (vitest); dist/ + node_modules gitignored
evals/        cases.yaml; results/ (gitignored); baselines/ (committed summaries)
docs/         architecture, repo-map, development, mcp-server, rag, agent, ui, evals, kafka, decisions, setup, operations, roadmap
docker-compose.kafka.yml   optional local broker (apache/kafka:4.3.1, KRaft, 127.0.0.1:9092)
.data/        (gitignored) API cache/quota, policies.sqlite3, models/, preferences.json, agent_runs/, kafka_runs/, kafka_scores/
```

## Key facts and constraints
- Python 3.12 on Windows (package needs >=3.12). `uv` is run as `python -m uv`. Repo enforces LF (`.gitattributes`).
- MCP SDK **v2**: `from mcp.server.mcpserver import MCPServer` (FastMCP was renamed); `mcp.Client` for in-memory tests.
- SerpApi free plan ~250/month; AirLabs 1,000/month, **free key expires 2026-10-30**; AirLabs schedules cover ~12 h only.
- Quota guard stops at 90 % of each budget. Cache: search 20 min (24 h in evals), status 5 min.
- Duffel/Amadeus/Skyscanner aren't usable (see docs/decisions.md). Booking deferred.
- Two modes (config.py): checkout = `<repo>/.data`, `<repo>/rag`, `.env`; installed from a wheel = platformdirs
  user data dir, `<data dir>/rag`, keys from the client's env. PyPI name `india-flights-mcp`; commands and
  import package stay `travel-mcp` / `travel-rag` / `travel_mcp`, plus an `india-flights-mcp` alias so `uvx india-flights-mcp`
  works. Version lives only in pyproject.toml. mcp-server/README.md is the PyPI page: absolute links only (test).
- IndiGo and Air India block non-browser clients: their pages are **saved manually** to
  rag/manual/ (sources have both `url` and `file`). Don't add browser-spoofing headers.
- RAG: FTS5 + fastembed `BAAI/bge-small-en-v1.5` (cached in .data/models) + RRF. Bump
  `EXTRACTOR_VERSION` in rag/extract.py when extraction output changes.
- DGCA CAR M-II in the index is the 2019 version, flagged superseded (revised 26 Mar 2026).
- Agent auth: Claude Code login by default (counts toward plan usage; printed cost is an estimate);
  optional `ANTHROPIC_API_KEY`. The user doesn't want pay-as-you-go spend.
- Kafka is optional: off unless `KAFKA_BOOTSTRAP` is set (use `127.0.0.1:9092`, not localhost); client
  `confluent-kafka` in the `kafka` extra, imported lazily via kafka/common.py. The producer fails open
  (never blocks or raises; CLIs flush ≤2 s on exit). At-least-once + idempotent consumers; never
  claim exactly-once or quote throughput (one user). Scrub everything published; never publish typed keys.
  The Kafka sink is chained after on_event; web.py is unchanged. run_id = UUID4 in the envelope only.
- Web UI auth (auth.py): typed key > .env key > detected Claude login. Claude login only for the
  local owner; `TRAVEL_WEB_KEY_ONLY=1` for anything others can reach (Agent SDK terms: no
  claude.ai login for third parties). Typed keys: memory only, never logged/echoed/saved.

## Conventions
- Secrets only in `.env` (CRLF-tolerant loading). Never commit `.env`, snapshots, manual saves, or .data.
- **robots.txt first, always.** Any request to an outside site, including one-off probes and diagnostics,
  checks that site's robots.txt first (for our token `india-flights-mcp` and for `*`). Treat the URL as
  **disallowed** when robots.txt is unreachable, times out or answers 5xx; a 4xx means the site has no robots.txt
  (RFC 9309: no rules). A disallowed URL isn't requested, not even once to "see what happens". `rag/ingest.py`
  `robots_refusal()` implements this for ingest.
  **Narrow exemption:** package tools (pip, uv, twine, npm, mcp-publisher) may use a package registry's documented
  install and upload APIs even where robots.txt disallows them: PyPI's and TestPyPI's `/simple/` (install) and
  `/legacy/` (upload), and the MCP Registry API. robots.txt governs crawlers, and these are the registries' own client
  endpoints. Everything else still follows the rule, including browsing or scraping registry web pages (project
  pages, search, the JSON API where disallowed).
- All HTTP goes through `providers/base.py` `CachedHTTP`. Validate inputs before spending quota.
- Tool outputs are compact Pydantic models; anticipated failures raise `ToolError`.
- Tests never hit live APIs: httpx.MockTransport, recorded fixtures (scrub keys and IP/geo data),
  a fake embedder for RAG. mcp-server's conftest.py points TRAVEL_MCP_DATA_DIR / _RAG_DIR at a temp folder
  before importing travel_mcp, so tests never write to the real data or policy pages folders.
- Agent guardrails live in code (guard.py PreToolUse hook), not only the prompt. Any write
  (preferences now, booking later) needs explicit user approval.
- The agent reaches the server only over MCP; never import travel_mcp from travel_agent.
- Web backend binds 127.0.0.1 and checks Origin on WebSocket and REST; keep it local-only.
- Cards: agent passes flight numbers (or booking_tokens) only; backend fills facts from recorded search results. Agent may never call get_booking_options (AGENT_DENIED); links fetched on user click only.
- Commit messages end with the Co-Authored-By / Claude-Session lines when Claude commits.

## Commands
```powershell
cd mcp-server; python -m uv run pytest                       # 158 tests
python -m uv run travel-rag ingest | sources | query "..." | save-pages [--all|--only ID] [--no-ingest]
cd ..\agent;   python -m uv run pytest                       # 110 tests (+3 skipped: live, 2 need the kafka extra)
python -m uv run travel-agent ask "..." -v | chat | web [--open]
cd ..\ui; npm install; npm run build | npm run dev (proxy to :8765) | npm test   # 8 tests
python -m uv run travel-eval [--model haiku] [--only id] [--repeat n] [--include-heavy] [--rescore <run-dir>] [--from-kafka]
# Optional Kafka (docs/kafka.md)
docker compose -f docker-compose.kafka.yml up -d; python -m uv sync --extra dev --extra kafka
$env:KAFKA_BOOTSTRAP="127.0.0.1:9092"; python -m uv run pytest -m kafka   # 6 broker tests
python -m uv run travel-agent kafka init | status | lag | dlq | consume <trace-writer|eval-scorer|quota-tally>
python -m uv run travel-agent events tail [--run-id ID] [--from-beginning]
```
