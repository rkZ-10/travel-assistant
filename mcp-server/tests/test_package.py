"""The package as PyPI and the MCP Registry will see it."""
import re
import tomllib
from pathlib import Path

import pytest

from travel_mcp.server import main

PKG = Path(__file__).resolve().parents[1]
README = (PKG / "README.md").read_text(encoding="utf-8")
PYPROJECT = tomllib.loads((PKG / "pyproject.toml").read_text(encoding="utf-8"))

_MD_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)")  # [text](target) and ![alt](target)
_HTML_LINK = re.compile(r"""(?:href|src)\s*=\s*["']([^"']+)""", re.I)
_REF_LINK = re.compile(r"^\s*\[[^\]]+\]:\s*(\S+)", re.M)


def link_targets(md: str) -> list[str]:
    return _MD_LINK.findall(md) + _HTML_LINK.findall(md) + _REF_LINK.findall(md)


def test_readme_links_are_absolute():
    """PyPI shows the README without the repo, so a relative link (../docs/x.md, src/...) is broken there."""
    targets = link_targets(README)
    assert targets, "no links found: the link pattern is broken"
    relative = [t for t in targets if not re.match(r"(https?://|mailto:|#)", t)]
    assert relative == [], relative


def test_link_check_catches_relative_links():
    bad = "See [docs](../docs/mcp-server.md), ![img](images/a.png), <a href='src/x.py'>x</a>\n[r]: ./y.md"
    assert [t for t in link_targets(bad) if not t.startswith("http")] == [
        "../docs/mcp-server.md", "images/a.png", "src/x.py", "./y.md"
    ]


def test_readme_has_the_registry_ownership_marker():
    # The MCP Registry checks the PyPI description for this line before accepting the server.
    assert "mcp-name: io.github.rkZ-10/india-flights-mcp" in README
    assert PYPROJECT["project"]["name"] == "india-flights-mcp"


def test_readme_names_the_real_commands_and_variables():
    scripts = PYPROJECT["project"]["scripts"]
    assert scripts["india-flights-mcp"] == scripts["travel-mcp"] == "travel_mcp.server:main"
    assert "travel-rag" in scripts
    for needed in ["uvx india-flights-mcp", "SERPAPI_KEY", "AIRLABS_API_KEY", "travel-rag ingest", "70 MB",
                   "TRAVEL_MCP_DATA_DIR", "india-flights-mcp"]:
        assert needed in README, needed


def test_license_copy_matches_the_repo_root():
    root = PKG.parent / "LICENSE"
    assert (PKG / "LICENSE").read_bytes() == root.read_bytes()


def test_version_and_help_exit_without_starting_the_server(capsys):
    from travel_mcp import __version__

    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0 and capsys.readouterr().out.strip() == f"india-flights-mcp {__version__}"
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0 and "SERPAPI_KEY" in capsys.readouterr().out


# ----------------------------------------------------- registry and bundle ----
import json  # noqa: E402

SERVER_JSON = json.loads((PKG / "server.json").read_text(encoding="utf-8"))
MANIFEST = json.loads((PKG / "manifest.json").read_text(encoding="utf-8"))
VERSION = PYPROJECT["project"]["version"]
KEYS = {"SERPAPI_KEY": True, "AIRLABS_API_KEY": False}  # name -> required


def test_keys_are_the_ones_the_code_reads():
    config = (PKG / "src" / "travel_mcp" / "config.py").read_text(encoding="utf-8")
    for name in KEYS:
        assert f'clean("{name}")' in config, name


def test_server_json_matches_the_package():
    assert SERVER_JSON["name"] == "io.github.rkZ-10/india-flights-mcp"
    assert f"mcp-name: {SERVER_JSON['name']}" in README
    assert len(SERVER_JSON["description"]) <= 100  # registry limit
    assert SERVER_JSON["version"] == VERSION
    (pkg,) = SERVER_JSON["packages"]
    assert (pkg["registryType"], pkg["identifier"], pkg["version"], pkg["transport"]) == (
        "pypi", PYPROJECT["project"]["name"], VERSION, {"type": "stdio"}
    )
    env = {e["name"]: e for e in pkg["environmentVariables"]}
    assert set(env) == set(KEYS)
    for name, required in KEYS.items():
        assert env[name]["isRequired"] is required and env[name]["isSecret"] is True, name


def test_mcpb_manifest_matches_the_package():
    m = MANIFEST
    assert (m["manifest_version"], m["name"], m["version"]) == ("0.4", "india-flights-mcp", VERSION)
    server = m["server"]
    assert server["type"] == "uv" and (PKG / server["entry_point"]).is_file()
    args = server["mcp_config"]["args"]
    assert args[:3] == ["run", "--directory", "${__dirname}"] and args[-1] in PYPROJECT["project"]["scripts"]
    env = server["mcp_config"]["env"]
    assert set(env) == set(KEYS)
    for name, required in KEYS.items():
        field = env[name].removeprefix("${user_config.").removesuffix("}")
        cfg = m["user_config"][field]
        assert cfg["required"] is required and cfg["sensitive"] is True and cfg["type"] == "string", name
    tools = {t["name"] for t in m["tools"]}
    server_src = (PKG / "src" / "travel_mcp" / "server.py").read_text(encoding="utf-8")
    assert tools == set(re.findall(r"\n\s+(?:async )?def (\w+)\(", server_src.split("def build_server", 1)[1])) - {
        "plan_trip", "main"
    }


def test_bundle_leaves_out_private_and_unneeded_files():
    ignored = {l.strip() for l in (PKG / ".mcpbignore").read_text(encoding="utf-8").splitlines()
               if l.strip() and not l.startswith("#")}
    for must in ["tests/", "scripts/", ".venv/", ".env", ".data/", "server.json", "__pycache__/"]:
        assert must in ignored, must
