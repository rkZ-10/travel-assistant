"""travel-rag save-pages: a temp folder stands in for Downloads; no browser opens, no request is made."""
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from travel_mcp.rag import save_pages as sp
from travel_mcp.rag.sources import Source

POLICY_HTML = (
    "<html><head><title>Fees</title></head><body><h1>Fees and charges</h1>"
    "<h2>Cancellation</h2><p>" + "Cancellation charges for domestic Saver fares are listed below. " * 12 + "</p>"
    "<table><tr><th>Fare</th><th>Fee</th></tr><tr><td>Saver</td><td>3,499</td></tr></table></body></html>"
)
BLOCK_HTML = (
    "<html><body><h1>Access Denied</h1><p>You don't have permission to access this page on this server.</p>"
    "<p>" + "Reference details for the request follow. " * 10 + "</p></body></html>"
)
JS_SHELL = "<html><body><div id='root'></div><script>app()</script></body></html>"

HTML_SRC = Source(id="ig-fees", airline="6E", title="IndiGo fees", url="https://example.test/fees",
                  file="manual/ig-fees.html")
COMPLETE_SRC = Source(id="ix-faq", airline="IX", title="IX FAQ", url="https://example.test/faq",
                      file="manual/ix-faq.html", save_as="complete")
PDF_SRC = Source(id="ix-fees", airline="IX", title="IX fees", url="https://example.test/fees.pdf",
                 file="manual/ix-fees.pdf")


