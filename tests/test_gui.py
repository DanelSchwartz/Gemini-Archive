import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import time
import zipfile

import pytest

PySide6 = pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication  # noqa: E402

from gemini_exporter import gui  # noqa: E402
from test_core import CID, REAL1, REAL2, make_zip, rec  # noqa: E402

BASE = "Takeout/My Activity/Gemini Apps/"
OTHER = "bbbbbb222222"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_until(app, pred, timeout=90):
    end = time.time() + timeout
    while time.time() < end and not pred():
        app.processEvents()
        time.sleep(0.01)
    return pred()


def wait_page(app, win, page, timeout=90):
    return wait_until(app, lambda: win.stack.currentIndex() == page, timeout)


def wait_loaded(app, win, cid, timeout=90):
    return wait_until(app, lambda: win.result is not None and win.current_id == cid and win._lthread is None, timeout)


def open_archive(app, w, paths):
    w.stack.setCurrentIndex(gui.PAGE_IMPORT)
    w.add_paths(paths)
    w._index_archive()
    assert wait_page(app, w, gui.PAGE_BROWSER)


def two_conv_zip(tmp_path):
    return make_zip(tmp_path / "a.zip", [
        rec("2026-01-02T00:00:00Z", "second", cid=CID),
        rec("2026-01-01T00:00:00Z", "first", cid=CID),
        rec("2026-02-01T00:00:00Z", "newer chat", cid=OTHER),
        rec("2026-01-15T00:00:00Z", "שלום עולם", cid="cccccc333333", html="<p>שלום <b>hello</b></p>"),
    ])


# ---- the URL workflow is gone -------------------------------------------------------------------
def test_starts_on_instructions_and_has_no_url_input(app):
    w = gui.MainWindow()
    assert w.stack.currentIndex() == gui.PAGE_HELP
    for name in ("url_edit", "id_label", "url_error", "ref"):
        assert not hasattr(w, name), name
    assert "url" not in " ".join(n for n in dir(gui) if n.startswith("PAGE_")).lower()


# ---- indexing + sidebar -------------------------------------------------------------------------
def test_full_workflow_synthetic(app, tmp_path):
    z = two_conv_zip(tmp_path)
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"nope")
    w = gui.MainWindow()
    w.stack.setCurrentIndex(gui.PAGE_IMPORT)
    w.add_paths([z, str(bad), z])
    assert len(w.selected_paths()) == 1 and "not a valid ZIP" in w.import_msg.text()
    w._index_archive()
    assert wait_page(app, w, gui.PAGE_BROWSER)
    assert w.sidebar.count() == 3
    ids = [w.sidebar.item(i).data(gui.Qt.ItemDataRole.UserRole) for i in range(3)]
    assert ids == [OTHER, "cccccc333333", CID]                      # newest activity first
    assert "newer chat" in w.sidebar.item(0).text() and "record" in w.sidebar.item(0).text()
    # first conversation is selected automatically and loaded lazily
    assert wait_loaded(app, w, OTHER) and w.result.record_count == 1
    w.select_conversation(CID)
    assert wait_loaded(app, w, CID)
    assert [r.prompt for r in w.result.records] == ["first", "second"]   # chronological
    assert w.txt_btn.isEnabled() and w.html_btn.isEnabled()
    assert w.export_to("txt", str(tmp_path / "o.txt"), notify=False)
    assert w.export_to("html", str(tmp_path / "o.html"), notify=False)
    txt = (tmp_path / "o.txt").read_text(encoding="utf-8")
    assert "first" in txt and "second" in txt and "newer chat" not in txt     # only the selected conversation
    assert "newer chat" not in (tmp_path / "o.html").read_text(encoding="utf-8")
    w.zip_list.setCurrentRow(0)
    w.zip_list.item(0).setSelected(True)
    w._remove_selected()
    assert w.selected_paths() == [] and not w.find_btn.isEnabled()


