# Architecture

```mermaid
flowchart LR
    U[You] --> CD[Claude Desktop]
    U --> UI[React chat UI] -- WebSocket --> WEB[travel-agent web<br/>FastAPI]
    WEB --> AG
    U --> AG[travel-agent<br/>Claude Agent SDK]
    EV[travel-eval] --> AG
    CD -- MCP stdio --> S
    AG -- MCP stdio --> S
    subgraph S[travel-mcp server]
        T[10 tools] --> P1[GoogleFlightsProvider]
        T --> P2[AirLabsStatusProvider]
        T --> RAG[PolicyIndex<br/>FTS5 + vectors]
        T --> PR[PreferenceStore]
        P1 & P2 --> C[(SQLite cache<br/>+ quota counter)]
    end
    P1 --> SA[SerpApi<br/>Google Flights]
    P2 --> AL[AirLabs]
    RAG --> SN[(rag/snapshots<br/>airline + DGCA pages)]
    PR --> PJ[(.data/preferences.json)]
    AG -. optional .-> K[(Kafka<br/>agent.events · agent.runs)]
    K -.-> KC[trace-writer · eval-scorer<br/>quota-tally · tail]
```

## Components

| Folder | Package | Role |
|---|---|---|
| `mcp-server/` | `travel_mcp` | The MCP server. It owns all external I/O: flight APIs, the policy index and preferences. It's usable on its own from Claude Desktop |
| `rag/` | (data) | `manual/` and `snapshots/` (both gitignored) hold the captured copies. The list of official pages to index is `mcp-server/src/travel_mcp/rag/sources.yaml` (ships in the package) |
| `agent/` | `travel_agent` | Trip-planning agent on the Claude Agent SDK. It reaches the server **only over MCP**, the same interface Claude Desktop uses |
| `ui/` + `agent/…/web.py` | React chat UI on a localhost FastAPI WebSocket backend; streams live tool activity |
| `agent/…/evals` + `evals/` | `travel_agent.evals` | Runs fixed cases through the real agent and scores the traces |
| `agent/…/kafka` + `docker-compose.kafka.yml` | `travel_agent.kafka` | **Optional** event stream: every run's tool events and trace go to a local Kafka broker; four consumer groups read them ([kafka.md](kafka.md)). Off unless `KAFKA_BOOTSTRAP` is set |
| `.data/` | (gitignored) | Runtime state: API cache and quota counts, policy index, embedding model, preferences, agent run traces |

## Boundaries and why

- **The MCP protocol is the only seam between the agent and the server.** The agent never imports
  server code, so whatever the agent can do, Claude Desktop can do too, and either side can be
  replaced independently.
- **Providers sit behind interfaces** (`FlightSearchProvider`, `FlightStatusProvider`). SerpApi
  replaced Duffel/Amadeus without any tool changes, and Travelpayouts could slot in the same way.
- **All HTTP goes through one helper** (`CachedHTTP`: cache → budget check → call → count →
  cache), so quota protection can't be skipped by accident.
- **Guardrails are enforced in code**, both in the server (validation, quotas) and in the agent
  (PreToolUse hook), not only in prompts.
- **Kafka is a second sink, never on the request path.** When it's on, the hooks' events go to the
  existing sink (CLI printer or WebSocket) first and then to a fail-open producer that never
  blocks; with the broker down, the agent answers as usual.

## A trip request, end to end

1. `travel-agent ask "Cheapest nonstop HYD to MAA next Friday, cancel cost?"`
2. The agent calls `get_travel_preferences` and applies the defaults.
3. `search_flights` → validation → cache miss → budget check → SerpApi → parsed into compact `Itinerary` models.
4. `search_policies` (IndiGo) and `search_policies` (DGCA) → hybrid search over the snapshots → cited passages with fetch dates.
5. The agent writes a recommendation that quotes only tool outputs. The trace is saved to `.data/agent_runs/`
   (and, if Kafka is on, its tool events and trace are published to `agent.events` and `agent.runs`).
6. The evals replay cases like this and check the tool calls, arguments, citations, and that every ₹ amount is grounded in a tool result.
