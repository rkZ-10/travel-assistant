# Operations

## Quotas and costs

| Item | Limit | Where to check |
|---|---|---|
| SerpApi | ~250 searches/month, local stop at 225 | `get_api_usage` tool; serpapi.com dashboard |
| AirLabs | 1,000/month, local stop at 900. **Free key expires 2026-10-30** | `get_api_usage`; AirLabs dashboard |
| Claude (agent/evals) | Your plan's usage limits (or API billing if `ANTHROPIC_API_KEY` is set or a key is entered in the web UI) | Claude settings / console |

With the optional Kafka stream on, `travel-agent kafka consume quota-tally` shows monthly tool-call
counts per API from the event log. It's an upper bound (cache hits are included) and read-only;
`get_api_usage` is the real number.

A trip request uses about 1 search. Each "See booking options" click uses 1 more. An eval run uses about 6 searches the first time each day,
and 0 for re-runs that day.

## Refreshing policy sources

- `travel-rag sources` shows what's `STALE` (older than 60 days).
- **Manual pages:** `travel-rag save-pages` (opens each stale one in your browser, files and checks what you save,
  then ingests). Or save them by hand to the same filename and run `travel-rag ingest`.
- **URL pages:** `travel-rag ingest --refresh`.
- **New DGCA refund CAR (2026):** download the PDF to `rag/manual/dgca-car-m2-2026.pdf`, uncomment
  its entry in `sources.yaml`, and run `ingest`.

## Kafka (optional)

`travel-agent kafka status | lag | dlq` show topics and offsets, consumer lag per group, and recent
dead letters. Stop the broker with `docker compose -f docker-compose.kafka.yml down` (add `-v` to
delete all events). See [kafka.md](kafka.md).

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `Failed to refresh OAuth token` | Another Claude Code or Desktop process renewing the shared login | It's retried automatically. Otherwise wait a minute or close other Claude Code windows |
| `OAuth session expired and could not be refreshed` | The stored Claude Code login itself expired (not a race) | Run `claude` in a terminal, type `/login`, then retry (in the web UI: **I've signed in again**). Or set `ANTHROPIC_API_KEY`, or enter a key in the web UI |
| Web UI says **Not signed in** although you use Claude Code | No login file found (e.g. `CLAUDE_CONFIG_DIR` points elsewhere, or `TRAVEL_WEB_KEY_ONLY=1` is set) | Run `claude` → `/login` and reload, check `TRAVEL_WEB_KEY_ONLY`, or enter an API key |
| "Anthropic rejected that API key" | Wrong, revoked or out-of-credit key | Create a new key in the Anthropic Console and enter it again |
| `uv sync` fails with a locked `.exe` | Claude Desktop is running `travel-mcp` | Quit Claude Desktop from the tray, sync, then reopen |
| `ingest` timeouts on IndiGo/Air India | The site blocks non-browser clients | Use the manual saves (already configured) |
| `looks like a block or consent page` | The saved page was a cookie wall or bot check | Accept cookies in the browser and save again |
| `Policy index is empty` | `ingest` hasn't been run | `travel-rag ingest` |
| `index built with … re-run ingest` | The embedding model changed | `travel-rag ingest` |
| `Kafka: 1/1 brokers are down` / `N event(s) were not delivered` | `KAFKA_BOOTSTRAP` is set but the broker isn't running | Start it (`docker compose -f docker-compose.kafka.yml up -d`) or unset `KAFKA_BOOTSTRAP`. The agent answers either way |
| `KAFKA_BOOTSTRAP is set but Kafka support isn't installed` | The `kafka` extra is missing | `cd agent; python -m uv sync --extra dev --extra kafka` |
| Each Kafka connection waits ~2 s | `KAFKA_BOOTSTRAP=localhost:9092` tries `::1` first | Use `127.0.0.1:9092` |
| Git "LF will be replaced by CRLF" | Line-ending conversion | Fixed by `.gitattributes` (LF everywhere; .bat/.cmd/.ps1 use CRLF) |
| Stale `.git/index.lock` after Cowork edits | The Cowork sandbox can't delete git's lock files without permission | Delete `.git/index.lock`; commits from your own terminal are unaffected |