def test_search_filters_by_title_and_clears(app, tmp_path):
    w = gui.MainWindow()
    open_archive(app, w, [two_conv_zip(tmp_path)])
    w.search.setText("newer")
    assert w.visible_count() == 1
    w.search.setText("שלום")                                         # Hebrew
    assert w.visible_count() == 1
    w.search.setText(CID)                                           # by id
    assert w.visible_count() == 1
    w.search.setText("zzz-no-match")
    assert w.visible_count() == 0 and "0 of 3" in w.count_label.text()
    w.search.clear()
    assert w.visible_count() == 3


def test_rapid_switching_ends_on_last_selection(app, tmp_path):
    w = gui.MainWindow()
    open_archive(app, w, [two_conv_zip(tmp_path)])
    for cid in (CID, OTHER, "cccccc333333", CID):
        w.select_conversation(cid)
    assert wait_loaded(app, w, CID)
    assert [r.prompt for r in w.result.records] == ["first", "second"]


def test_reselecting_uses_cache_without_a_second_load(app, tmp_path):
    w = gui.MainWindow()
    open_archive(app, w, [two_conv_zip(tmp_path)])
    w.select_conversation(CID)
    assert wait_loaded(app, w, CID)
    w.select_conversation(OTHER)
    assert wait_loaded(app, w, OTHER)
    w.select_conversation(CID)
    assert w.current_id == CID and w._lthread is None               # shown immediately from cache


def test_records_without_url_stay_accounted_for(app, tmp_path):
    z = make_zip(tmp_path / "a.zip", [
        {"title": "Created Gemini Canvas titled X", "time": "2026-01-01T00:00:00Z"},
        {"title": "Cleared previous feedback", "time": "2026-01-01T00:01:00Z"},
        rec("2026-01-01T00:02:00Z", "hi", cid=CID),
    ])
    w = gui.MainWindow()
    open_archive(app, w, [z])
    assert w.sidebar.count() == 1 and "2 records have no conversation" in w.audit_label.text()
    out = tmp_path / "audit.json"
    w.save_audit_to(str(out))
    a = json.loads(out.read_text(encoding="utf-8"))
    assert a["unassigned_records"] == 2 and len(a["unassigned_keys"]) == 2
    assert a["scanned_records"] == a["assigned_records"] + a["unassigned_records"]


def test_archive_with_no_conversations_disables_export(app, tmp_path):
    z = make_zip(tmp_path / "a.zip", [{"title": "Cleared previous feedback", "time": "2026-01-01T00:00:00Z"}])
    w = gui.MainWindow()
    open_archive(app, w, [z])
    assert w.sidebar.count() == 0 and not w.txt_btn.isEnabled() and not w.html_btn.isEnabled()


def test_missing_json_reports_and_returns(app, tmp_path, monkeypatch):
    p = tmp_path / "n.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("Takeout/readme.txt", "x")
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a, **k: None)
    w = gui.MainWindow()
    w.stack.setCurrentIndex(gui.PAGE_IMPORT)
    w.add_paths([str(p)])
    w._index_archive()
    assert wait_page(app, w, gui.PAGE_IMPORT)
    assert "My Activity.json" in w.import_msg.text() and w._ithread is None


# ---- attachments across ZIPs through the GUI export ----------------------------------------------
def test_html_export_links_attachments_from_another_zip(app, tmp_path):
    z1 = make_zip(tmp_path / "1.zip", [rec("2026-01-01T00:00:00Z", "pic", cid=CID, attachedFiles=["p.jpg", "gone.jpg"])])
    z2 = tmp_path / "2.zip"
    with zipfile.ZipFile(z2, "w") as zf:
        zf.writestr(BASE + "p.jpg", b"\xff\xd8data")
    w = gui.MainWindow()
    open_archive(app, w, [z1, str(z2)])
    assert wait_loaded(app, w, CID)
    out = tmp_path / "exp"
    out.mkdir()
    assert w.export_to("html", str(out / "c.html"), notify=False)
    page = (out / "c.html").read_text(encoding="utf-8")
    assert (out / "attachments" / "p.jpg").read_bytes() == b"\xff\xd8data"
    assert "attachments/p.jpg" in page and "not in archive" in page and "attachments/gone.jpg" not in page


