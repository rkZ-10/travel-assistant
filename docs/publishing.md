# Publishing travel-mcp

Status: **Phases 1–6 done; 0.1.0 released 2026-11-29** on PyPI, the MCP Registry and as a GitHub release asset
(see [Released](#released)). 0.1.1 is built, not uploaded. Uploads are the owner's. Goal: other people install the
MCP server (`mcp-server/`) on their own machine and use it from any MCP client with their own SerpApi/AirLabs keys
([decision 18](decisions.md)). To release a new version, follow [Releasing the next version](#releasing-the-next-version).
The Phase 0 report below records what the code did before the work and what had to change.

## Phase 0: feasibility report

Checked against `mcp-server/` at `b3189f0` (mcp 2.2.0, fastembed 0.8.1, onnxruntime 1.30.0).

### 1. Repo-relative paths: confirmed, and worse than described

- `config.py:10` sets `REPO_ROOT = Path(__file__).resolve().parents[3]`. Installed, that resolves to
  `<venv>/Lib` on Windows or `<venv>/lib` on Linux/macOS, not to a repo.
- **Data dir.** `Settings.load()` defaults `data_dir` to `REPO_ROOT / ".data"`, so an installed copy writes the
  cache, **quota DB**, preferences, policy index and the 70 MB model into the venv. Under `uvx` that venv is a
  disposable cache entry, so the **quota counter can silently reset** and the 90 % guard stops protecting the
  user's free plan. This is the most important fix.
- **`.env`.** `load_dotenv(REPO_ROOT / ".env")` finds nothing when installed. That's harmless, because MCP clients
  pass keys in `env`, but error messages assume `.env` (`serpapi.py:74,120`: "SERPAPI_KEY is not set in .env").
- **RAG paths.** `rag/sources.py` has `RAG_DIR`, `SOURCES_FILE` and `SNAPSHOT_DIR` all under `REPO_ROOT / "rag"`,
  and `Source.file_path()` resolves `file:` entries against `RAG_DIR`. `sources.yaml` is outside `mcp-server/`,
  so hatch can't include it as package data from where it is now.
- **Repo-specific wording** in user-facing text: the empty-index error in `server.py`
  ("Run `uv run travel-rag ingest` in mcp-server/"), `staleness_warning` ("re-save ... as rag/<file>"), and the
  messages in `ingest.py:134,144,157` ("save it under rag/manual/").

### 2. Policy index can't ship: confirmed

`rag/snapshots/` and `rag/manual/*` are gitignored. The wheel only packages `src/travel_mcp` (no data files),
so nothing leaks today. The sdist would include `tests/` and `scripts/`. The fixtures are synthetic or scrubbed
(no key, IP or geo fields found), but we should exclude them anyway to keep the sdist small. A fresh install starts
with an empty index, and `search_policies` then raises the repo-specific error above.

### 3. Manual sources and coverage: confirmed, one correction

There are 8 `file:` sources (IndiGo ×4, Air India ×2, Air India Express ×2) plus SpiceJet's terms. A new user
gets only **Akasa (2), Alliance Air (2) and DGCA (2)** automatically.
- **Correction:** DGCA M-II is the superseded 2019 refund CAR. A new user's DGCA coverage carries that warning too.
- **Gap:** `list_policy_sources` lists configured sources, not coverage. `search_policies` returns passages
  from whatever is indexed and says nothing when the requested airline has none. Asked about IndiGo with no
  IndiGo pages indexed, it returns DGCA passages (or another airline's top-scored chunks if `airlines` is
  omitted) without saying IndiGo is missing. Needed: a `coverage` block (airlines indexed / not indexed / how to
  add) on `search_policies` results when the requested airlines aren't covered, and on `list_policy_sources`.

### 4. Guardrails that don't travel: confirmed. Here's what to move

What the server already enforces or says:
- Quotas (90 % stop), input validation before spending quota, and the 30-minute search cache.
- **All 9 tools already carry `ToolAnnotations`** (a remote mode only needs to check them).
  `update_travel_preferences` is `read_only_hint=False`, so Claude Desktop and Claude Code ask before running it.
- `instructions` already say to answer policy questions only from passages, cite source and fetched_on, use INR,
  use local times and avoid repeat searches.

Only in the agent (`prompts.py` / `guard.py`). Proposed for server `instructions` and tool descriptions:

| Rule | Where it should go |
|---|---|
| Never invent prices, fees, times or rules; copy numbers exactly; show both prices for any difference | instructions |
| Say when an airline isn't covered by the policy index ("rules weren't checked") | instructions + `search_policies` description + coverage block (point 3) |
| Pass on `stale_warning` and `note` | `search_policies` description |
| Cancellation/refund questions: also query `airlines=["DGCA"]` | instructions |
| Don't name a fare type for a search price; quote the basic fare's row (IndiGo Saver, AI Basic/Value, IX Value, 9I Super Saver); never quote premium fare fees as applying to the search price | `search_policies` description (short form) or an MCP prompt |
| `get_booking_options` only when the user asks to book one itinerary (costs quota) | its description is already close; make it explicit |
| Confirm with the user before `update_travel_preferences` (replaces "if it may be a one-off, ask first") | instructions |
| Per-request search cap (4) and duplicate-search denial | **Can't move as is**: the server has no per-request notion. Instructions say "at most a few searches per request"; the cache already makes exact repeats free |
| Ask instead of guessing a missing origin, destination or date; state the resolved date | MCP prompt `plan_trip` (optional) |

The agent prompt stays the source of truth for the agent. Server-side text is for other clients.

### 5. Evals measure agent + server: confirmed

`evals/` drives `travel_agent` (its prompt and guard). The docs need one sentence saying the scores don't
describe Claude Desktop + server.

### 6. First-run downloads: confirmed, plus install size

fastembed downloads `BAAI/bge-small-en-v1.5` (~70 MB) on the first ingest into `data_dir/models`. The CLI already
prints this. Also: the `onnxruntime` and `numpy` wheels make the first `uvx` install a few hundred MB, so expect
a slow first start in Claude Desktop. The server itself only loads the model when `search_policies` runs.

### 7. Name: `travel-mcp` appears free

`https://pypi.org/pypi/travel-mcp/json` returns 404, which means no project by that name exists. PyPI can still refuse a name
that's too similar to an existing one, and only an upload confirms it, so a TestPyPI upload is the real check.
The name is generic, though. Alternatives, also 404 today: `india-flights-mcp`, `indian-flights-mcp`.

### Other findings

- **Env var name:** the code reads `SERPAPI_KEY`. `server.json` and the `.mcpb` must declare that name.
- **User budgets** already exist for both providers: `SERPAPI_MONTHLY_BUDGET` and `AIRLABS_MONTHLY_BUDGET`. Only docs are needed.
- **`requires-python = ">=3.10"`** but only 3.12 is used day to day. Current numpy needs ≥3.12 and onnxruntime ≥3.11,
  so 3.10 resolves to older pins. Suggest `>=3.11` (or `>=3.12`) and a test run on the lowest supported version.
- **Server version** is hard-coded `"0.1.0"` in `build_server` and in `pyproject.toml`. Read it from package metadata.
- **Ingest User-Agent** started with a `Mozilla/... Chrome/128.0` browser string, which sat uneasily with the
  "no browser-spoofing" rule. Fixed in Phase 1: `india-flights-mcp/<version> (+repo URL)`.

## Decisions (owner, 2026-11-18)

1. **PyPI name `india-flights-mcp`.** The `travel-mcp` / `travel-rag` commands and the `travel_mcp` import
   package stay as they are. Registry namespace: `io.github.rkZ-10/india-flights-mcp`.
2. **Distribution: both.** MCP Registry first, the `.mcpb` bundle as the last phase.
3. **`sources.yaml` moves into the package** as the only copy.
4. **Python 3.12 minimum.** `numpy` and `onnxruntime` get lower bounds that support it.

## Plan: Part A phases 1–2 (small commits, tests before each)

Phase 1, installable package:
1. **Ingest User-Agent:** project name, version and repo URL
   (`india-flights-mcp/<version> (+https://github.com/rkZ-10/travel-assistant)`), no browser string. robots.txt is
   still honoured, under the same agent token. Its own commit.
2. **Packaging metadata:** name `india-flights-mcp`, `requires-python >=3.12`, numpy/onnxruntime floors,
   `platformdirs` dependency, and the sdist excludes `tests/` and `scripts/`.
3. **Single version number:** `pyproject.toml` is the source. The server and User-Agent read it through
   `importlib.metadata`.
4. **Paths:** `config.py` detects a checkout. Data dir order: `TRAVEL_MCP_DATA_DIR` > checkout `.data/` >
   `platformdirs.user_data_dir("india-flights-mcp")`. `.env` is loaded only from a checkout. The RAG dir (snapshots,
   `manual/`) is the repo's `rag/` in a checkout and `<data_dir>/rag/` when installed.
5. **`sources.yaml` → `src/travel_mcp/rag/sources.yaml`** as package data, the only copy; docs updated.
6. **Mode-aware messages** (empty index, staleness, ingest errors, "not set in .env") with the real paths.
7. **Coverage:** `search_policies` reports which requested airlines are indexed and which aren't. When an
   asked-about airline has no indexed sources, the result says so plainly, and other airlines' passages are no longer
   returned as if they answered. `list_policy_sources` and `travel-rag sources` show indexed / not indexed.
8. **Tests:** path resolution in both modes, the package-data `sources.yaml`, the coverage note, and the User-Agent.

Phase 1 status: items 1–8 done (mcp-server 91 tests, agent 109 + 3 skipped). The built wheel was installed in a
clean environment: no checkout detected, data in the override dir, 9 tools listed, missing-key and empty-index
errors name the client's env and the uvx command.

Phase 2, server-side guidance: done (2026-11-29). `guidance.py` holds the instructions, the quota-aware
`search_flights` / `get_booking_options` descriptions, the `search_policies` description and the `plan_trip` prompt.
The per-request cap and the per-airline basic fare names stay in the agent only (see mcp-server.md, "Guidance for MCP
clients"). The agent's prompt and guard are unchanged. mcp-server 97 tests.

Phase 3, build and install test: done (2026-11-29), nothing uploaded.
- **Contents.** Wheel: the `travel_mcp` package and `rag/sources.yaml`, nothing else. Sdist (35 KB): `src/`,
  `pyproject.toml`, `README.md`, `PKG-INFO` and the repo `.gitignore` (hatch always adds it; nothing private). No
  `.env`, data, snapshots, `rag/manual/` pages, tests, scripts or evals; no local paths, emails or keys in the metadata.
- **Fresh venv outside the repo** (wheel only, no `SERPAPI_KEY` / `AIRLABS_API_KEY` / `TRAVEL_MCP_*` set): installed
  mode detected; data in `%LOCALAPPDATA%\india-flights-mcp` (`travel_mcp.sqlite3`, `policies.sqlite3`, `rag\manual\`).
  `travel-rag sources` / `query` work and name the real paths and the uvx command.
- **Claude Desktop-style config** (`command` = the installed `travel-mcp.exe`, empty `env`) driven by an MCP stdio
  client: 9 tools, `plan_trip`, the full 1,613-character instructions; `list_policy_sources` (15 sources, none indexed,
  each with how to add it) and `get_api_usage` (0/250, 0/1000, unconfigured) work; `search_flights` and
  `get_flight_status` return the missing-key messages before any request. Counters stayed at 0.
- **Fixed:** `uv.lock` left out of the sdist (was 70 % of it); `rag/manual/` created on first start, since the hints
  pointed to a folder that didn't exist.
- **Before an upload:** `mcp-server/README.md` is the PyPI page, and it's written for the repo (links to
  `../docs/...`, `../.env.example`, `../.data/`). It needs a standalone version: install, Claude Desktop / Claude Code
  config with keys in `env`, first-run ingest and the ~70 MB model, coverage limits, quotas.

PyPI README: done (2026-11-29). `mcp-server/README.md` is written for users of the package (uvx install, Claude
Desktop / Claude Code config with keys in `env`, free key limits, first-run ingest and the ~70 MB model, airline
coverage and hand-saved pages, data folder, limits). All links are full GitHub URLs; `tests/test_package.py` fails on a
relative link and checks the `mcp-name: io.github.rkZ-10/india-flights-mcp` marker. `twine check --strict` passes on
both the wheel and the sdist. Two packaging fixes came with it: an `india-flights-mcp` console script (the package
only had `travel-mcp`, so `uvx india-flights-mcp` wouldn't have run anything) with `--version` / `--help`, and the
licence text in the wheel (`mcp-server/LICENSE`, a tested copy of the root one). Developer notes that were in the old
README live in docs/setup.md, docs/mcp-server.md and docs/development.md.

## Released

| Where | What | Date | Verified |
|---|---|---|---|
| TestPyPI | `india-flights-mcp` 0.1.0, an earlier build (wheel `2d665033e18bc7e82cd698ac532cbd3cb4d3cdf7b4fa5fa73888951e7cf6bdba`) | 2026-11-29 | Owner: hash matched; `--version` and `travel-rag sources` from a clean install |
| PyPI | [`india-flights-mcp` 0.1.0](https://pypi.org/project/india-flights-mcp/): wheel `3ce7ad6c55628b3b5301a4479af9ab938d5454a0b374e65fe1d348737ba6a128`, sdist `53348baebba258de3a4947bae485a6c3cd5fcb96020a17cf79e2838d12df0ee9` | 2026-11-29 | Owner: wheel hash. Re-checked the same day: both files downloaded with `pip download --no-deps` match these hashes and the local `dist/` they were uploaded from |
| MCP Registry | `io.github.rkZ-10/india-flights-mcp` 0.1.0, pointing at the PyPI package | 2026-11-29 | Owner: status active (ownership check passed) |
| GitHub release | [v0.1.0](https://github.com/rkZ-10/travel-assistant/releases/tag/v0.1.0) with `india-flights-mcp-0.1.0.mcpb` (`76bf3fb68552ff7202a12ba3750d8bb151d7989d8300efdc1f0f96b619c946d2`, the local file uploaded; not re-downloaded) | 2026-11-29 | Owner: installed in Claude Desktop: 7 tools (no AirLabs key), `get_api_usage` and `list_policy_sources` OK, index built |

Phase 4 (TestPyPI, then PyPI) and Phase 5 (MCP Registry, then the bundle) are done. Phase 6 (docs: the main README's
"Use it in Claude", this record, decision 18) is done.

0.1.1, rebuilt 2026-11-29 with `build_policy_index`, **not uploaded** (SHA-256; `twine check --strict` and `mcpb validate` pass; the wheel was run
from a clean folder with `uv tool run --isolated`, and the unpacked bundle with its own `uv run --directory` command):

| File | Bytes | SHA-256 |
|---|---|---|
| `india_flights_mcp-0.1.1-py3-none-any.whl` | 58,940 | `670e5ca9fef21f2a5f1dbb41e31a0c4b3e63d1ad2582f2799c80d006ecbf4e1f` |
| `india_flights_mcp-0.1.1.tar.gz` | 47,733 | `2fc1e534cb35c1ffbf959ee859643d37fd2ead81f259ed25d5d60c912812bb67` |
| `india-flights-mcp-0.1.1.mcpb` | 160,621 | `e011b9f4594d2a5808bf20816c63d6decc21029c74b10c998152929273dbff2f` |

Found after release, fixed in 0.1.1:
- Tool hints in the bundle named plain `travel-rag`, which isn't on a bundle user's PATH. A `bundle` run mode now
  gives the uvx form.
- The DGCA 2019 note told installed users to "uncomment the entry below" in a file they can't edit. That step now shows
  in a checkout only.
- `ingest` printed `fetched` for hand-saved pages read from disk and `failed` for ones not saved yet. They're now
  `read from file` and `not saved`.
- A bundle user without uv of their own had no way to build the policy index. The new `build_policy_index` tool runs
  the same ingest in the background (one run at a time; `list_policy_sources` reports it), and the bundle and uvx
  hints name it first. The server instructions say to call it only when the user asks or after telling them.

## Releasing the next version

The owner runs every upload; never put a token in a file or on a command line. Commands are as in the 0.1.0 runbook
below, with the new version in the file names.

1. **Version.** Set `version` in `mcp-server/pyproject.toml`. `server.json` (twice) and `manifest.json` carry copies
   because their formats need one; `tests/test_package.py` fails until they match. Run the mcp-server tests.
2. **Build.** Clear `mcp-server/dist`, then `uv build --no-sources`, `twine check --strict`, `mcpb validate` and
   `mcpb pack` to `dist/india-flights-mcp-<version>.mcpb`. Record the three SHA-256 hashes in the build table below.
   Any later rebuild changes them.
3. **Clean install test.** In an empty folder outside the repo, with a fresh `TRAVEL_MCP_DATA_DIR`, run
   `uv tool run --isolated --from <wheel>` for `india-flights-mcp --version` and `travel-rag sources`.
4. **TestPyPI.** Upload, download the wheel back with `pip download --no-deps` and compare its hash. A version
   number can be uploaded only once per index, so a bad upload means a new version.
5. **PyPI.** Upload, download the wheel back and compare its hash, then run `uvx --refresh india-flights-mcp --version`.
6. **MCP Registry.** After the PyPI page is live: `mcp-publisher validate`, `login github`, `publish server.json`;
   check that the registry search shows the new version.
7. **GitHub release.** Push the commits, then `gh release create v<version>` with the `.mcpb` and short notes. Install
   it in Claude Desktop and check `get_api_usage` and `list_policy_sources`.
8. **Record it.** Add a row per index to [Released](#released) with the date and hashes, and update
   `CLAUDE.md`'s status.

## Phases 4–5: release runbook as run for 0.1.0 (the owner ran every upload)

Prepared and checked: `mcp-server/server.json` (from `mcp-publisher init`, v1.8.21), `mcp-server/manifest.json` and
`.mcpbignore` (MCPB manifest 0.4, `uv` server type), and `tests/test_package.py`, which keeps both in step with
`pyproject.toml`, the README's `mcp-name` line and the variables `config.py` reads.

What was checked, and what couldn't be:

| Item | Result |
|---|---|
| `india-flights-mcp` on PyPI | Free (JSON API 404, 2026-11-29) |
| `india-flights-mcp` on TestPyPI | **Not checked**: test.pypi.org's robots.txt disallows everything for `*`; the upload shows it |
| sdist + wheel | Built, `twine check --strict` passes; sdist has no tests, scripts, lock, `server.json` or bundle files |
| `server.json` | `mcp-publisher validate` passes against the live registry |
| `manifest.json` | `mcpb validate` passes (mcpb 2.1.2); bundle packs to 26 files, 152 KB, unsigned |
| Bundle runs | Unpacked and started with the manifest's own command (`uv run --directory <bundle> --frozen india-flights-mcp`, offline from the uv cache): installed mode, 7 tools with the AirLabs field unfilled, missing-key messages correct |
| Not tested before release | A real install in Claude Desktop; the registry's ownership check (needs the PyPI page live); the `io.github.rkZ-10` namespace casing at `publish`. All three worked at release (see [Released](#released)) |

A client that leaves an optional field unfilled may pass the literal `${user_config.airlabs_key}`; `config.py`
treats any `${...}` value as unset, so the status tools stay off rather than calling AirLabs with a placeholder.

### Commands, in order (PowerShell, from the repo root)

Tokens: never put a token in a file or on the command line. `twine` prompts; enter `__token__` as the username and
paste the token as the password. Use a TestPyPI token for TestPyPI and a PyPI token scoped to this project once it
exists.

**1. Build** (repeat after any change):

0.1.0, built 2026-11-29 after tidying the `travel-rag sources` hints and released (SHA-256):

| File | SHA-256 |
|---|---|
| `india_flights_mcp-0.1.0-py3-none-any.whl` | `3ce7ad6c55628b3b5301a4479af9ab938d5454a0b374e65fe1d348737ba6a128` |
| `india_flights_mcp-0.1.0.tar.gz` | `53348baebba258de3a4947bae485a6c3cd5fcb96020a17cf79e2838d12df0ee9` |
| `india-flights-mcp-0.1.0.mcpb` | `76bf3fb68552ff7202a12ba3750d8bb151d7989d8300efdc1f0f96b619c946d2` |

TestPyPI keeps the earlier 0.1.0 build (wheel `2d665033...bdba`, sdist `b39a3d7b...cf70`), uploaded and tested
2026-11-29; an index never accepts a second file under the same name, so it stays there. PyPI is a separate index and
gets the build above. Steps 2 and 3 are done; step 3's hash is the TestPyPI file.


```powershell
cd mcp-server
Remove-Item -Recurse -Force dist -ErrorAction SilentlyContinue
python -m uv build --no-sources -o dist
python -m uv tool run twine check --strict dist/*.whl dist/*.tar.gz
npx -y @anthropic-ai/mcpb@2.1.2 validate manifest.json
npx -y @anthropic-ai/mcpb@2.1.2 pack . dist/india-flights-mcp-0.1.0.mcpb
```

**2. Upload to TestPyPI**:

```powershell
python -m uv tool run twine upload --repository-url https://test.pypi.org/legacy/ dist/*.whl dist/*.tar.gz
```

**3. Install from TestPyPI in a clean folder.** Only our wheel comes from TestPyPI (`--no-deps`); its dependencies
come from PyPI, so a look-alike package on TestPyPI can't be pulled in:

```powershell
$t = New-Item -ItemType Directory -Force "$env:TEMP\ifm-testpypi"; Set-Location $t
python -m pip download --no-deps --index-url https://test.pypi.org/simple/ india-flights-mcp==0.1.0 -d .
Get-FileHash .\india_flights_mcp-0.1.0-py3-none-any.whl     # must be 2D665033E18BC7E82CD698AC532CBD3CB4D3CDF7B4FA5FA73888951E7CF6BDBA
python -m uv tool run --isolated --from .\india_flights_mcp-0.1.0-py3-none-any.whl india-flights-mcp --version
python -m uv tool run --isolated --from .\india_flights_mcp-0.1.0-py3-none-any.whl travel-rag sources
```

Also open https://test.pypi.org/project/india-flights-mcp/ and check the README renders.

**4. Upload to PyPI**, then check it from a clean cache:

```powershell
Set-Location "<repo>\mcp-server"
python -m uv tool run twine upload dist/*.whl dist/*.tar.gz
python -m uv tool run --isolated --refresh india-flights-mcp --version
$t = New-Item -ItemType Directory -Force "$env:TEMP\ifm-pypi"
python -m pip download --no-deps india-flights-mcp==0.1.0 -d $t
Get-FileHash "$t\india_flights_mcp-0.1.0-py3-none-any.whl"   # must be 3CE7AD6C55628B3B5301A4479AF9AB938D5454A0B374E65FE1D348737BA6A128
```

**5. MCP Registry** (after the PyPI page is live: the registry reads the `mcp-name:` line from it). Get
`mcp-publisher` v1.8.21 and check it against the release's checksums file:

```powershell
$r = "https://github.com/modelcontextprotocol/registry/releases/download/v1.8.21"
$d = New-Item -ItemType Directory -Force "$env:USERPROFILE\tools\mcp-publisher"
Invoke-WebRequest "$r/mcp-publisher_windows_amd64.tar.gz" -OutFile "$d\mcp-publisher.tar.gz"
Invoke-WebRequest "$r/registry_1.8.21_checksums.txt" -OutFile "$d\checksums.txt"
(Get-FileHash "$d\mcp-publisher.tar.gz").Hash.ToLower()
Select-String mcp-publisher_windows_amd64.tar.gz "$d\checksums.txt"      # the two hashes must match
tar -xzf "$d\mcp-publisher.tar.gz" -C $d
Set-Location "<repo>\mcp-server"
& "$d\mcp-publisher.exe" validate server.json
& "$d\mcp-publisher.exe" login github        # opens a GitHub device-code sign-in; sign in as rkZ-10
& "$d\mcp-publisher.exe" publish server.json
```

Check: https://registry.modelcontextprotocol.io/v0/servers?search=io.github.rkZ-10/india-flights-mcp

**6. Claude Desktop bundle: test, then publish as a release asset.** Install `dist\india-flights-mcp-0.1.0.mcpb`
by double-clicking it, or in Claude Desktop via **Settings → Extensions → Advanced settings → Install Extension…**.
Enter the SerpApi key (required) and, if you have one, the AirLabs key; enable it. The first start takes a minute
while Claude's `uv` installs the dependencies. Test in a new chat: "What's my API usage?" and "Which policy sources
are indexed?" (neither spends a search). Uninstall the checkout-based `travel-assistant` entry from
`claude_desktop_config.json` first if you don't want two copies of the tools. The bundle uses the same per-user data
folder as `uvx`, so `uvx --from india-flights-mcp travel-rag ingest` (after step 4) builds its policy index.

Publish it as an asset on a GitHub release, after pushing the commits:

```powershell
gh release create v0.1.0 mcp-server/dist/india-flights-mcp-0.1.0.mcpb --title "india-flights-mcp 0.1.0" --notes "MCP server for Indian domestic flights. PyPI: https://pypi.org/project/india-flights-mcp/ . Claude Desktop: download the .mcpb and open it."
```

The download link is then `https://github.com/rkZ-10/travel-assistant/releases/download/v0.1.0/india-flights-mcp-0.1.0.mcpb`.
Optional: `mcpb sign` to remove the "not signed" warning (needs a signing certificate).

