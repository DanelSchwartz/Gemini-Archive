"""PySide6 desktop GUI: import Takeout ZIPs, index every conversation, browse and export.

All heavy work (indexing, loading one conversation) runs in worker threads.
"""
from __future__ import annotations

import html as _h
import json
import os
import re
import shutil
import sys
import tempfile
from collections import OrderedDict

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPalette
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QProgressBar, QPushButton,
    QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from . import __version__
from . import attachments as _att
from .export_html import render_viewer_html, write_html, write_html_bundle
from .export_json import write_json
from .export_pdf import write_pdf
from .export_txt import write_txt
from .indexer import ArchiveIndex, audit_report, build_index, load_conversation
from .models import fmt_local
from .takeout import Cancelled, TakeoutError, check_zip

TAKEOUT_URL = "https://takeout.google.com/"
PAGE_HELP, PAGE_IMPORT, PAGE_PROGRESS, PAGE_BROWSER = range(4)
CACHE_SIZE = 8

STYLE = """
QWidget{font-size:14px;color:#1d2330}
QLabel{color:#1d2330;background:transparent}
QLineEdit,QListWidget,QPlainTextEdit,QTextBrowser{color:#1d2330;selection-background-color:#4f6bed;selection-color:#ffffff}
QLineEdit{placeholder-text-color:#5a6275}
QListWidget::item:selected{background:#dfe6ff;color:#14213d}
QListWidget::item:hover{background:#eef1fb;color:#14213d}
QPushButton{color:#1d2330}
QMessageBox,QDialog,QFileDialog{background:#f6f7fb;color:#1d2330}
QMessageBox QLabel,QDialog QLabel{color:#1d2330}
QToolTip{background:#ffffff;color:#1d2330;border:1px solid #c9cedb;padding:4px}
QMenu{background:#ffffff;color:#1d2330;border:1px solid #c9cedb}
QMenu::item:selected{background:#dfe6ff;color:#14213d}
QScrollBar:vertical{background:#f6f7fb;width:12px}
QScrollBar::handle:vertical{background:#c9cedb;border-radius:5px;min-height:24px}
QProgressBar{color:#1d2330}
QMainWindow,QStackedWidget>QWidget{background:#f6f7fb}
QSplitter::handle{background:#e3e6ee}
QLabel#title{font-size:26px;font-weight:700;color:#1d2330}
QLabel#subtitle{font-size:15px;color:#4a5266}
QLabel#h2{font-size:18px;font-weight:600;color:#1d2330}
QLabel#error{color:#b3261e;font-weight:600}
QLabel#ok{color:#1b6e3c;font-weight:600}
QLabel#note{color:#5a6275;font-size:12px}
QLabel#warning{background:#fff4e5;border:1px solid #f5a623;border-radius:8px;padding:10px;color:#6a4100;font-weight:600}
QLabel#convhead{background:#fff;border:1px solid #c9cedb;border-radius:8px;padding:10px}
QLineEdit{padding:9px;border:1px solid #c9cedb;border-radius:8px;background:#fff}
QLineEdit:focus{border-color:#4f6bed}
QPushButton{padding:9px 18px;border-radius:8px;border:1px solid #c9cedb;background:#fff}
QPushButton:hover{border-color:#4f6bed}
QPushButton#primary{background:#4f6bed;color:#fff;border:none;font-weight:600}
QPushButton#primary:hover{background:#3f58d0}
QPushButton:disabled{background:#e6e8ef;color:#9aa1b3;border-color:#e6e8ef}
QListWidget,QPlainTextEdit,QTextBrowser{background:#fff;border:1px solid #c9cedb;border-radius:8px}
QListWidget#sidebar::item{padding:8px 10px;border-bottom:1px solid #eef0f6}
QProgressBar{border:1px solid #c9cedb;border-radius:8px;text-align:center;height:22px;background:#fff}
QProgressBar::chunk{background:#4f6bed;border-radius:7px}
"""


