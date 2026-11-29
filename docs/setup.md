# Setup (Windows)

Prerequisites: Python 3.12, Git, GitHub CLI. `uv` is installed with `pip install --user uv` and run
as `python -m uv` (or add `%APPDATA%\Python\Python312\Scripts` to PATH to use `uv` directly).

## 1. Keys (`.env` at the repo root, gitignored)

```
AIRLABS_API_KEY=...        # airlabs.co, free plan; optional: without it the two status tools aren't offered
SERPAPI_KEY=...            # serpapi.com, free plan
ANTHROPIC_API_KEY=         # optional; leave empty to use your Claude Code login
TRAVEL_AGENT_MODEL=        # optional; sonnet | opus | haiku
TRAVEL_WEB_KEY_ONLY=       # optional; 1 = web UI ignores the Claude login, visitors enter a key
KAFKA_BOOTSTRAP=           # optional; 127.0.0.1:9092 turns on the Kafka event stream (step 6)
KAFKA_TOPIC_PREFIX=        # optional; e.g. dev.
```

No Claude Code login and no key in `.env`? The web UI asks for an Anthropic API key in the browser
instead (see [ui.md](ui.md#claude-access-login-or-api-key)).

```
```

## 2. MCP server

```powershell
cd path\to\travel-assistant\mcp-server
python -m uv sync --extra dev
python -m uv run pytest
python -m uv run python scripts/smoke_live.py      # 2 real API calls
```

## 3. Policy knowledge base

Save the 9 browser-only pages (IndiGo, Air India, Air India Express, SpiceJet) with
`python -m uv run travel-rag save-pages`: it opens each in your browser, tells you how to save it, and files the
download in `rag/manual/` under the right name (see [rag.md](rag.md#saving-the-hand-saved-pages-travel-rag-save-pages)).
Or save them by hand from the list in `mcp-server/src/travel_mcp/rag/sources.yaml`. Then:

```powershell
python -m uv run travel-rag ingest     # first run downloads the embedding model (~70 MB)
python -m uv run travel-rag sources
```

## 4. Claude Desktop

In `claude_desktop_config.json`:

```json
{ "mcpServers": { "travel-assistant": {
    "command": "uv",
    "args": ["--directory", "C:\\path\\to\\travel-assistant\\mcp-server", "run", "travel-mcp"] } } }
```

If `uv` isn't on PATH, use `"command": "C:\\path\\to\\travel-assistant\\mcp-server\\.venv\\Scripts\\travel-mcp.exe"` with no args.
Fully quit Claude Desktop from the tray and reopen it.

## 5. Agent, UI and evals

```powershell
cd ..\agent
python -m uv sync --extra dev
python -m uv run pytest
python -m uv run travel-agent ask "Cheapest nonstop HYD to MAA next Friday?" -v
python -m uv run travel-eval --model haiku

cd ..\ui; npm install; npm run build
cd ..\agent; python -m uv run travel-agent web --open   # chat UI at http://127.0.0.1:8765
```

## 6. Optional: Kafka event stream

Needs Docker Desktop. Skip this step and nothing changes. Details are in [kafka.md](kafka.md).

```powershell
cd path\to\travel-assistant
docker compose -f docker-compose.kafka.yml up -d
cd agent
python -m uv sync --extra dev --extra kafka
$env:KAFKA_BOOTSTRAP="127.0.0.1:9092"      # or add it to .env
python -m uv run travel-agent kafka init
python -m uv run travel-agent events tail   # in a second terminal, then ask something
```
