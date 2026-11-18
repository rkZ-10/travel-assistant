"""Travel Assistant MCP server (distributed as india-flights-mcp)."""
from importlib.metadata import PackageNotFoundError, version

DIST_NAME = "india-flights-mcp"

try:  # pyproject.toml is the only place the version is written
    __version__ = version(DIST_NAME)
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0.0.0+unknown"
