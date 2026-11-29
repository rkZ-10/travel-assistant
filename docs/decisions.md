# Decisions

Most recent last. Each entry gives the context, the decision, and the consequence.

### 1. Flight search: SerpApi (Google Flights), not Amadeus, Duffel or Skyscanner (2026-09-30)
- **Amadeus Self-Service** shut down in July 2026.
- **Duffel** doesn't list India as a country of incorporation. Picking another country would mean
  misrepresenting a legal fact, so we didn't.
- **Skyscanner** is partner-only. **Kiwi Tequila** is reportedly closed to new sign-ups.
- **SerpApi's Google Flights engine** is self-serve, gives live INR fares, and has the best Indian
  domestic coverage. Its free plan is about 250 searches a month.
- **Consequence:** search only. No API available to an individual in India can book (TBO and
  Tripjack need a travel-agency registration), so booking is deferred to a sandbox provider.

### 2. Flight status: AirLabs, used only on the day of travel (2026-09-30)
- AirLabs gives real-time status for 6E, AI, SG, IX and QP. The free plan is 1,000 queries/month.
- `/schedules` only covers about 12 hours ahead, so AirLabs can't be used for planning future dates.
- About two thirds of its rows are codeshares, which we collapse into the operating flight.
- We dropped the AeroDataBox fallback once the focus became search and booking.

### 3. On-demand only, with caching and quota guards (2026-09-30)
- There's no background polling: a personal assistant only queries when you ask.
- Small free quotas mean every call goes cache → budget check → call → count. Calls stop at 90 % of each budget.

### 4. Providers behind interfaces; the agent reaches the server only over MCP (2026-09-30)
- Swapping vendors (which already happened once) touches one file.
- The agent and Claude Desktop share exactly the same capabilities.

### 5. MCP SDK v2 (2026-09-30)
- The current SDK is 2.2. `FastMCP` was renamed `MCPServer`. We built on v2 rather than pinning `<2`.

### 6. Manual saves for bot-blocked sites; no browser spoofing (2026-10-01)
- IndiGo and Air India only respond to requests that look exactly like Chrome.
- Spoofing headers would get around the airlines' deliberate bot filtering, and the code will be public.
- Same spirit for robots.txt (added 2026-10-04): `ingest` checks it and won't fetch a URL the site
  disallows for bots, e.g. Air India Express's fee PDF. Those are saved from a browser instead. Since
  2026-11-29 an unreadable robots.txt (network error, timeout, 5xx) also means "don't fetch" (RFC 9309); a 4xx
  still means no rules.
- We keep an honest User-Agent. Those pages (9 now, with Air India Express and SpiceJet) are saved by hand: a couple of minutes, a few times a year.
- Staleness warnings and block-page detection keep this safe.

### 7. Local hybrid retrieval: FTS5 + bge-small + RRF in SQLite (2026-10-01)
- There are no extra services or API keys, and it runs offline.
- BM25 handles exact fee figures and fare names. Embeddings handle paraphrases.
- At a few hundred chunks (about 700 today), brute-force cosine search is instant, so no vector database is needed.

### 8. Structure-aware extraction (2026-10-02)
- On the real fee page, every table was labelled "Seat Select" because Domestic/International live
  in tabs and accordions, not headings.
- We now treat tabs, accordions and bold-only lines as headings, and the extractor is versioned so
  existing snapshots get re-extracted.

### 9. Preferences: a small JSON file with approval-gated writes; no company travel policy (2026-10-02)
- This is a personal tool. Preferences are human-editable and every change is logged.
- The agent may only write them with explicit user approval, the same pattern booking will use.

### 10. Agent on the Claude Agent SDK with code-enforced guardrails (2026-10-02)
- The SDK gives the agent loop, MCP client, hooks, budgets and session handling.
- Guardrails live in a PreToolUse hook (allow-list, search cap, approval), not only in the prompt.

### 11. Auth: Claude Code login by default, API key optional (2026-10-03)
- The user didn't want pay-as-you-go spend. With the subscription login, runs count toward plan
  usage instead.
- This is for personal use only and isn't to be shipped on that login.
- Transient OAuth refresh races with other Claude processes are retried.

### 12. Deterministic evals with a grounding check; no LLM judge yet (2026-10-03)
- Checks on tool calls, arguments, citations and ₹ amounts are free, repeatable and explainable.
- An LLM judge can be added later for answer quality. It would cost usage on every run.

### 13. Booking by redirecting to the seller, not a sandbox booking provider (2026-10-04)
- Google Flights' booking options (via SerpApi `booking_token`) give each seller's fare types,
  prices and a redirect that opens the seller's page with the flight preselected.
- Real booking happens on the airline's site, so there's no payment handling or sandbox to build,
  and the user always confirms there.
- It costs 1 search per lookup, so it only happens on a user click. Tokens expire, so the UI
  shows expiry countdowns (30 min for search results, 10 min for links).
- The booking options also list real fare types (Saver vs Flexi Plus), which helps the agent stop
  assuming the fare type.

### 14. Preferences: a panel for direct edits, not per-change approval cards (2026-10-04)
- Approving one agent-proposed change at a time is clunky for settings. A form shows everything
  at once, and changes made by the user need no approval.
- Conversation cards are kept for actions such as booking links.

### 15. Cards are grounded in the search results (2026-10-04)
- The agent selects and annotates. It can't state the price, times or links on a card.
- The backend fills cards from the recorded search results and rejects flights that weren't in
  them. An eval (`ui-flight-cards-from-search`) checks this.
- The agent first picked flights by `booking_token`. In a real run it garbled one of those long
  strings while copying it, so it now picks by flight number ("6E 243"); tokens still work.

