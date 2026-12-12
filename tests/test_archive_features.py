"""BiDi isolation, dir=auto / stray-bullet filtering, full-text search, JSON + PDF export, local timestamps."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import zipfile
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from gemini_exporter.export_json import write_json
from gemini_exporter.export_txt import render_txt
from gemini_exporter.htmltext import html_to_text
from gemini_exporter.indexer import build_index, load_conversation
from gemini_exporter.sanitize import sanitize_html
from test_core import CID, make_zip, rec

OTHER = "bbbbbb222222"


# 1. BiDi isolation in the sidebar -----------------------------------------------------------------
def test_item_text_has_bidi_isolates():
    pytest.importorskip("PySide6")
    from gemini_exporter import gui
    s = SimpleNamespace(title="שלום עולם?", first_dt=datetime(2026, 1, 1, 10, 0).astimezone(),
                        last_dt=datetime(2026, 1, 1, 10, 0).astimezone(), record_count=3)
    title, meta = gui.item_text(s).split("\n")
    assert title == "\u2068שלום עולם?\u2069"
    assert meta.startswith("\u2066") and meta.endswith("\u2069") and "3 records" in meta and "2026-01-01" in meta


# 2. dir="auto" + stray bullets ---------------------------------------------------------------------
def test_sanitize_injects_dir_auto_and_drops_dot_items():
    out = sanitize_html("<p>שלום:</p><h2>t</h2><blockquote>q</blockquote><table><tr><th>h</th><td>d</td></tr></table>"
                        "<ul><li>real</li><li>.</li><li>..</li><li>&nbsp;\u200b</li></ul><p>.</p><p> . </p><p><br></p>")
    for tag in ("p", "h2", "blockquote", "th", "td", "li"):
        assert f"<{tag} dir=\"auto\">" in out
    assert out.count("<li") == 1 and "real" in out
    assert out.count("<p") == 1                      # only the Hebrew paragraph survives
    assert sanitize_html("<ul><li>.</li><li>..</li></ul>") == ""   # the emptied list goes too
    assert sanitize_html('<p dir="rtl" onclick="x()">a</p>') == '<p dir="auto">a</p>'


def test_html_to_text_drops_dot_items():
    t = html_to_text("<p>.</p><p>intro</p><ul><li>one</li><li>.</li><li>..</li><li>two</li></ul><p>\u200b.\u200b</p>")
    assert t == "intro\n\n- one\n- two"
    assert html_to_text("<p>.</p><ul><li>.</li></ul>") == ""
    assert html_to_text("<pre>a.b</pre><p>x.</p>").count("a.b") == 1 and "x." in html_to_text("<p>x.</p>")


# 3. full-text search -------------------------------------------------------------------------------
def test_build_index_collects_search_text(tmp_path):
    z = make_zip(tmp_path / "a.zip", [
        rec("2026-01-01T00:00:00Z", "Hello  World", cid=CID, html="<p>The <b>Quokka</b> answer</p><script>evil()</script>"),
        rec("2026-01-02T00:00:00Z", "שלום", cid=OTHER, html="<ul><li>תשובה ייחודית</li></ul>"),
    ])
    idx = build_index([z])
    a, b = idx.conversations[CID].search_text, idx.conversations[OTHER].search_text
    assert "hello world" in a and "quokka answer" in a and "<b>" not in a and "evil" not in a
    assert "תשובה ייחודית" in b and "quokka" not in b
    assert idx.conversations[CID].search_text == idx.conversations[CID].search_text.lower()


def test_search_text_is_capped_and_deduplicated(tmp_path):
    big = "<p>" + "word " * 50_000 + "</p>"
    recs = [rec(f"2026-01-01T00:00:{i:02d}Z", "same prompt", cid=CID, html=big + str(i)) for i in range(20)]
    c = build_index([make_zip(tmp_path / "a.zip", recs)]).conversations[CID]
    assert len(c.search_text) <= 200_000 and c.search_text.count("same prompt") == 1


def test_gui_search_matches_message_content(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from test_gui import open_archive
    app = QApplication.instance() or QApplication([])
    z = make_zip(tmp_path / "a.zip", [rec("2026-01-01T00:00:00Z", "alpha", cid=CID, html="<p>zebra crossing</p>"),
                                      rec("2026-01-02T00:00:00Z", "beta", cid=OTHER, html="<p>other</p>")])
    w = gui_window()
    open_archive(app, w, [z])
    w.search.setText("zebra")
    assert w.visible_count() == 1
    w.search.setText("")
    assert w.visible_count() == 2
    w.close()


def gui_window():
    from gemini_exporter import gui
    return gui.MainWindow()


# 5 is in test_attachments.py ---------------------------------------------------------------------------
# 6. JSON + PDF -------------------------------------------------------------------------------------------
def _result(tmp_path, with_image=False):
    extra = {"attachedFiles": ["pic.png"]} if with_image else {}
    z = make_zip(tmp_path / "a.zip", [
        rec("2026-01-02T10:00:00Z", "second שאלה", cid=CID, html="<p>ans <b>2</b>:</p><pre>code line</pre><table><tr><td>c</td></tr></table>", **extra),
        rec("2026-01-01T10:00:00Z", "first", cid=CID, html="<p>תשובה</p>"),
    ])
    if with_image:   # add the picture to the same ZIP so attachments can be resolved
        with zipfile.ZipFile(z, "a") as zf:
            zf.writestr("Takeout/My Activity/Gemini Apps/pic.png",
                        bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"))
    return z, load_conversation(build_index([z]), CID)


def test_write_json(tmp_path):
    z, r = _result(tmp_path)
    out = tmp_path / "c.json"
    write_json(r, str(out))
    d = json.loads(out.read_text(encoding="utf-8"))
    assert d["conversation_id"] == CID and d["url"].endswith(CID) and d["title"] and d["exported_at"]
    assert d["counts"]["records"] == 2 and d["counts"]["prompts"] == 2 and d["date_range"]["start"] < d["date_range"]["end"]
    assert [x["prompt"] for x in d["records"]] == ["first", "second שאלה"]           # chronological
    r0 = d["records"][0]
    assert set(r0) == {"timestamp", "action", "prompt", "response_text", "response_html", "attachments"}
    assert "תשובה" in r0["response_text"] and "<p>" in r0["response_html"]
    assert "שאלה" in out.read_text(encoding="utf-8")                                  # not \u-escaped


def test_timestamps_are_local_not_utc(tmp_path):
    z, r = _result(tmp_path)
    txt = render_txt(r)
    assert "UTC" not in txt
    expect = r.records[0].dt.astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    assert expect in txt


def test_write_pdf(tmp_path):
    pytest.importorskip("PySide6.QtWebEngineCore")
    from PySide6.QtWidgets import QApplication
    from gemini_exporter.export_pdf import write_pdf
    QApplication.instance() or QApplication([])
    z, r = _result(tmp_path, with_image=True)
    assert r.attachment_count == 1
    out = tmp_path / "c.pdf"
    write_pdf(r, str(out), [z])
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 1000


def test_pdf_html_embeds_images_as_data_uris(tmp_path):
    from gemini_exporter.export_html import inline_image_links, render_html
    z, r = _result(tmp_path, with_image=True)
    links = inline_image_links(r, [z])
    assert links["pic.png"].startswith("data:image/png;base64,")
    page = render_html(r, links=links, mode="pdf")
    assert "src='data:image/png;base64," in page and "<script" not in page and "class='copy'" not in page
    assert "unicode-bidi:plaintext" in page and "overflow-wrap:anywhere" in page


# 1. QWebEngineView viewer with attachments ---------------------------------------------------------------
def test_viewer_renders_thumbnail_and_cleans_temp_dir(tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication
    from test_gui import open_archive, wait_loaded, wait_until
    app = QApplication.instance() or QApplication([])
    z, _ = _result(tmp_path, with_image=True)
    w = gui_window()
    open_archive(app, w, [z])
    assert wait_loaded(app, w, CID)
    tmp = w._tmp_dir
    assert tmp and os.path.basename(tmp).startswith("gemini_archive_")
    assert os.path.isfile(os.path.join(tmp, "attachments", "pic.png"))
    js = ("document.images.length+','+(document.images[0]?document.images[0].naturalWidth:-1)+','"
          "+(document.documentElement.scrollWidth<=document.documentElement.clientWidth)")
    box = {}

    def poll():
        box.pop("v", None)
        w.viewer.page().runJavaScript(js, lambda v: box.update(v=v))
        return wait_until(app, lambda: "v" in box, 5) and box["v"].startswith("1,") and not box["v"].split(",")[1] in ("0", "-1")

    import time
    end = time.time() + 30
    while time.time() < end and not poll():
        pass
    n, width, no_hscroll = box["v"].split(",")
    assert n == "1" and int(width) >= 1 and no_hscroll == "true"
    # link policy
    page = w.chat_page
    opened = []
    from gemini_exporter import gui
    orig = gui.QDesktopServices.openUrl
    gui.QDesktopServices.openUrl = staticmethod(lambda u: opened.append(u.toString()) or True)
    try:
        click = QWebEnginePage.NavigationType.NavigationTypeLinkClicked
        assert page.acceptNavigationRequest(QUrl("https://example.com/x"), click, True) is False
        assert page.acceptNavigationRequest(QUrl("mailto:a@b.c"), click, True) is False
        assert page.acceptNavigationRequest(QUrl.fromLocalFile(os.path.join(tmp, "attachments", "pic.png")), click, True) is False
        assert page.acceptNavigationRequest(QUrl.fromLocalFile(str(tmp_path / "a.zip")), click, True) is False   # outside temp dir
        assert page.acceptNavigationRequest(QUrl("http://x/"), QWebEnginePage.NavigationType.NavigationTypeTyped, True) is True
    finally:
        gui.QDesktopServices.openUrl = orig
    assert opened[0].startswith("https://example.com") and opened[1].startswith("mailto:")
    assert len(opened) == 3 and opened[2].endswith("attachments/pic.png")
    w.close()
    assert not os.path.exists(tmp)


# Long conversations (> setHtml limit) and the Dark/Light toggle ------------------------------------------
def _js(app, w, script, timeout=5):
    """Run JS in the viewer; None if no answer (a callback issued while a navigation commits is dropped, so callers poll)."""
    from test_gui import wait_until
    box = {}
    w.viewer.page().runJavaScript(script, lambda v: box.update(v=v))
    return box["v"] if wait_until(app, lambda: "v" in box, timeout) else None


def test_long_conversation_with_attachments_loads_in_viewer(tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    import time
    from PySide6.QtWidgets import QApplication
    from test_gui import open_archive, wait_loaded
    app = QApplication.instance() or QApplication([])
    filler = "<p>" + "שלום עולם lorem ipsum dolor sit amet " * 2400 + "</p>"          # ~90 KB of HTML each
    recs = [rec(f"2026-01-01T10:{i:02d}:00Z", f"q{i}", cid=CID, html=filler,
                **({"attachedFiles": ["pic.png"]} if i % 10 == 0 else {})) for i in range(30)]
    z = make_zip(tmp_path / "long.zip", recs)
    with zipfile.ZipFile(z, "a") as zf:
        zf.writestr("Takeout/My Activity/Gemini Apps/pic.png", bytes.fromhex(
            "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"))
    w = gui_window()
    open_archive(app, w, [z])
    assert wait_loaded(app, w, CID)
    from gemini_exporter.export_html import render_viewer_html
    html = render_viewer_html(w.result, w._att_links.get(CID))
    assert len(html.encode("utf-8")) > 2_500_000
    assert w.chat_page.active_url is not None, "large pages must be loaded from the session temp dir"
    tmp = w._tmp_dir
    assert os.path.dirname(w.chat_page.active_url.toLocalFile()) == os.path.normpath(tmp) or \
        os.path.samefile(os.path.dirname(w.chat_page.active_url.toLocalFile()), tmp)
    assert "Could not" not in w.summary.text()
    expected = 30 * 2
    end = time.time() + 40
    got = ""
    while time.time() < end:
        got = _js(app, w, "[...document.images].forEach(i=>i.loading='eager');document.querySelectorAll('.msg').length+','"
                          "+document.querySelectorAll('img.thumb').length+','+[...document.images].filter(i=>i.complete&&i.naturalWidth>0).length")
        if got == f"{expected},3,3":
            break
        time.sleep(0.2)
    assert got == f"{expected},3,3"                       # every bubble present, relative attachments/... thumbnails resolved
    assert os.path.isfile(os.path.join(tmp, "attachments", "pic.png"))
    w.close()


def test_navigation_allows_active_temp_page(tmp_path):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from gemini_exporter import gui
    page = gui.ChatPage()
    page.root = str(tmp_path)
    f = tmp_path / "_view_1.html"
    f.write_text("<p>x</p>")
    page.active_url = QUrl.fromLocalFile(str(f))
    click = QWebEnginePage.NavigationType.NavigationTypeLinkClicked
    opened = []
    orig = gui.QDesktopServices.openUrl
    gui.QDesktopServices.openUrl = staticmethod(lambda u: opened.append(u) or True)
    try:
        assert page.acceptNavigationRequest(QUrl.fromLocalFile(str(f)), click, True) is True       # the active page itself
        assert page.acceptNavigationRequest(QUrl.fromLocalFile(str(f)), QWebEnginePage.NavigationType.NavigationTypeTyped, True) is True
        assert not opened                                                                            # never handed to the OS
    finally:
        gui.QDesktopServices.openUrl = orig


def test_display_error_is_reported_not_silent(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtWidgets import QApplication
    from test_gui import open_archive, wait_loaded
    app = QApplication.instance() or QApplication([])
    z = make_zip(tmp_path / "a.zip", [rec("2026-01-01T00:00:00Z", "x", cid=CID)])
    w = gui_window()
    monkeypatch.setattr(w, "_extract_attachments", lambda r: (_ for _ in ()).throw(RuntimeError("boom")))
    open_archive(app, w, [z])
    assert wait_loaded(app, w, CID)
    assert "Could not display this conversation" in w.summary.text() and "boom" in w.summary.text()
    assert w.txt_btn.isEnabled()                            # exports still work
    w._on_render_terminated(0, 9)                           # renderer crash is survivable and explained
    assert "stopped working" in w.summary.text()
    w.close()


def test_theme_toggle_persists_and_syncs_viewer(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from test_gui import open_archive, wait_loaded
    from gemini_exporter import gui
    app = QApplication.instance() or QApplication([])
    ini = str(tmp_path / "s.ini")
    monkeypatch.setattr(gui, "_settings", lambda: QSettings(ini, QSettings.Format.IniFormat))
    z = make_zip(tmp_path / "a.zip", [rec("2026-01-01T00:00:00Z", "x", cid=CID)])
    w = gui.MainWindow()
    assert w.theme == "light" and w.theme_btn.text() == "Dark mode"
    open_archive(app, w, [z])
    assert wait_loaded(app, w, CID)
    w.theme_btn.click()
    assert w.theme == "dark" and w.theme_btn.text() == "Light mode"
    assert QApplication.palette().color(gui.QPalette.ColorRole.Window).name() == "#12141a"
    assert "#12141a" in QApplication.instance().styleSheet() and "#f6f7fb" not in QApplication.instance().styleSheet()
    assert "data-theme" in gui.render_conversation(w.result, None, "dark")
    from test_gui import wait_until
    assert wait_until(app, lambda: _js(app, w, "document.documentElement.getAttribute('data-theme')") == "dark", 30)
    w.close()
    w2 = gui.MainWindow()                                   # persisted across "restarts"
    assert w2.theme == "dark"
    w2.theme_btn.click()
    assert w2.theme == "light" and QSettings(ini, QSettings.Format.IniFormat).value("theme") == "light"
    w2.close()