# Dark theme = the light STYLE with every colour swapped through this map (one stylesheet, two palettes).
_DARK_MAP = {
    "#1d2330": "#e6e8ee", "#14213d": "#e6ecff", "#4f6bed": "#8fa3ff", "#3f58d0": "#a9b8ff",
    "#ffffff": "#1c1f27", "#f6f7fb": "#12141a", "#dfe6ff": "#2b3760", "#eef1fb": "#232837",
    "#c9cedb": "#363b49", "#e3e6ee": "#2c303b", "#eef0f6": "#262a35", "#4a5266": "#a3abbd",
    "#5a6275": "#9099ad", "#b3261e": "#ff8a80", "#1b6e3c": "#6fd39a", "#fff4e5": "#3a2e17",
    "#f5a623": "#b9770e", "#6a4100": "#ffcf8a", "#e6e8ef": "#262a35", "#9aa1b3": "#6b7385",
}
THEMES = ("light", "dark")
# QPalette roles -> (light, dark)
_PALETTE = {
    "Window": ("#f6f7fb", "#12141a"), "WindowText": ("#1d2330", "#e6e8ee"), "Base": ("#ffffff", "#1c1f27"),
    "AlternateBase": ("#f6f7fb", "#171a21"), "Text": ("#1d2330", "#e6e8ee"), "Button": ("#ffffff", "#1c1f27"),
    "ButtonText": ("#1d2330", "#e6e8ee"), "ToolTipBase": ("#ffffff", "#1c1f27"), "ToolTipText": ("#1d2330", "#e6e8ee"),
    "PlaceholderText": ("#5a6275", "#9099ad"), "Highlight": ("#4f6bed", "#5468d4"),
    "HighlightedText": ("#ffffff", "#ffffff"), "Link": ("#2f4bd0", "#8fa3ff"), "BrightText": ("#ffffff", "#ffffff"),
}
THEME_COLORS = {   # inline colours used in rich-text labels
    "light": {"err": "#b3261e", "warn": "#6a4100", "bg": "#f6f7fb"},
    "dark": {"err": "#ff8a80", "warn": "#ffcf8a", "bg": "#12141a"},
}


def build_style(theme: str) -> str:
    if theme != "dark":
        return STYLE
    def swap(m):
        h = m.group(0).lower()
        h = "#" + "".join(c * 2 for c in h[1:]) if len(h) == 4 else h
        return _DARK_MAP.get(h, m.group(0))
    return re.sub(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", swap, STYLE)


def build_palette(theme: str) -> QPalette:
    i = 1 if theme == "dark" else 0
    pal = QPalette()
    for role, cols in _PALETTE.items():
        pal.setColor(getattr(QPalette.ColorRole, role), QColor(cols[i]))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b7385" if i else "#9aa1b3"))
    return pal


def apply_theme(app, theme: str) -> None:
    app.setStyle("Fusion")          # Fusion + explicit palette: the OS dark/light setting can never produce unreadable text
    app.setPalette(build_palette(theme))
    app.setStyleSheet(build_style(theme))


def _settings() -> QSettings:
    return QSettings("GeminiArchive", "GeminiArchive")


class Worker(QObject):
    """Runs fn(progress, is_cancelled) off the GUI thread."""
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, cancel_msg="The operation was cancelled."):
        super().__init__()
        self.fn, self.cancel_msg = fn, cancel_msg
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:
        try:
            self.done.emit(self.fn(lambda f, m: self.progress.emit(f, m), lambda: self._cancel))
        except Cancelled:
            self.failed.emit(self.cancel_msg)
        except TakeoutError as exc:
            self.failed.emit(str(exc))
        except MemoryError:
            self.failed.emit("Not enough memory to process these files.")
        except Exception as exc:  # last resort: never crash the UI
            self.failed.emit(f"Unexpected error: {exc}")


class DropList(QListWidget):
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            e.acceptProposedAction()


def _label(text="", name=None, wrap=True, rich=False) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(wrap)
    if name:
        lb.setObjectName(name)
    if rich:
        lb.setTextFormat(Qt.TextFormat.RichText)
    return lb


# ------------------------------------------------------------------ rendering (pure, testable)
def _fmt_range(summ) -> str:
    if summ.first_dt is None or summ.last_dt is None:
        return "date unknown"
    a, b = summ.first_dt, summ.last_dt
    if a.date() == b.date():
        return f"{a:%Y-%m-%d %H:%M}"
    return f"{a:%Y-%m-%d} → {b:%Y-%m-%d %H:%M}"


def display_title(title: str) -> str:
    """Sidebar/viewer title: drop the literal 'Branched ' action word. Exports keep the Takeout text."""
    t = (title or "").strip()
    return t[len("Branched "):].strip() if t.startswith("Branched ") and len(t) > len("Branched ") else t


def default_filename(result, ext: str) -> str:
    """'<short title> - <id><ext>' with characters Windows forbids replaced; falls back to the id."""
    import re
    cid = result.ref.conversation_id
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", display_title(getattr(result, "title", ""))).strip(" ._")[:60].strip(" ._")
    return f"{stem} - {cid}{ext}" if stem else f"gemini-conversation-{cid}{ext}"


FSI, LRI, PDI = "\u2068", "\u2066", "\u2069"


def item_text(summ) -> str:
    """Sidebar text. The title is a first-strong isolate (Hebrew titles flow RTL) and the metadata line an
    LTR isolate, so a Hebrew title can never reorder the dates or the record count."""
    n = summ.record_count
    meta = f"{_fmt_range(summ)}  ·  {n} record{'s' if n != 1 else ''}"
    return f"{FSI}{display_title(summ.title)}{PDI}\n{LRI}{meta}{PDI}"


