"""Where files live: running from a checkout vs installed from a wheel."""
from pathlib import Path

from travel_mcp.config import (
    CHECKOUT_ROOT, PACKAGE_DIR, find_checkout, resolve_data_dir, resolve_rag_dir,
)


def make_checkout(tmp_path: Path) -> Path:
    pkg = tmp_path / "repo" / "mcp-server" / "src" / "travel_mcp"
    pkg.mkdir(parents=True)
    (tmp_path / "repo" / "mcp-server" / "pyproject.toml").write_text("[project]\n")
    return pkg


def make_installed(tmp_path: Path) -> Path:
    pkg = tmp_path / "venv" / "Lib" / "site-packages" / "travel_mcp"
    pkg.mkdir(parents=True)
    return pkg


def test_tests_run_from_a_checkout():
    assert CHECKOUT_ROOT == PACKAGE_DIR.parents[2]
    assert (CHECKOUT_ROOT / "mcp-server" / "pyproject.toml").is_file()


def test_checkout_detected_only_for_the_src_layout(tmp_path):
    assert find_checkout(make_checkout(tmp_path)) == tmp_path / "repo"
    assert find_checkout(make_installed(tmp_path)) is None


def test_checkout_mode_uses_repo_dirs(tmp_path):
    root = find_checkout(make_checkout(tmp_path))
    assert resolve_data_dir({}, root) == root / ".data"
    assert resolve_rag_dir({}, root) == root / "rag"


def test_checkout_keeps_repo_rag_dir_when_data_dir_is_overridden(tmp_path):
    root = find_checkout(make_checkout(tmp_path))
    env = {"TRAVEL_MCP_DATA_DIR": str(tmp_path / "elsewhere")}
    assert resolve_data_dir(env, root) == tmp_path / "elsewhere"
    assert resolve_rag_dir(env, root) == root / "rag"


def test_installed_mode_uses_the_user_data_dir(tmp_path):
    assert find_checkout(make_installed(tmp_path)) is None
    data = resolve_data_dir({}, None)
    assert data.name == "india-flights-mcp"
    assert "site-packages" not in data.parts
    assert resolve_rag_dir({}, None) == data / "rag"


def test_installed_mode_overrides(tmp_path):
    env = {"TRAVEL_MCP_DATA_DIR": str(tmp_path / "d")}
    assert resolve_data_dir(env, None) == tmp_path / "d"
    assert resolve_rag_dir(env, None) == tmp_path / "d" / "rag"
    env["TRAVEL_MCP_RAG_DIR"] = str(tmp_path / "pages")
    assert resolve_rag_dir(env, None) == tmp_path / "pages"


def test_blank_override_is_ignored(tmp_path):
    root = find_checkout(make_checkout(tmp_path))
    assert resolve_data_dir({"TRAVEL_MCP_DATA_DIR": "  "}, root) == root / ".data"


def test_messages_name_repo_paths_in_a_checkout(tmp_path):
    from travel_mcp.config import ingest_command, missing_key_message, pages_path

    root = find_checkout(make_checkout(tmp_path))
    assert pages_path("manual/x.html", root / "rag", root) == "rag/manual/x.html"
    assert ingest_command("checkout") == "`travel-rag ingest`"
    assert missing_key_message("SERPAPI_KEY", root) == "SERPAPI_KEY is not set in .env"


def test_messages_name_real_paths_when_installed(tmp_path):
    from travel_mcp.config import ingest_command, missing_key_message, pages_path

    rag = tmp_path / "data" / "rag"
    assert pages_path("manual/x.html", rag, None) == str(rag / "manual/x.html")
    assert ingest_command("path") == ingest_command("unknown") == "`travel-rag ingest`"
    assert ingest_command("uvx") == "`uvx --from india-flights-mcp travel-rag ingest`"
    msg = missing_key_message("SERPAPI_KEY", None)
    assert ".env" not in msg and "MCP client" in msg


def test_manual_dir_is_created_for_new_installs(tmp_path):
    from travel_mcp.config import ensure_manual_dir

    rag = tmp_path / "data" / "rag"
    assert ensure_manual_dir(rag) == rag / "manual" and (rag / "manual").is_dir()
    assert ensure_manual_dir(rag) == rag / "manual"  # idempotent


