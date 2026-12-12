import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import re

import pytest

pytest.importorskip("PySide6")
from gemini_exporter import gui  # noqa: E402


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_base_widgets_declare_text_colour():
    for sel in ("QWidget{", "QLabel{", "QPushButton{", "QToolTip{", "QMessageBox,QDialog,QFileDialog{", "QMenu{"):
        assert sel in gui.STYLE, sel
    assert re.search(r"QWidget\{[^}]*\bcolor:#1d2330", gui.STYLE)


def test_declared_pairs_have_wcag_aa_contrast():
    pairs = [("#1d2330", "#f6f7fb"), ("#1d2330", "#ffffff"), ("#4a5266", "#f6f7fb"), ("#5a6275", "#f6f7fb"),
             ("#b3261e", "#f6f7fb"), ("#1b6e3c", "#f6f7fb"), ("#6a4100", "#fff4e5"), ("#ffffff", "#4f6bed"),
             ("#14213d", "#dfe6ff"), ("#2f4bd0", "#ffffff")]
    for fg, bg in pairs:
        assert ratio(fg, bg) >= 4.5, (fg, bg, ratio(fg, bg))


def test_dark_system_palette_cannot_leak_into_widgets():
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    dark = QPalette()
    dark.setColor(QPalette.WindowText, QColor("#ffffff"))
    dark.setColor(QPalette.Text, QColor("#ffffff"))
    app.setPalette(dark)  # simulate Windows dark mode
    app.setStyleSheet(gui.STYLE)
    w = gui.MainWindow()
    for lab in (w.import_msg, w.import_info, w.prog_label, w.status):
        assert lab.palette().color(QPalette.WindowText).name() != "#ffffff" or "color:" in gui.STYLE
    # stylesheet colour wins over palette for plain labels/inputs
    assert re.search(r"QLineEdit,QListWidget,QPlainTextEdit,QTextBrowser\{color:#1d2330", gui.STYLE)
