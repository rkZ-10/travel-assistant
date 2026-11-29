# Travel Assistant

[![PyPI](https://img.shields.io/pypi/v/india-flights-mcp?label=PyPI%3A%20india-flights-mcp)](https://pypi.org/project/india-flights-mcp/)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)

A personal AI assistant for Indian domestic flights. It searches live fares, answers fare-rule and
passenger-rights questions with citations, remembers your preferences, and is measured by an eval
suite. It's built with **MCP**, **RAG**, the **Claude Agent SDK** and deterministic **evals**.

📚 **Docs:** [docs/README.md](docs/README.md): architecture, design decisions, setup, operations.

## Use it in Claude

The MCP server is published on its own as **`india-flights-mcp`**. Add it to Claude Desktop, Claude Code or any
other MCP client, and Claude gets the fare search, fare-rule and passenger-rights search with citations, and saved
preferences. It runs on your computer with your own free [SerpApi](https://serpapi.com) key (an
[AirLabs](https://airlabs.co) key for live flight status is optional).

This is separate from the web app further down. The web app is my own agent (Claude Agent SDK, guardrails in code,
its own UI and evals) and runs from a checkout of this repo. The package is just the server: your MCP client is the
agent, and you don't need this repo.

| Way | How |
|---|---|
| **Claude Desktop, one click** | Download `india-flights-mcp-0.1.0.mcpb` from the [v0.1.0 release](https://github.com/rkZ-10/travel-assistant/releases/tag/v0.1.0) and open it. Claude asks for your SerpApi key and, optionally, your AirLabs key |
| **Any MCP client, with [uv](https://docs.astral.sh/uv/)** | Command `uvx`, args `["india-flights-mcp"]`, keys in `env` ([config for Claude Desktop](mcp-server/README.md#claude-desktop)). Claude Code: `claude mcp add india-flights --scope user --env SERPAPI_KEY=your-key -- uvx india-flights-mcp` |
| **MCP Registry** | Listed as [`io.github.rkZ-10/india-flights-mcp`](https://registry.modelcontextprotocol.io/v0/servers?search=io.github.rkZ-10/india-flights-mcp), for clients and directories that install from the registry |

Then build the policy index once with `uvx --from india-flights-mcp travel-rag ingest` (from 0.1.1 you can also ask
Claude to build it). IndiGo, Air India, Air India
Express and SpiceJet pages have to be saved from your browser; `uvx --from india-flights-mcp travel-rag save-pages`
walks you through them. Full guide: [mcp-server/README.md](mcp-server/README.md) (also the
[PyPI page](https://pypi.org/project/india-flights-mcp/)).

## See it in action

A real run in the web UI: "Cheapest flight to Chennai on Oct 15", with saved preferences
(home HYD, nonstop, 05:00–10:00, prefers IndiGo).

**1. Preferences: pick airports and airlines by name; every search uses them**

![Preferences panel](docs/images/preferences.png)

**2. Live tool activity, preferences applied, shortlist and fare rules with sources**

![Chat answer](docs/images/chat-answer.png)

The "Claude login" badge shows what the agent runs on: your Claude login when one is found on
your computer, otherwise an Anthropic API key you enter ([details](docs/ui.md#claude-access-login-or-api-key)).
Fees are quoted for the basic fare type ("if booked as Saver"), never a pricier one.

**3. Flight cards filled from the real search result, with fare expiry**

![Flight cards](docs/images/chat-cards.png)

**4. "See booking options": airline direct first, then travel sites, with link expiry**

![Booking options](docs/images/booking-options.png)

**5. "Book on IndiGo" opens the airline's page with 6E 243 already selected**

![IndiGo booking page](docs/images/airline-redirect.png)

Booking and payment happen on the seller's site. The assistant never books or pays.

## Components

| Folder | What it does | Backed by |
|---|---|---|
| [`mcp-server/`](mcp-server/README.md) | 10 MCP tools: flight search, booking options, day-of-travel status (optional AirLabs key), policy search and index build, preferences, quota usage | SerpApi (Google Flights) · AirLabs · SQLite |
| [`rag/`](rag/README.md) | Official IndiGo, Air India, Akasa and DGCA pages → hybrid retrieval with citations and freshness checks | SQLite FTS5 + local bge-small embeddings (RRF) |
| [`agent/`](agent/README.md) | Trip planner: preferences → search → fare rules and DGCA rights → cited recommendation, with guardrails enforced in code | Claude Agent SDK |
| [`ui/`](docs/ui.md) | Browser chat with live tool activity, flight cards with **"Book on IndiGo ↗"** redirects and expiry countdowns, and a preferences panel | React + Vite + Tailwind, FastAPI |
| [`evals/`](evals/README.md) | 23 cases scoring tool use, arguments, citations, and whether every ₹ amount came from a tool | Real agent runs + deterministic checks |
| [`agent/…/kafka`](docs/kafka.md) | **Optional** event stream: every run's tool events and trace in one retained log, with four consumer groups (trace writer, eval re-scorer, quota tally, tail), replay from offset 0 and a dead-letter queue. Off unless `KAFKA_BOOTSTRAP` is set | Kafka (KRaft, Docker) + confluent-kafka |

## Quick start (Windows)

This runs the whole project from a checkout: the agent, the web UI and the evals. To use only the MCP server in
Claude, see [Use it in Claude](#use-it-in-claude) instead.

```powershell
copy .env.example .env      # add SERPAPI_KEY and AIRLABS_API_KEY
cd mcp-server; python -m uv sync --extra dev; python -m uv run travel-rag ingest
cd ..\agent;   python -m uv sync --extra dev
python -m uv run travel-agent ask "Cheapest nonstop HYD to MAA next Friday, and the cancellation fee?" -v
python -m uv run travel-eval --model haiku
cd ..\ui; npm install; npm run build; cd ..\agent; python -m uv run travel-agent web --open
```

Full setup, including saving the bot-blocked airline pages and connecting Claude Desktop, is in
[docs/setup.md](docs/setup.md).

## Status

- [x] MCP server: search (SerpApi / Google Flights) and day-of-travel status (AirLabs)
- [x] RAG: airline and DGCA policy search with citations (hybrid BM25 + vectors)
- [x] Saved travel preferences (read/update via MCP, approval-gated writes)
- [x] Agent: Claude Agent SDK planner with guardrails and run traces
- [x] Evals: 23 deterministic cases including ₹ grounding. **Latest: sonnet 23/23** incl. the quota-heavy case (2026-10-04) ([details](evals/baselines/README.md))
- [x] React chat UI with live tool activity
- [x] Flight cards that redirect to the seller's booking page; preferences panel
- [x] Web UI runs on your Claude login when it finds one, otherwise on your own Anthropic API key
- [x] Optional Kafka event stream: at-least-once with idempotent consumers, fail-open producer ([docs/kafka.md](docs/kafka.md))
- [x] MCP server published on its own: [PyPI](https://pypi.org/project/india-flights-mcp/), the MCP Registry and a Claude Desktop bundle (0.1.0, 2026-11-29; [how it's released](docs/publishing.md))
- [ ] Fix known gaps found by evals ([roadmap](docs/roadmap.md))
- [x] Booking handled by redirecting to the airline or travel site (no bookable flight API is available to individual developers in India)

## License

[MIT](LICENSE) for the code in this repo. It doesn't cover airline names, logos or the airline page
screenshot in `docs/images`, and anyone running it is bound by SerpApi's, AirLabs' and Anthropic's
terms for their own keys.
