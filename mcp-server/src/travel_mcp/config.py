"""Settings and where files live.

Two modes:
- **checkout**: running from this repo (editable install). Data in `<repo>/.data`, policy pages in
  `<repo>/rag`, keys from `<repo>/.env` (python-dotenv handles Windows CRLF).
- **installed**: from a wheel (pip, uvx, an MCP client). Data in the per-user data dir
  (`platformdirs`), policy pages in `<data dir>/rag`, keys from the environment the client passes.

`TRAVEL_MCP_DATA_DIR` and `TRAVEL_MCP_RAG_DIR` override either mode.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from platformdirs import user_data_dir

from . import DIST_NAME

PACKAGE_DIR = Path(__file__).resolve().parent


def find_checkout(package_dir: Path = PACKAGE_DIR) -> Path | None:
    """The repo root if this package is the source tree in a checkout (src layout), else None."""
    root = package_dir.parents[2] if len(package_dir.parents) > 2 else None
    if root and (root / "mcp-server" / "pyproject.toml").is_file() and package_dir == (
        root / "mcp-server" / "src" / "travel_mcp"
    ):
        return root
    return None


CHECKOUT_ROOT = find_checkout()


def load_env_file(checkout: Path | None = CHECKOUT_ROOT) -> None:
    """Read <repo>/.env in a checkout. Installed copies get keys from the MCP client's env."""
    if checkout:
        load_dotenv(checkout / ".env")


def resolve_data_dir(env: Mapping[str, str] = os.environ, checkout: Path | None = CHECKOUT_ROOT) -> Path:
    if p := (env.get("TRAVEL_MCP_DATA_DIR") or "").strip():
        return Path(p)
    if checkout:
        return checkout / ".data"
    return Path(user_data_dir(DIST_NAME, appauthor=False))


def resolve_rag_dir(env: Mapping[str, str] = os.environ, checkout: Path | None = CHECKOUT_ROOT) -> Path:
    """Snapshots and hand-saved pages (`manual/`). In a checkout this stays `<repo>/rag` even when
    TRAVEL_MCP_DATA_DIR points elsewhere, so a temporary data dir doesn't lose the policy pages."""
    if p := (env.get("TRAVEL_MCP_RAG_DIR") or "").strip():
        return Path(p)
    if checkout:
        return checkout / "rag"
    return resolve_data_dir(env, checkout) / "rag"


def pages_path(rel: str, rag_dir: Path | None = None, checkout: Path | None = CHECKOUT_ROOT) -> str:
    """A file in the policy pages folder, as messages should name it: `rag/<rel>` in a checkout,
    the full path when installed (the user has no repo to be relative to)."""
    base = rag_dir or RAG_DIR
    if checkout and base == checkout / "rag":
        return f"rag/{rel}"
    return str(base / rel)


def rag_command(sub: str, checkout: Path | None = CHECKOUT_ROOT) -> str:
    """How to run `travel-rag <sub>` in this mode, for messages."""
    if checkout:
        return f"`uv run travel-rag {sub}` in mcp-server/"
    return f"`travel-rag {sub}` (installed with uvx: `uvx --from india-flights-mcp travel-rag {sub}`)"


def ingest_command(checkout: Path | None = CHECKOUT_ROOT) -> str:
    return rag_command("ingest", checkout)


def missing_key_message(name: str, checkout: Path | None = CHECKOUT_ROOT) -> str:
    if checkout:
        return f"{name} is not set in .env"
    return f"{name} is not set. Add it to this server's `env` in your MCP client's config"


load_env_file()  # before the RAG paths are resolved, so .env can set TRAVEL_MCP_RAG_DIR too
RAG_DIR = resolve_rag_dir()


def ensure_manual_dir(rag_dir: Path | None = None) -> Path:
    """Create the folder that 'save this page as ...' hints point to, so a new install has it."""
    d = (rag_dir or RAG_DIR) / "manual"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass(frozen=True)
class Settings:
    serpapi_key: str | None
    airlabs_key: str | None
    data_dir: Path
    prefs_dir: Path | None = None  # defaults to data_dir; evals point this at a per-case temp dir
    currency: str = "INR"
    country: str = "in"
    language: str = "en"
    # Monthly request budgets (free plans). Calls stop at `budget_stop_ratio` of these.
    serpapi_monthly_budget: int = 250
    airlabs_monthly_budget: int = 1000
    budget_stop_ratio: float = 0.9
    # Cache TTLs in seconds
    search_ttl: int = 20 * 60  # booking links last ~30 min; reuse leaves >=10 min on them
    status_ttl: int = 5 * 60

    @classmethod
    def load(cls) -> "Settings":
        load_env_file()

        def clean(name: str) -> str | None:
            value = (os.getenv(name) or "").strip()
            # A client that doesn't fill an optional field may pass its placeholder through as-is
            # (e.g. "${user_config.airlabs_key}" from a .mcpb manifest): that's no key, not a bad one.
            if value.startswith("${") and value.endswith("}"):
                return None
            return value or None

        return cls(
            serpapi_key=clean("SERPAPI_KEY"),
            airlabs_key=clean("AIRLABS_API_KEY"),
            data_dir=resolve_data_dir(),
            serpapi_monthly_budget=int(os.getenv("SERPAPI_MONTHLY_BUDGET", 250)),
            airlabs_monthly_budget=int(os.getenv("AIRLABS_MONTHLY_BUDGET", 1000)),
            prefs_dir=Path(p) if (p := os.getenv("TRAVEL_MCP_PREFS_DIR")) else None,
            # Evals pin search results for a day so repeated runs are free and comparable.
            search_ttl=int(os.getenv("TRAVEL_MCP_SEARCH_TTL", 20 * 60)),
        )