# ---- chat rendering -----------------------------------------------------------------------------
def test_render_conversation_roles_order_hebrew_and_sanitizing(app, tmp_path):
    z = make_zip(tmp_path / "a.zip", [
        rec("2026-01-02T00:00:00Z", "second <b>q</b>", cid=CID, html="<p>ans2</p><script>alert(1)</script>"),
        rec("2026-01-01T00:00:00Z", "שאלה ראשונה", cid=CID, html="<p>תשובה <b>bold</b></p>"),
        rec("2026-01-03T00:00:00Z", "no answer", cid=CID, html=None),
    ])
    w = gui.MainWindow()
    open_archive(app, w, [z])
    assert wait_loaded(app, w, CID)
    h = gui.render_conversation(w.result)
    assert h.index("שאלה ראשונה") < h.index("second") < h.index("no answer")
    assert h.count(">You<") == 3 and h.count(">Gemini<") == 3
    assert "תשובה" in h and "<script" not in h.lower() and "&lt;b&gt;q&lt;/b&gt;" in h      # prompt escaped, response sanitized
    assert "No response recorded." in h and "alert(1)" not in h


# ---- real archives ------------------------------------------------------------------------------
@pytest.mark.skipif(not (os.path.isfile(REAL1) and os.path.isfile(REAL2)), reason="real archives not available")
def test_real_archive_sidebar_and_largest_conversation(app, tmp_path):
    w = gui.MainWindow()
    open_archive(app, w, [REAL1, REAL2])
    idx = w.index
    assert w.sidebar.count() == len(idx.conversations) >= 1268
    assert idx.scanned_records == 9274 and idx.unassigned_records == 289
    assert sum(c.record_count for c in idx.conversations.values()) + idx.unassigned_records == idx.scanned_records
    w.select_conversation(CID)
    assert wait_loaded(app, w, CID)
    assert w.result.record_count >= 539
    dts = [r.dt for r in w.result.records]
    assert all(dts) and dts == sorted(dts)
    out = tmp_path / "real"
    out.mkdir()
    assert w.export_to("txt", str(out / "r.txt"), notify=False)
    assert w.export_to("html", str(out / "r.html"), notify=False)
    assert len(os.listdir(out / "attachments")) >= 180


# ---- batch B: a failed load must not strand a pending selection -----------------------------------
def test_failed_load_starts_the_pending_selection_and_disables_export(app, tmp_path, monkeypatch):
    z = two_conv_zip(tmp_path)
    w = gui.MainWindow()
    open_archive(app, w, [z])
    assert wait_loaded(app, w, OTHER)
    real_load = gui.load_conversation

    def flaky(idx, cid, prog=None, canc=None):
        if cid == CID:
            time.sleep(0.3)                     # keep the worker busy so the next click arrives while loading
            raise gui.TakeoutError("simulated read failure")
        return real_load(idx, cid, prog, canc)

    monkeypatch.setattr(gui, "load_conversation", flaky)
    w.select_conversation(CID)                  # will fail
    w.select_conversation("cccccc333333")       # chosen while the failing load is still running
    assert wait_loaded(app, w, "cccccc333333")
    assert w.result.record_count == 1 and w.txt_btn.isEnabled()


def test_failed_load_shows_error_and_blocks_export(app, tmp_path, monkeypatch):
    w = gui.MainWindow()
    open_archive(app, w, [two_conv_zip(tmp_path)])
    assert wait_loaded(app, w, OTHER)
    monkeypatch.setattr(gui, "load_conversation", lambda *a, **k: (_ for _ in ()).throw(gui.TakeoutError("boom")))
    w.select_conversation(CID)
    assert wait_until(app, lambda: "Could not load" in w.summary.text() and w._lthread is None)
    assert not w.txt_btn.isEnabled() and not w.html_btn.isEnabled() and w.result is None

def test_theme_toggle_available_on_initial_screen(app):
    s = gui._settings()
    prev_saved = s.value("theme", None)
    w = gui.MainWindow()
    try:
        w.show()
        app.processEvents()
        assert w.stack.currentIndex() == gui.PAGE_HELP
        assert w.theme_btn.isVisible()
        initial = w.theme
        w.theme_btn.click()
        assert w.theme != initial
    finally:
        if prev_saved is None:
            s.remove("theme")
        else:
            s.setValue("theme", prev_saved)
