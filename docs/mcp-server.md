# MCP server (`mcp-server/`, package `travel_mcp`)

Python, MCP SDK **v2** (`from mcp.server.mcpserver import MCPServer`; v2 renamed `FastMCP`), stdio transport.

## Tools

| Tool | Backed by | Notes |
|---|---|---|
| `search_flights` | SerpApi Google Flights | One-way or round trip; class, nonstop, max price, airlines, sort; INR, `gl=in`. Returns ≤ `limit` compact itineraries, price insights, a Google Flights link, and `notes`. With `max_price`, unpriced or over-budget itineraries are dropped, because Google returns those instead of an empty list, and a note says when nothing fits |
| `get_flight_status` | AirLabs `/schedules` | **Only registered when `AIRLABS_API_KEY` is set.** Next ~12 h only. Codeshare numbers resolve to the operating flight |
| `get_route_departures` | AirLabs `/schedules` | **Only registered when `AIRLABS_API_KEY` is set.** Route departures in the next ~12 h, one row per operating flight |
| `get_api_usage` | local | Calls used this month against each provider's budget |
| `search_policies` | local index | RAG over airline and DGCA pages, plus `coverage` (which asked-about airlines are indexed); see [rag.md](rag.md) |
| `list_policy_sources` | local | `{index_build, sources}`: each source, whether it's indexed (and how to add it), fetch dates, age, stale warnings; plus the latest `build_policy_index` run (idle / running and its phase / done with a summary / failed with why) |
| `build_policy_index` | the sources in `sources.yaml` | Runs `travel-rag ingest`'s routine (`rag/build.py`) in a background thread and returns at once. One run at a time: a second call reports the one in progress. Only parameter: `refresh`. Annotated `open_world_hint=True, read_only_hint=False, destructive_hint=False`. Searches keep using the previous index (the build uses its own SQLite connection; the server's index reloads when it's done) |
| `get_travel_preferences` | local | Saved defaults |
| `update_travel_preferences` | local | Partial update, `clear` to reset, validated, change log kept |
| `get_booking_options` | SerpApi (booking token) | Sellers (airline direct first), fare types with prices, and the redirect URL plus form data for one itinerary. Costs 1 search, so it's meant for user clicks. Links last about 10 min |

All read tools are annotated `read_only_hint`. The writes are `update_travel_preferences` and `build_policy_index`.
The agent may call neither without approval: it's denied `build_policy_index` outright (`guard.py`), since the owner
builds the index with `travel-rag ingest`.

**AirLabs is an optional extra.** `build_server` registers `get_flight_status` and `get_route_departures` only when
`AIRLABS_API_KEY` is set. Without it the server offers 8 tools, and the instructions (`guidance.instructions(False)`)
drop the status lines and tell the model live status isn't available, so it says so instead of guessing.
`get_api_usage` still lists AirLabs as `configured: false`. SerpApi stays required for the search tools, which return
a missing-key message when called without it.
Search results carry `fetched_at` (kept on cache hits) and `links_valid_minutes` (30), which the UI
uses for expiry messaging. `scripts/probe_booking.py` shows what Google offers on a route (2 searches).

## Guidance for MCP clients

Claude Desktop, Claude Code and other clients don't get the agent's system prompt or guard, so the server
tells them the rules itself (`guidance.py`):

- **Instructions** (sent at connect), in order of importance: policy answers only from passages, with
  citations, stale warnings and coverage gaps passed on, and a DGCA search for cancellations and refunds;
  a search price is usually the basic fare, so never quote premium fare types' fees for it; never invent
  numbers, check arithmetic; save preferences only with the user's agreement; preferences first and say
  which were applied, ask rather than guess a missing origin, destination or date; spend quota sparingly;
  status tools only for the next ~12 h, `get_booking_options` only when the user asks to book.
  **Length limit:** Claude Code keeps only about the first 2,048 characters of a server's instructions
  (found in the 2026-11-29 eval transcripts: the old 2,416-character text lost its preferences rule). The
  text is 1,749 characters, a test fails above 2,000, and a client that cuts harder loses the least
  important sections first.