### 16. Web UI: detect the local Claude login, otherwise bring your own API key (2026-10-04)
- Goal: anyone can run the UI, not only people with Claude Code signed in.
- Anthropic doesn't allow third-party products to offer claude.ai login or plan limits to other
  people (Agent SDK docs). So the Claude login is used only for the person running the server on
  their own machine (127.0.0.1). Everyone else brings an Anthropic API key and pays for their own
  usage.
- The backend detects credentials (typed key > `.env` key > Claude Code login files) and tells the
  UI, which shows a badge and only asks for a key when nothing usable is found. Detection can't
  prove a login still works, so an expired login on the first message also switches the UI to
  "sign in again or use an API key".
- A typed key lives only in that WebSocket session's memory and that session's agent process. It
  isn't written to disk, logs or traces. "Remember on this browser" (off by default) keeps it in
  the browser's localStorage.
- `TRAVEL_WEB_KEY_ONLY=1` turns the Claude login off entirely. Any deployment reachable by other
  people must use it.
- For other people using the tools through their own Claude subscription, the plan is to host the
  MCP server as a Claude connector (later).

### 17. Optional Kafka event stream: confluent-kafka 2.15.1, apache/kafka 4.3.1, UUID run ids (2026-10-16)
- Goal: one retained, ordered log of every agent run (CLI, web, evals) with independent consumers
  (trace writer, eval scorer, quota tally, tail) that can be rebuilt from offset 0. It is a pattern
  demo for one user, not a throughput system. Off unless `KAFKA_BOOTSTRAP` is set; the client is an
  optional extra (`kafka`), imported lazily. Details in `docs/kafka.md`.
- Client: `confluent-kafka` 2.15.1. PyPI has a `cp312-win_amd64` wheel for it (uploaded
  2026-09-10), so no compiler or librdkafka install is needed on Windows. 2.16.0 also has one but
  was 9 days old when chosen. `produce()` doesn't block (it queues locally), which fits the hooks'
  sync-or-async event sink, so `aiokafka` wasn't needed.
- Broker image: `apache/kafka:4.3.1` (official Apache image, single-node KRaft, no ZooKeeper),
  checked with `docker manifest inspect` on 2026-10-16. Newer tags at the time were release
  candidates (4.3.2-rc*, 4.4.0-rc*).
- `run_id`: a UUID4 string generated by the runner, one per `ask()` and shared by `ask_once`'s
  retry attempts. The trace timestamp id has one-second resolution and is only made unique by
  checking the filesystem, which a producer can't do; concurrent web sessions could collide. The
  id is in the event envelope only, so trace files on disk don't change.
- `agent.runs` carries full `result_text` (scrubbed), because the eval grounding check needs it.
- Delivery is at-least-once (idempotent producer, `acks=all`, manual commits after processing)
  with idempotent consumers (overwrite by `run_id`, dedupe on `(run_id, seq)`). Not exactly-once.
  The producer fails open: a full local queue drops that event with a warning, and CLIs flush for at
  most 2 s on exit.

### 18. Share the MCP server as a local install (PyPI, MCP Registry, .mcpb), not a hosted service (2026-11-29)
- Goal: other people use the tools from their own MCP client. Two ways were open: publish a package they run on their
  own computer, or host the server as a remote connector (roadmap item 5).
- **Chosen: local install, three ways in.** The PyPI package `india-flights-mcp` (run with `uvx`), its entry in the
  MCP Registry (`io.github.rkZ-10/india-flights-mcp`, pointing at the PyPI package), and a Claude Desktop bundle
  (`.mcpb`, a GitHub release asset) for one-click installs. stdio transport, as desktop clients expect. Released as
  0.1.0 on 2026-11-29; how to release is in `docs/publishing.md`.
- Why not hosting, for now:
  - **Keys and quota.** Each user brings their own SerpApi key (about 250 searches a month free) and, if they want,
    AirLabs. A hosted server would either spend my keys on everyone, so one month's quota would be gone in days, or
    collect other people's keys and store them for them. Locally the key stays in the user's own client config.
  - **Policy pages.** IndiGo, Air India, Air India Express and SpiceJet pages can't be fetched (bot blocks, robots.txt,
    JavaScript shells; decision 6). Each user saves their own copy from their own browser, for their own use. A hosted
    index would mean serving my copies of airline pages to strangers.
  - **Personal data.** Preferences are a JSON file on the user's computer. Hosting would need accounts, auth and
    per-user storage for data that has no reason to leave the machine.
  - **Claude access.** Decision 16: the Agent SDK terms don't allow offering my claude.ai login to others. With a local
    server, people use their own Claude client and subscription; nothing of mine is in the path.
  - **Running it.** No server, uptime, abuse handling or bill for a one-maintainer portfolio project.
- **Consequences.** Users need uv (Python 3.12+ comes with it), a few hundred MB of dependencies and a ~70 MB
  embedding model on first ingest, and a manual step for the hand-saved airlines (`travel-rag save-pages`). Updates
  reach people only when their client fetches a new version. I get no usage data. All messages name
  commands that work in the user's install (`config.run_mode()`), since an installed copy has no repo to point to.
- 0.1.1 adds `build_policy_index`, so the policy index can be built from the client too (a bundle user may have no
  uv). It fetches only the sources in the package's `sources.yaml`, under the same robots.txt and User-Agent rules as
  `travel-rag ingest`, and the server tells the model to call it only when the user asks or after telling them.
- Hosting stays possible (roadmap item 5): it would need per-user keys or OAuth, per-user quotas and
  preferences, and an answer for the hand-saved pages.