def test_unfilled_placeholders_and_blanks_mean_no_key(monkeypatch):
    from travel_mcp.config import Settings

    monkeypatch.setenv("SERPAPI_KEY", "real-key")
    for unset in ["${user_config.airlabs_key}", "", "   "]:
        monkeypatch.setenv("AIRLABS_API_KEY", unset)
        s = Settings.load()
        assert s.airlabs_key is None, repr(unset)
        assert s.serpapi_key == "real-key"


def test_run_mode(tmp_path):
    from travel_mcp.config import run_mode, uvx_footer

    root = find_checkout(make_checkout(tmp_path))
    found = lambda _name: "/bin/travel-rag"  # noqa: E731
    uvx_env = str(tmp_path / "uv" / "cache" / "archive-v0" / "LaXUNBp8")
    assert run_mode(root, uvx_env, {"UV": "uv"}, found) == "checkout"
    assert run_mode(None, uvx_env, {"UV": "uv"}, found) == "uvx"  # uvx puts travel-rag on PATH for the run only
    assert run_mode(None, str(tmp_path / ".venv"), {"UV": "uv"}, found) == "unknown"  # uv run, e.g. the bundle
    assert run_mode(None, str(tmp_path / ".venv"), {}, found) == "path"  # pip install, uv tool install
    assert run_mode(None, str(tmp_path / ".venv"), {}, lambda _n: None) == "unknown"
    assert uvx_footer("unknown") and not any(uvx_footer(m) for m in ("checkout", "uvx", "path"))


def test_bundle_mode_uses_the_uvx_form(tmp_path):
    from travel_mcp.config import rag_command, run_mode, uvx_footer

    bundle = tmp_path / "Claude Extensions" / "local.mcpb.someone.india-flights-mcp"
    (bundle / ".venv").mkdir(parents=True)
    (bundle / "manifest.json").write_text("{}")
    # Claude Desktop runs the bundle with `uv run --directory <bundle>`: UV is set and travel-rag is
    # on the child's PATH, yet nothing is on the user's.
    assert run_mode(None, str(bundle / ".venv"), {"UV": "uv"}, lambda _n: "x") == "bundle"
    assert rag_command("ingest", "bundle") == "`uvx --from india-flights-mcp travel-rag ingest`"
    assert uvx_footer("bundle") is None


def test_mcp_hints_follow_the_run_mode():
    from travel_mcp.guidance import list_policy_sources_description as describe

    assert "`uvx --from india-flights-mcp travel-rag save-pages`" in describe("bundle")
    assert "`uvx --from india-flights-mcp travel-rag save-pages`" in describe("uvx")
    assert "uvx" not in describe("path") and "`travel-rag save-pages`" in describe("path")
    unknown = describe("unknown")  # plain form, plus the uvx form said once
    assert unknown.count("uvx --from") == 1 and unknown.count("travel-rag save-pages") == 1


def test_tests_never_touch_real_folders():
    import tempfile

    from travel_mcp import config

    tmp = Path(tempfile.gettempdir()).resolve()
    for p in (config.RAG_DIR, config.resolve_data_dir()):
        assert tmp in Path(p).resolve().parents and "travel-mcp-tests-" in str(p)


def test_bundle_and_uvx_hints_name_the_build_tool():
    from travel_mcp.config import index_step

    for mode in ("bundle", "uvx"):
        step = index_step(mode=mode)
        assert step.startswith("call the build_policy_index tool (or run `uvx --from india-flights-mcp travel-rag ingest`")
        assert "with refresh=true" in index_step(refresh=True, mode=mode) and "--refresh" in index_step(True, mode)
    for mode in ("checkout", "path", "unknown"):
        assert index_step(mode=mode) == "run `travel-rag ingest`"


def test_instructions_say_when_to_build_the_index():
    from travel_mcp.guidance import instructions

    for status in (True, False):
        text = " ".join(instructions(status).split())
        assert "build_policy_index fetches the official airline and DGCA pages; call it only when the user asks, " \
               "or after telling them it will." in text
        assert len(instructions(status)) <= 2000