- **Tool descriptions:** `search_flights` and `get_booking_options` state their quota cost, built from
  `Settings` (budget, safety stop, cache TTL), so the text follows the configured numbers.
  `search_policies` repeats the citation, coverage and DGCA rules where the model reads them at call time.
- **Prompt `plan_trip(request)`:** the workflow as a user-invokable template.

Kept in the agent only, so the two can't disagree: the per-request search cap and duplicate-search
denial (`guard.py`; the server has no notion of a request), the airline-by-airline basic fare names and
the web UI card rules (`prompts.py`). The agent receives the tool descriptions and the instructions (as an
MCP-instructions system reminder, confirmed in eval transcripts); both are written to agree with its prompt. `tests/test_guidance.py` checks the rules are present.

## Code map

```
src/travel_mcp/
  server.py        tool definitions, input validation, Services wiring (build_server/build_services)
  guidance.py      instructions, quota-aware tool descriptions, plan_trip prompt text
  config.py        Settings from repo-root .env (+ env overrides, below)
  models.py        Pydantic output models (compact: they land in an LLM context window)
  cache.py         SQLite TTL cache + per-provider monthly usage counter (Store)
  preferences.py   Preferences model, PreferenceStore (JSON + history)
  providers/
    base.py        FlightSearchProvider / FlightStatusProvider protocols, CachedHTTP
    serpapi.py     GoogleFlightsProvider + parse_search
    airlabs.py     AirLabsStatusProvider + collapse_codeshares
  rag/             see rag.md
```

## Quotas and caching

| Provider | Free plan | Local budget stop | Cache TTL |
|---|---|---|---|
| SerpApi | ~250 searches/month | 90 % (225) | 20 min (24 h during evals) |
| AirLabs | 1,000 queries/month (key expires 2026-10-30) | 90 % (900) | 5 min |

- Only real network calls count against the budget. Cache hits are free, and so are network errors that never reached the API.
- The API key is stripped from cache keys.
- `get_api_usage` shows the counters, which live in `.data/travel_mcp.sqlite3`.

## Validation (before any quota is spent)

- 3-letter IATA codes. Origin and destination must differ.
- `YYYY-MM-DD` dates, in IST: not in the past, at most ~330 days ahead. Return date ≥ outbound date.
- 2-character airline codes.

Failures come back as readable `ToolError`s for the model to correct.

## AirLabs codeshares

About two thirds of rows on Indian routes are foreign codeshares (JL/QF/VS numbers on an IndiGo
plane). `collapse_codeshares` merges them into the operating flight's `marketed_as` list.

## Environment overrides

The server runs in one of two modes. **Checkout** (from this repo) reads keys from `<repo>/.env`. **Installed** (from a wheel, e.g. `uvx`) takes keys from the environment its MCP client passes, and keeps its data outside the package so quota counts survive reinstalls.

| Variable | Default | Used for |
|---|---|---|
| `TRAVEL_MCP_DATA_DIR` | `<repo>/.data` in a checkout; the per-user data dir when installed (`%LOCALAPPDATA%\india-flights-mcp`, `~/.local/share/india-flights-mcp`, `~/Library/Application Support/india-flights-mcp`) | Where the cache, quota counts, index, models and preferences live |
| `TRAVEL_MCP_RAG_DIR` | `<repo>/rag` in a checkout; `<data dir>/rag` when installed | Policy snapshots and hand-saved pages (`manual/`) |
| `TRAVEL_MCP_PREFS_DIR` | data dir | Evals give each case its own preferences |
| `TRAVEL_MCP_SEARCH_TTL` | 1200 | 20 min, so a reused result still has 10+ min left on its ~30-min booking links. Evals pin results for 24 h |
| `SERPAPI_MONTHLY_BUDGET` / `AIRLABS_MONTHLY_BUDGET` | 250 / 1000 | Change if you upgrade a plan |

## Tests

`uv run pytest` runs 158 offline tests using `httpx.MockTransport`. The fixtures include real
recorded SerpApi and AirLabs responses (keys and IP data scrubbed). `scripts/smoke_live.py
[--record]` makes 2 real calls.