def render_conversation(result, links: dict | None = None, theme: str = "light") -> str:
    """Chat view HTML for the viewer (chronological: YOU on the right, GEMINI on the left)."""
    return render_viewer_html(result, links, theme)


EXEC_EXT = {".exe", ".bat", ".cmd", ".com", ".msi", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".jar",
            ".scr", ".lnk", ".hta", ".reg", ".dll", ".cpl", ".msc"}


class ChatPage(QWebEnginePage):
    """Links open outside the app: web/mail links in the browser, extracted attachments in the OS viewer."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root: str | None = None          # session temp dir; only files below it may be opened
        self.on_blocked = None
        self.active_url: QUrl | None = None   # the temp .html currently loaded via load() (large conversations)

    def _is_active(self, url) -> bool:
        a = self.active_url
        if a is None or not (url.isLocalFile() and a.isLocalFile()):
            return False
        return os.path.normcase(os.path.abspath(url.toLocalFile())) == os.path.normcase(os.path.abspath(a.toLocalFile()))

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        # Programmatic loads (setHtml/load/reload) and the active page itself are never "links the user clicked".
        if nav_type != QWebEnginePage.NavigationType.NavigationTypeLinkClicked or self._is_active(url):
            return True
        scheme = url.scheme().lower()
        if scheme in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
        elif url.isLocalFile():
            path = os.path.normcase(os.path.abspath(url.toLocalFile()))
            root = os.path.normcase(os.path.abspath(self.root)) if self.root else None
            ok = bool(root) and path.startswith(root + os.sep) and os.path.isfile(path) \
                and os.path.splitext(path)[1].lower() not in EXEC_EXT
            if ok:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            elif self.on_blocked:
                self.on_blocked(os.path.basename(path))
        return False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gemini Archive")
        self.resize(1180, 780)
        self.index: ArchiveIndex | None = None
        self.zip_paths: list[str] = []
        self.result = None
        self.current_id: str | None = None
        self._want: str | None = None
        self._cache: OrderedDict = OrderedDict()
        self._loading_id: str | None = None
        self._ithread = self._iworker = None   # indexing task
        self._lthread = self._lworker = None   # conversation load task
        self._blobs: dict = {}
        self._tmp_dir: str | None = None       # session temp dir for extracted attachments
        self._att_links: dict = {}             # conversation id -> {attachment name: relative link}
        self._view_n = 0
        self._crashed_cid: str | None = None
        self.theme = _settings().value("theme", "light")
        if self.theme not in THEMES:
            self.theme = "light"
        docs = os.path.join(os.path.expanduser("~"), "Documents")
        self._last_dir = docs if os.path.isdir(docs) else os.path.expanduser("~")
        central = QWidget()
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        topbar = QHBoxLayout()
        topbar.setContentsMargins(40, 14, 40, 0)
        topbar.addStretch(1)
        self.theme_btn = self._btn("", self.toggle_theme)
        self.theme_btn.setToolTip("Switch between the Light and Dark theme")
        topbar.addWidget(self.theme_btn)
        root_lay.addLayout(topbar)
        self.stack = QStackedWidget()
        root_lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        for build in (self._build_help, self._build_import, self._build_progress, self._build_browser):
            self.stack.addWidget(build())
        self.set_theme(self.theme, save=False)

    # ---------------------------------------------------------- helpers
    def _page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(40, 12, 40, 28)
        lay.setSpacing(12)
        return w, lay

    def _btn(self, text, slot, primary=False) -> QPushButton:
        b = QPushButton(text)
        if primary:
            b.setObjectName("primary")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(slot)
        return b

    def _row(self, *widgets, stretch_first=True) -> QHBoxLayout:
        r = QHBoxLayout()
        if stretch_first:
            r.addStretch(1)
        for w in widgets:
            r.addWidget(w)
        return r

    def _spawn(self, fn, progress_slot, done_slot, failed_slot, cancel_msg):
        th = QThread(self)
        wk = Worker(fn, cancel_msg)
        wk.moveToThread(th)
        th.started.connect(wk.run)
        wk.progress.connect(progress_slot)
        wk.done.connect(done_slot)
        wk.failed.connect(failed_slot)
        th.start()
        return th, wk

    @staticmethod
    def _stop(th, wk) -> None:
        if th:
            th.quit()
            th.wait(5000)
            th.deleteLater()
        if wk:
            wk.deleteLater()

    # ---------------------------------------------------------- theme
    def toggle_theme(self) -> None:
        self.set_theme("light" if self.theme == "dark" else "dark")

    def set_theme(self, theme: str, save: bool = True) -> None:
        """App-wide Light/Dark: palette + stylesheet for the desktop UI, data-theme for the chat view."""
        if theme not in THEMES:
            theme = "light"
        self.theme = theme
        apply_theme(QApplication.instance(), theme)
        if hasattr(self, "theme_btn"):
            self.theme_btn.setText("Light mode" if theme == "dark" else "Dark mode")
        if hasattr(self, "chat_page"):
            self.chat_page.setBackgroundColor(QColor(THEME_COLORS[theme]["bg"]))
            self.chat_page.runJavaScript(f"document.documentElement.setAttribute('data-theme','{theme}')")
            if self.result is not None and self.current_id == self.result.ref.conversation_id:
                self._set_summary(self.result)
        if save:
            _settings().setValue("theme", theme)

    # ---------------------------------------------------------- step 1: help
    def _build_help(self):
        w, lay = self._page()
        lay.addWidget(_label("Gemini Archive", "title"))
        lay.addWidget(_label("Browse every conversation in your Google Takeout archive and export any of them as TXT, HTML, PDF or JSON.", "subtitle"))
        lay.addWidget(_label('Important: Under My Activity, Activity records must be set to JSON (not HTML), and only "Gemini Apps" should be selected.', "warning"))
        steps = [
            "Open Google Takeout.", "Click <b>Deselect all</b>.",
            "Scroll down to <b>My Activity</b> and check its box (do NOT select the separate \"Gemini\" product, which only exports Gem configurations).",
            "Under <b>My Activity</b>, click <b>Multiple formats</b> and change <b>Activity records</b> from HTML to <b>JSON</b>, then click <b>OK</b>.",
            "Click <b>All activity data included</b>, click <b>Deselect all</b>, select <b>ONLY Gemini Apps</b>, and click <b>OK</b>.",
            "Click <b>Next step</b>.", "Click <b>Create export</b>.",
            "Wait until Google notifies you that the export is ready.", "Download the generated ZIP archive(s).",
        ]
        body = "<ol style='margin-left:-20px'>" + "".join(f"<li style='margin-bottom:5px'>{s}</li>" for s in steps) + "</ol>"
        lay.addWidget(_label(body, rich=True))
        lay.addWidget(_label("Google may split a large export into several ZIP files (for example ...-001.zip and ...-002.zip). Download all of them; you can select them together in the next step. You do not need to extract them.", "note"))
        lay.addLayout(self._row(self._btn("Open Google Takeout", lambda: QDesktopServices.openUrl(QUrl(TAKEOUT_URL))), stretch_first=False))
        lay.addStretch(1)
        lay.addWidget(_label("Privacy: everything happens on this computer. Nothing is uploaded, no Google sign-in is needed, and exported files may contain sensitive private conversation content - store them carefully.", "note"))
        lay.addLayout(self._row(self._btn("I've downloaded my Takeout files", lambda: self.stack.setCurrentIndex(PAGE_IMPORT), primary=True)))
        return w

    # ---------------------------------------------------------- step 2: import
    def _build_import(self):
        w, lay = self._page()
        lay.addWidget(_label("Select your Takeout ZIP files", "title"))
        lay.addWidget(_label("Drag and drop the ZIP files below, or use the button to browse. Select every ZIP from the export; the app finds 'My Activity.json' inside them automatically and lists all your conversations.", "subtitle"))
        self.zip_list = DropList()
        self.zip_list.files_dropped.connect(self.add_paths)
        lay.addWidget(self.zip_list, 1)
        self.import_msg = _label("", "error")
        self.import_info = _label("No files selected yet.", "note")
        lay.addWidget(self.import_msg)
        lay.addWidget(self.import_info)
        self.find_btn = self._btn("Open archive", self._index_archive, primary=True)
        self.find_btn.setEnabled(False)
        lay.addLayout(self._row(
            self._btn("Add ZIP files...", self._browse),
            self._btn("Remove selected", self._remove_selected),
            stretch_first=False))
        lay.addLayout(self._row(self._btn("Back", lambda: self.stack.setCurrentIndex(PAGE_HELP)), self.find_btn))
        return w

    def _browse(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Google Takeout ZIP files", os.path.join(os.path.expanduser("~"), "Downloads"), "ZIP archives (*.zip);;All files (*)")
        if paths:
            self.add_paths(paths)

    def selected_paths(self) -> list[str]:
        return [self.zip_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.zip_list.count())]

    def add_paths(self, paths) -> None:
        errors = []
        have = {os.path.normcase(p) for p in self.selected_paths()}
        for p in paths:
            p = os.path.normpath(p)
            if os.path.normcase(p) in have:
                continue
            chk = check_zip(p)
            if not chk.ok:
                errors.append(f"{os.path.basename(p) or p}: {chk.error}")
                continue
            tag = "contains My Activity.json" if chk.has_activity else "no Gemini activity file in this archive"
            item = QListWidgetItem(f"{p}    [{tag}]")
            item.setData(Qt.ItemDataRole.UserRole, p)
            item.setData(Qt.ItemDataRole.UserRole + 1, chk.has_activity)
            self.zip_list.addItem(item)
            have.add(os.path.normcase(p))
        self.import_msg.setText("\n".join(errors))
        self._refresh_import()

    def _remove_selected(self) -> None:
        for it in self.zip_list.selectedItems():
            self.zip_list.takeItem(self.zip_list.row(it))
        self._refresh_import()

    def _refresh_import(self) -> None:
        n = self.zip_list.count()
        act = sum(1 for i in range(n) if self.zip_list.item(i).data(Qt.ItemDataRole.UserRole + 1))
        self.find_btn.setEnabled(n > 0)
        if n == 0:
            self.import_info.setText("No files selected yet.")
        elif act == 0:
            self.import_info.setText(f"{n} file(s) selected, but none contains Takeout/My Activity/Gemini Apps/My Activity.json. Add the archive that holds it, or check that you exported Gemini Apps in JSON format.")
        else:
            self.import_info.setText(f"{n} file(s) selected; {act} contain(s) the Gemini activity file. Other archives are fine - they simply hold attachments.")

    # ---------------------------------------------------------- step 3: indexing
    def _build_progress(self):
        w, lay = self._page()
        lay.addStretch(1)
        lay.addWidget(_label("Indexing your archive...", "title"))
        self.prog_label = _label("Starting...", "subtitle")
        lay.addWidget(self.prog_label)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)
        lay.addWidget(_label("Archive checksums are verified and the activity file is streamed in a single pass, keeping memory use low. Conversation contents are loaded only when you open them.", "note"))
        self.cancel_btn = self._btn("Cancel", self._cancel_index)
        lay.addLayout(self._row(self.cancel_btn))
        lay.addStretch(2)
        return w

    def _index_archive(self) -> None:
        if self._ithread is not None:
            return
        paths = self.selected_paths()
        self.bar.setValue(0)
        self.prog_label.setText("Starting...")
        self.cancel_btn.setEnabled(True)
        self.stack.setCurrentIndex(PAGE_PROGRESS)
        self._pending_paths = paths
        self._ithread, self._iworker = self._spawn(
            lambda prog, canc: build_index(paths, prog, canc),
            self._on_index_progress, self._on_index_done, self._on_index_failed,
            "Indexing was cancelled.")

    def _cancel_index(self) -> None:
        if self._iworker:
            self._iworker.cancel()
            self.cancel_btn.setEnabled(False)
            self.prog_label.setText("Cancelling...")

    def _on_index_progress(self, frac: float, msg: str) -> None:
        self.bar.setValue(int(frac * 1000))
        self.prog_label.setText(msg)

    def _end_index(self) -> None:
        self._stop(self._ithread, self._iworker)
        self._ithread = self._iworker = None

    def _on_index_failed(self, msg: str) -> None:
        self._end_index()
        self.stack.setCurrentIndex(PAGE_IMPORT)
        self.import_msg.setText(msg)
        QMessageBox.warning(self, "Could not read the archive", msg)

    def _on_index_done(self, idx) -> None:
        self._end_index()
        self.index = idx
        self.zip_paths = list(self._pending_paths)
        self.result = None
        self.current_id = self._want = None
        self._cache.clear()
        self._att_links.clear()
        self._populate()
        self.stack.setCurrentIndex(PAGE_BROWSER)
        if self.sidebar.count():
            self.sidebar.setCurrentRow(0)

    # ---------------------------------------------------------- step 4: browser
    def _build_browser(self):
        w = QWidget()
        outer = QHBoxLayout(w)
        outer.setContentsMargins(12, 12, 12, 12)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split)
        # left: search + list
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(8)
        ll.addWidget(_label("Conversations", "h2"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search titles, messages, dates or IDs...")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        ll.addWidget(self.search)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setUniformItemSizes(True)
        self.sidebar.currentItemChanged.connect(self._on_select)
        ll.addWidget(self.sidebar, 1)
        self.count_label = _label("", "note")
        ll.addWidget(self.count_label)
        self.audit_label = _label("", "note")
        ll.addWidget(self.audit_label)
        lb = QHBoxLayout()
        lb.addWidget(self._btn("Change files", lambda: self.stack.setCurrentIndex(PAGE_IMPORT)))
        lb.addWidget(self._btn("Save audit report...", self._save_audit))
        ll.addLayout(lb)
        split.addWidget(left)
        # right: header + chat
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        rl.setSpacing(8)
        self.summary = _label("Select a conversation on the left.", "convhead", rich=True)
        rl.addWidget(self.summary)
        self.load_bar = QProgressBar()
        self.load_bar.setRange(0, 1000)
        self.load_bar.setFixedHeight(10)
        self.load_bar.setTextVisible(False)
        self.load_bar.hide()
        rl.addWidget(self.load_bar)
        self.viewer = QWebEngineView()
        self.chat_page = ChatPage(self.viewer)
        self.chat_page.renderProcessTerminated.connect(self._on_render_terminated)
        self.chat_page.on_blocked = lambda n: self.status.setText(f"Not opened (blocked file type or outside the archive): {n}")
        self.viewer.setPage(self.chat_page)
        rl.addWidget(self.viewer, 1)
        self.status = _label("", "note")
        self.export_msg = _label("", "ok")
        rl.addWidget(self.status)
        rl.addWidget(self.export_msg)
        self.txt_btn = self._btn("Export as TXT", lambda: self._export("txt"), primary=True)
        self.html_btn = self._btn("Export as HTML", lambda: self._export("html"), primary=True)
        self.pdf_btn = self._btn("Export as PDF", lambda: self._export("pdf"), primary=True)
        self.json_btn = self._btn("Export as JSON", lambda: self._export("json"), primary=True)
        self._export_btns = (self.txt_btn, self.html_btn, self.pdf_btn, self.json_btn)
        self._set_export_enabled(False)
        rl.addLayout(self._row(*self._export_btns))
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([360, 800])
        return w

    def _populate(self) -> None:
        idx = self.index
        self.sidebar.blockSignals(True)
        self.sidebar.clear()
        self._blobs = {}
        for c in idx.listing():                       # newest activity first
            it = QListWidgetItem(item_text(c))
            it.setData(Qt.ItemDataRole.UserRole, c.conversation_id)
            tip = f"{c.title}\nID: {c.conversation_id}\n{_fmt_range(c)}"
            if c.also_ids:
                tip += f"\nAlso linked: {len(c.also_ids)} other conversation URL(s)"
            if c.uncertain_records:
                tip += f"\n{c.uncertain_records} record(s) with uncertain ownership"
            it.setToolTip(tip)
            self.sidebar.addItem(it)
            self._blobs[c.conversation_id] = f"{c.title} {c.conversation_id} {_fmt_range(c)} {c.search_text}".lower()
        self.sidebar.blockSignals(False)
        self.search.clear()
        total = sum(c.record_count for c in idx.conversations.values())
        self.audit_label.setText(
            f"{total:,} records in {len(idx.conversations):,} conversations. "
            f"{idx.unassigned_records:,} records have no conversation (not listed, kept in the audit report). "
            f"{len(idx.uncertain):,} records have uncertain ownership.")
        self._update_count()
        self._clear_viewer()
        self.summary.setText("Select a conversation on the left.")

    def _clear_viewer(self) -> None:
        self.viewer.setHtml("")

    def _set_export_enabled(self, on: bool) -> None:
        for b in self._export_btns:
            b.setEnabled(on)

    def _filter(self, text: str) -> None:
        needle = text.strip().lower()
        for i in range(self.sidebar.count()):
            it = self.sidebar.item(i)
            it.setHidden(bool(needle) and needle not in self._blobs.get(it.data(Qt.ItemDataRole.UserRole), ""))
        self._update_count()

    def visible_count(self) -> int:
        return sum(1 for i in range(self.sidebar.count()) if not self.sidebar.item(i).isHidden())

    def _update_count(self) -> None:
        self.count_label.setText(f"Showing {self.visible_count():,} of {self.sidebar.count():,} conversations")

    # ---- selecting / loading one conversation
    def select_conversation(self, cid: str) -> None:
        for i in range(self.sidebar.count()):
            if self.sidebar.item(i).data(Qt.ItemDataRole.UserRole) == cid:
                self.sidebar.setCurrentRow(i)
                return

    def _on_select(self, cur, _prev) -> None:
        if cur is None:
            return
        self._want = cur.data(Qt.ItemDataRole.UserRole)
        self._show_wanted()

    def _show_wanted(self) -> None:
        cid = self._want
        if not cid or cid == self.current_id and self.result is not None:
            return
        if cid in self._cache:
            self._cache.move_to_end(cid)
            self._display(self._cache[cid])
            return
        if self._lthread is not None:      # a load is running; the latest selection starts when it finishes
            self.status.setText("Waiting for the previous conversation to finish loading...")
            return
        summ = self.index.conversations[cid]
        self._loading_id = cid
        self._set_export_enabled(False)
        self.summary.setText(f"<b>{_h.escape(summ.title)}</b><br>Loading {summ.record_count} records...")
        self.status.setText("Loading conversation...")
        self.load_bar.setValue(0)
        self.load_bar.show()
        idx = self.index
        self._lidx = idx                   # which archive this load belongs to
        self._lthread, self._lworker = self._spawn(
            lambda prog, canc: load_conversation(idx, cid, prog, canc),
            self._on_load_progress, self._on_load_done, self._on_load_failed, "Loading was cancelled.")

    def _on_load_progress(self, frac: float, msg: str) -> None:
        self.load_bar.setValue(int(frac * 1000))
        self.status.setText(msg)

    def _end_load(self) -> None:
        self._stop(self._lthread, self._lworker)
        self._lthread = self._lworker = None
        self.load_bar.hide()

    def _on_load_failed(self, msg: str) -> None:
        failed_id = self._loading_id
        self._end_load()
        self.status.setText("")
        if self._lidx is not self.index:     # failure from a previous archive
            self._show_wanted()
            return
        self.result = None
        self.current_id = None
        self._set_export_enabled(False)
        self._clear_viewer()
        self.summary.setText(f"<span style='color:{THEME_COLORS[self.theme]['err']}'><b>Could not load this conversation:</b> {_h.escape(msg)}</span>")
        if self._want and self._want != failed_id:   # the user already picked another conversation: load it now
            self._show_wanted()

    def _on_load_done(self, result) -> None:
        self._end_load()
        if self._lidx is not self.index:     # result from a previous archive: discard
            self._show_wanted()
            return
        cid = result.ref.conversation_id
        self._cache[cid] = result
        while len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        if self._want == cid:
            self._display(result)
        else:
            self._show_wanted()

    def _set_summary(self, r) -> None:
        warn = THEME_COLORS[self.theme]["warn"]
        summ = self.index.conversations.get(r.ref.conversation_id) if self.index else None
        rng = r.date_range
        rng_s = f"{fmt_local(rng[0])} to {fmt_local(rng[1])}" if rng else "unknown"
        lines = [
            f"<b>{_h.escape(display_title(summ.title) if summ else r.ref.conversation_id)}</b>",
            f"<b>ID:</b> {_h.escape(r.ref.conversation_id)} &nbsp; <b>Records:</b> {r.record_count} &nbsp; "
            f"<b>Prompts:</b> {r.prompt_count} &nbsp; <b>Responses:</b> {r.response_count} &nbsp; "
            f"<b>Missing responses:</b> {r.missing_response_count} &nbsp; <b>Attachments:</b> {r.attachment_count}",
            f"<b>Range:</b> {rng_s}",
        ]
        if summ and summ.also_ids:
            lines.append(f"<span style='color:{warn}'>Also linked to {len(summ.also_ids)} other conversation URL(s) (kept as metadata).</span>")
        if summ and summ.uncertain_records:
            lines.append(f"<span style='color:{warn}'>{summ.uncertain_records} record(s) were assigned here with uncertain ownership.</span>")
        for wmsg in r.warnings:
            lines.append(f"<span style='color:{warn}'>Note: {_h.escape(wmsg)}</span>")
        self.summary.setText("<br>".join(lines))

    def _display(self, r) -> None:
        self.result = r
        self.current_id = r.ref.conversation_id
        self._crashed_cid = None
        try:
            self._set_summary(r)
            self.status.setText("Rendering...")
            QApplication.processEvents()
            links = self._extract_attachments(r)
            self._show_html(render_conversation(r, links, self.theme))
            self.status.setText("")
            self.export_msg.setText("")
        except Exception as exc:   # never leave the UI stuck on "Loading ... records..."
            self.status.setText("")
            err = THEME_COLORS[self.theme]['err']
            self.summary.setText(f"<span style='color:{err}'><b>Could not display this conversation:</b> "
                                 f"{_h.escape(str(exc) or type(exc).__name__)}</span><br>"
                                 "You can still export it with the buttons below.")
            try:
                self._show_html(self._notice_html("This conversation could not be displayed.", str(exc)))
            except Exception:
                pass
        self._set_export_enabled(r.record_count > 0)

    def _notice_html(self, title: str, detail: str = "") -> str:
        dark = self.theme == "dark"
        return (f"<html data-theme='{self.theme}'><body style='font:15px Segoe UI,sans-serif;padding:24px;"
                f"background:{'#12141a' if dark else '#f6f7fb'};color:{'#e6e8ee' if dark else '#1d2330'}'>"
                f"<h3>{_h.escape(title)}</h3><p>{_h.escape(detail)}</p></body></html>")

    def _on_render_terminated(self, status, code) -> None:
        """Chromium's renderer died (typically on an extremely large DOM). Keep the app alive and explain."""
        cid = self.current_id
        self.status.setText("")
        self.load_bar.hide()
        err = THEME_COLORS[self.theme]['err']
        self.summary.setText(f"<span style='color:{err}'><b>The conversation view stopped working</b> "
                             f"(renderer terminated: {_h.escape(str(status))}, code {code}).</span><br>"
                             "This conversation is too large to display. You can still export it with the buttons below.")
        if cid is not None and self._crashed_cid == cid:
            return                                   # already showed the notice once; do not loop
        self._crashed_cid = cid
        try:
            self._show_html(self._notice_html("This conversation is too large to display here.",
                                              "Use Export as HTML, PDF, TXT or JSON instead."))
        except Exception:
            pass

    # ---- attachments in the viewer
    def _session_dir(self) -> str:
        if self._tmp_dir is None or not os.path.isdir(self._tmp_dir):
            self._tmp_dir = tempfile.mkdtemp(prefix="gemini_archive_")
            self._att_links.clear()
            self.chat_page.root = self._tmp_dir
        return self._tmp_dir

    def _extract_attachments(self, r) -> dict:
        """Extract this conversation's attachments (from ALL imported ZIPs) into the session temp dir."""
        cid = r.ref.conversation_id
        names = [a.filename for rec in r.records for a in rec.attachments]
        if not names:
            return {}
        tmp = self._session_dir()
        if cid not in self._att_links:
            res = _att.resolve(names, self.zip_paths)
            self._att_links[cid] = _att.copy_attachments(res, tmp).links
        return self._att_links[cid]

    # setHtml() travels as a percent-encoded data: URL (up to 3x the UTF-8 size for Hebrew) and Chromium drops
    # anything above ~2 MB without an error, leaving a blank view. Bigger pages go through a file instead.
    SETHTML_MAX_BYTES = 300_000

    def _show_html(self, html: str) -> None:
        tmp = self._session_dir()
        if len(html.encode("utf-8")) > self.SETHTML_MAX_BYTES:
            self._view_n += 1
            # Same directory as attachments/, so relative attachments/... URLs resolve exactly as with setHtml.
            path = os.path.join(tmp, f"_view_{self._view_n % 2}.html")
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(html)
            url = QUrl.fromLocalFile(path)
            self.chat_page.active_url = url
            self.viewer.load(url)
        else:
            self.chat_page.active_url = None
            self.viewer.setHtml(html, QUrl.fromLocalFile(tmp + "/"))

    def _save_audit(self) -> None:
        if not self.index:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save audit report", os.path.join(self._last_dir, "gemini-index-audit.json"), "JSON files (*.json)")
        if path:
            self.save_audit_to(path)

    def save_audit_to(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(audit_report(self.index), fh, ensure_ascii=False, indent=1)
        self.export_msg.setText(f"Audit report saved: {path}")

    # ---------------------------------------------------------- export (one conversation at a time)
    def _export(self, kind: str) -> None:
        if not self.result or not self.result.record_count:
            return
        ext = {"txt": ".txt", "html": ".html", "pdf": ".pdf", "json": ".json"}[kind]
        filt = {"txt": "Text files (*.txt)", "html": "HTML files (*.html)", "pdf": "PDF files (*.pdf)", "json": "JSON files (*.json)"}[kind]
        default = os.path.join(self._last_dir, default_filename(self.result, ext))
        path, _ = QFileDialog.getSaveFileName(self, f"Export as {kind.upper()}", default, filt)
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
        self.export_to(kind, path)

    def export_to(self, kind: str, path: str, notify: bool = True) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        note = ""
        try:
            if kind == "txt":
                write_txt(self.result, path)
            elif kind == "json":
                write_json(self.result, path)
            elif kind == "pdf":
                write_pdf(self.result, path, self.zip_paths)
            elif self.result.attachment_count:
                rep = write_html_bundle(self.result, path, self.zip_paths)   # resolves attachments across ALL imported ZIPs
                note = f"\nAttachments linked: {rep['linked']}, not in archive: {len(rep['missing'])}, failed: {len(rep['failed'])}, ambiguous: {len(rep['ambiguous'])}."
            else:
                write_html(self.result, path)
            if not os.path.isfile(path) or os.path.getsize(path) == 0:
                raise OSError("The file was not created.")
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            self.export_msg.setText("")
            if notify:
                QMessageBox.critical(self, "Export failed", f"Could not create the file:\n{exc}")
            return False
        QApplication.restoreOverrideCursor()
        self._last_dir = os.path.dirname(path) or self._last_dir
        size_kb = os.path.getsize(path) / 1024
        self.export_msg.setText(f"Saved: {path} ({size_kb:,.0f} KB){note.replace(chr(10), ' ')}")
        if notify:
            QMessageBox.information(self, "Export complete", f"The file was created:\n{path}{note}\n\nIt may contain sensitive private conversation content.")
        return True

    def closeEvent(self, e) -> None:
        for wk in (self._iworker, self._lworker):
            if wk:
                wk.cancel()
        for th in (self._ithread, self._lthread):
            if th:
                th.quit()
                th.wait(5000)
        if self._tmp_dir:
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = None
        e.accept()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Gemini Archive")
    app.setApplicationVersion(__version__)
    win = MainWindow()
    win.show()
    return app.exec()