@pytest.fixture(autouse=True)
def no_browser_no_network(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("tests must not open a browser or make a request")

    monkeypatch.setattr(sp.webbrowser, "open", refuse)
    monkeypatch.setattr(httpx.Client, "send", refuse)
    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


@pytest.fixture
def dirs(tmp_path):
    downloads, rag = tmp_path / "Downloads", tmp_path / "rag"
    downloads.mkdir()
    return downloads, rag


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def run(pending, downloads, rag, saves, answers=(), timeout=5):
    """`saves`: one callable per browser visit, standing in for the person saving the page."""
    opened, said, answers = [], [], list(answers)
    visits = iter(saves)

    def open_url(url):
        opened.append(url)
        next(visits)(downloads)

    clock = FakeClock()
    results = sp.save_pages(
        pending, downloads, timeout=timeout, rag_dir=rag, open_url=open_url,
        ask=lambda _q: answers.pop(0), say=said.append, sleep=clock.sleep, clock=clock,
    )
    return results, opened, "\n".join(said)


def write(name, content):
    def save(downloads):
        p = downloads / name
        p.write_bytes(content if isinstance(content, bytes) else content.encode())
        return p
    return save


def nothing(_downloads):
    return None


# ------------------------------------------------------------------ selection ----
def test_pages_to_save_picks_missing_and_stale(tmp_path):
    rag = tmp_path / "rag"
    (rag / "manual").mkdir(parents=True)
    fresh = rag / "manual" / "ix-faq.html"
    fresh.write_text("x")
    stale = rag / "manual" / "ix-fees.pdf"
    stale.write_text("x")
    old = time.time() - 65 * 86400 - 3600  # an hour past day 65: Windows rounds file times, so never exactly on a day
    os.utime(stale, (old, old))
    srcs = [HTML_SRC, COMPLETE_SRC, PDF_SRC, Source(id="auto", airline="QP", title="t", url="https://x.test")]

    due = sp.pages_to_save(srcs, rag_dir=rag)
    assert [(s.id, r.split(",")[0]) for s, r in due] == [("ig-fees", "missing"), ("ix-fees", "saved 65 days ago")]
    assert [s.id for s, _ in sp.pages_to_save(srcs, rag_dir=rag, all_pages=True)] == ["ig-fees", "ix-faq", "ix-fees"]
    assert [s.id for s, _ in sp.pages_to_save(srcs, rag_dir=rag, only=["ix-faq"])] == ["ix-faq"]
    with pytest.raises(ValueError, match="not a hand-saved source: auto"):
        sp.pages_to_save(srcs, rag_dir=rag, only=["auto"])


def test_save_mode_comes_from_config():
    assert (HTML_SRC.save_mode, COMPLETE_SRC.save_mode, PDF_SRC.save_mode) == ("html", "complete", "pdf")
    from travel_mcp.rag.sources import load_sources

    modes = {s.id: s.save_mode for s in load_sources() if s.file}
    assert modes["airindiaexpress-baggage-faq"] == "complete"
    assert modes["airindiaexpress-fees"] == "pdf"
    assert {m for i, m in modes.items() if i.startswith(("indigo", "airindia-", "spicejet"))} == {"html"}


# ------------------------------------------------------------------ watching ----
def test_watcher_ignores_old_partial_and_wrong_type_files(dirs):
    downloads, _ = dirs
    (downloads / "old.html").write_text(POLICY_HTML)
    w = sp.Watcher(downloads, (".html", ".htm"))
    w.start()
    (downloads / "page.html.crdownload").write_text("partial")
    (downloads / "notes.txt").write_text("x")
    clock = FakeClock()
    assert w.wait(3, 1, clock.sleep, clock) is None
    (downloads / "new.htm").write_text(POLICY_HTML)
    assert w.wait(3, 1, clock.sleep, clock) == downloads / "new.htm"


def test_watcher_waits_for_the_size_to_settle(dirs):
    downloads, _ = dirs
    w = sp.Watcher(downloads, (".pdf",))
    w.start()
    f = downloads / "f.pdf"
    f.write_bytes(b"%PDF-1")
    sizes = iter([b"%PDF-12", b"%PDF-123", b"%PDF-123"])

    def sleep(_s):
        f.write_bytes(next(sizes, b"%PDF-123"))

    clock = FakeClock()
    real_sleep = clock.sleep
    assert w.wait(10, 1, lambda s: (sleep(s), real_sleep(s)), clock) == f
    assert f.read_bytes() == b"%PDF-123"


# ------------------------------------------------------------------ full flow ----
def test_html_page_is_checked_and_filed_under_the_expected_name(dirs):
    downloads, rag = dirs
    results, opened, said = run([(HTML_SRC, "missing")], downloads, rag,
                                [write("IndiGo Fees and Charges.html", POLICY_HTML)])
    dest = rag / "manual" / "ig-fees.html"
    assert opened == ["https://example.test/fees"]
    assert results == [sp.Result("ig-fees", "saved", str(dest))]
    assert dest.read_text() == POLICY_HTML and not (downloads / "IndiGo Fees and Charges.html").exists()
    assert '"Webpage, HTML only"' in said and "ig-fees.html" in said


def test_saved_file_keeps_its_time(dirs):
    downloads, rag = dirs
    when = time.time() - 3600

    def save(d):
        p = write("page.html", POLICY_HTML)(d)
        os.utime(p, (when, when))

    run([(HTML_SRC, "missing")], downloads, rag, [save])
    # ingest dates a hand-saved page by its file time
    assert abs((rag / "manual" / "ig-fees.html").stat().st_mtime - when) < 2


def test_block_page_is_rejected_and_old_copy_kept(dirs):
    downloads, rag = dirs
    dest = rag / "manual" / "ig-fees.html"
    dest.parent.mkdir(parents=True)
    dest.write_text("OLD COPY")
    results, _, said = run([(HTML_SRC, "stale")], downloads, rag, [write("p.html", BLOCK_HTML)], answers=["s"])
    assert results[0].status == "skipped" and "block or consent page" in results[0].detail
    assert dest.read_text() == "OLD COPY"
    assert "current copy is unchanged" in said and (downloads / "p.html").exists()


def test_js_shell_suggests_complete_and_retry_succeeds(dirs):
    downloads, rag = dirs
    results, opened, said = run(
        [(HTML_SRC, "missing")], downloads, rag,
        [write("shell.html", JS_SHELL), write("good.html", POLICY_HTML)], answers=["r"],
    )
    assert 'Try "Webpage, Complete"' in said
    assert opened == ["https://example.test/fees"] * 2  # retry reopens the page
    assert results[0].status == "saved"
    assert (rag / "manual" / "ig-fees.html").read_text() == POLICY_HTML


def test_complete_save_moves_the_files_folder_too(dirs):
    downloads, rag = dirs
    dest = rag / "manual" / "ix-faq.html"
    (rag / "manual" / "ix-faq_files").mkdir(parents=True)
    (rag / "manual" / "ix-faq_files" / "stale.css").write_text("old")
    dest.write_text("OLD")

    def save(d):
        (d / "Baggage FAQ_files").mkdir()
        (d / "Baggage FAQ_files" / "app.js").write_text("js")
        write("Baggage FAQ.html", POLICY_HTML)(d)

    results, _, said = run([(COMPLETE_SRC, "stale")], downloads, rag, [save])
    assert results[0].status == "saved"
    assert dest.read_text() == POLICY_HTML
    assert sorted(p.name for p in (rag / "manual" / "ix-faq_files").iterdir()) == ["app.js"]
    assert not (rag / "manual" / "ix-faq.html.old").exists() and not (rag / "manual" / "ix-faq_files.old").exists()
    assert not (downloads / "Baggage FAQ_files").exists()
    assert '"Webpage, Complete"' in said


def test_pdf_mode_waits_for_a_pdf_and_rejects_a_fake_one(dirs, monkeypatch):
    downloads, rag = dirs
    results, _, said = run(
        [(PDF_SRC, "missing")], downloads, rag,
        [lambda d: (write("viewer.html", POLICY_HTML)(d), write("fees.pdf", b"not a pdf at all")(d))],
        answers=["s"],
    )
    assert results[0].status == "skipped" and "isn't a PDF" in results[0].detail
    assert "save the PDF itself" in said

    good_md = "# Fees\n\n| Fare | Fee |\n|---|---|\n| Value | 3,000 |\n" + "Fee details for domestic travel. " * 20
    monkeypatch.setattr(sp, "_extract", lambda raw, ct, hint: (good_md, None, "application/pdf"))
    results, _, _ = run([(PDF_SRC, "missing")], downloads, rag, [write("fees-2.pdf", b"%PDF-1.7 real enough")])
    assert results[0].status == "saved"
    assert (rag / "manual" / "ix-fees.pdf").read_bytes() == b"%PDF-1.7 real enough"


def test_html_source_rejects_a_pdf(dirs):
    downloads, rag = dirs
    results, _, _ = run([(HTML_SRC, "missing")], downloads, rag, [write("x.html", b"%PDF-1.7")], answers=["s"])
    assert "is a PDF" in results[0].detail


def test_timeout_then_skip(dirs):
    downloads, rag = dirs
    results, _, said = run([(HTML_SRC, "missing")], downloads, rag, [nothing], answers=["s"], timeout=3)
    assert results == [sp.Result("ig-fees", "skipped", results[0].detail)]
    assert "no new .html/.htm file appeared" in results[0].detail
    assert not (rag / "manual" / "ig-fees.html").exists()


def test_failed_move_restores_the_old_copy(dirs, monkeypatch):
    downloads, rag = dirs
    dest = rag / "manual" / "ig-fees.html"
    dest.parent.mkdir(parents=True)
    dest.write_text("OLD COPY")
    new = downloads / "n.html"
    new.write_text(POLICY_HTML)

    def broken_move(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(sp.shutil, "move", broken_move)
    with pytest.raises(OSError):
        sp.install(new, HTML_SRC, rag)
    assert dest.read_text() == "OLD COPY" and new.exists()


def test_summary():
    assert "Nothing to save" in sp.summary([])
    text = sp.summary([sp.Result("a", "saved", "/x"), sp.Result("b", "skipped", "timed out")])
    assert text.startswith("Saved 1 of 2") and "skipped b: timed out" in text


# ------------------------------------------------------------------------ CLI ----
def test_cli_saves_and_skips_ingest(dirs, monkeypatch, capsys):
    from travel_mcp.rag import cli

    downloads, rag = dirs
    monkeypatch.setattr(sp, "RAG_DIR", rag)
    monkeypatch.setattr(cli, "load_sources", lambda: [HTML_SRC, COMPLETE_SRC])

    def fake_save_pages(pending, downloads_dir, timeout):
        assert [s.id for s, _ in pending] == ["ig-fees"] and downloads_dir == downloads and timeout == 7
        return [sp.Result("ig-fees", "saved", "x")]

    monkeypatch.setattr(sp, "save_pages", fake_save_pages)
    ingested = []
    monkeypatch.setattr(cli, "_ingest", lambda *a, **k: ingested.append(a) or 0)
    code = cli.main(["save-pages", "--only", "ig-fees", "--downloads", str(downloads), "--timeout", "7", "--no-ingest"])
    out = capsys.readouterr().out
    assert code == 0 and ingested == [] and "Skipping ingest" in out and "Saved 1 of 1" in out

    code = cli.main(["save-pages", "--only", "ig-fees", "--downloads", str(downloads), "--timeout", "7"])
    assert code == 0 and [s.id for s in ingested[0][1]] == ["ig-fees"]  # ingests only what was saved


def test_cli_rejects_unknown_id_and_missing_downloads(dirs, monkeypatch, capsys):
    from travel_mcp.rag import cli

    downloads, rag = dirs
    monkeypatch.setattr(sp, "RAG_DIR", rag)
    monkeypatch.setattr(cli, "load_sources", lambda: [HTML_SRC])
    assert cli.main(["save-pages", "--only", "nope"]) == 2
    assert "not a hand-saved source" in capsys.readouterr().out
    assert cli.main(["save-pages", "--downloads", str(downloads / "missing")]) == 2
    assert "Downloads folder not found" in capsys.readouterr().out


def test_all_and_only_are_exclusive():
    from travel_mcp.rag import cli

    with pytest.raises(SystemExit):
        cli.main(["save-pages", "--all", "--only", "x"])


def test_now_is_timezone_aware():
    # pages_to_save compares against file times in UTC
    assert sp.pages_to_save([], now=datetime.now(timezone.utc) - timedelta(days=1)) == []


def test_per_source_hints_name_each_command_once():
    from travel_mcp.rag.coverage import how_to_add
    from travel_mcp.rag.sources import staleness_warning

    missing = Source(id="m", airline="6E", title="t", url="https://a.test/p", file="manual/never-saved.html")
    for hint in (how_to_add(missing), staleness_warning(missing, "2020-01-01T00:00:00+00:00")):
        assert "save-pages" not in hint  # said once at the end, not on every source
        assert hint.count("travel-rag") == 1 and "(" not in hint.replace("days ago", "")


def test_coverage_mentions_save_pages_once():
    from travel_mcp.rag.coverage import coverage

    srcs = [HTML_SRC, PDF_SRC, COMPLETE_SRC]
    msg = coverage(["6E", "IX"], set(), srcs).message
    assert msg.count("save-pages") == 1 and msg.count("https://example.test/") == 3


def _sources_output(monkeypatch, capsys, mode, indexed=()):
    from travel_mcp import config
    from travel_mcp.rag import cli

    auto = Source(id="qp-bags", airline="QP", title="Akasa baggage", url="https://example.test/qp")
    monkeypatch.setattr(config, "RUN_MODE", mode)
    monkeypatch.setattr(cli, "load_sources", lambda: [HTML_SRC, PDF_SRC, auto])
    monkeypatch.setattr(cli, "load_snapshot", lambda s: None)
    monkeypatch.setattr(cli, "_index", lambda _s: type("I", (), {"indexed_source_ids": lambda self: set(indexed)})())
    assert cli.main(["sources"]) == 0
    return capsys.readouterr().out


def test_sources_layout(monkeypatch, capsys):
    out = _sources_output(monkeypatch, capsys, "path")
    lines = out.splitlines()
    assert "NOT INDEXED" not in out and "not fetched" not in out
    assert sum("not indexed" in line for line in lines[:7]) == 3
    i = next(n for n, line in enumerate(lines) if line.startswith("ig-fees"))
    assert lines[i + 1] == "    page:    https://example.test/fees"
    assert lines[i + 2].startswith("    save as: ") and lines[i + 2].endswith("ig-fees.html")
    assert not lines[i + 3].startswith("    ") or lines[i + 3].startswith("    page:")  # next source's lines
    assert out.count("save-pages") == 1 and "2 page(s) to save from a browser" in out
    assert "Indexed: nothing yet" in out and "Not indexed: " in out
    assert "Run `travel-rag ingest` to fetch and index the other 1 page(s), and any you saved yourself." in out
    assert out.count("travel-rag ingest") == 1
    assert "uvx" not in out


def test_sources_commands_follow_the_run_mode(monkeypatch, capsys):
    out = _sources_output(monkeypatch, capsys, "uvx")
    assert "`uvx --from india-flights-mcp travel-rag save-pages`" in out
    assert out.count("uvx --from") == out.count("travel-rag") == 2  # save-pages and ingest, once each

    out = _sources_output(monkeypatch, capsys, "unknown")
    assert out.count("uvx --from") == 1 and out.strip().splitlines()[-1].startswith("If `travel-rag` isn't found")
