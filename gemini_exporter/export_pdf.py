"""PDF exporter: renders the export HTML with Chromium (QtWebEngine) and prints it to a PDF.

Images are embedded as data: URIs, so RTL text, code blocks, tables and pictures render without extra files.
Needs a running QApplication (it spins a local event loop until printing finishes).
"""
from __future__ import annotations

import os
import tempfile

from .export_html import inline_image_links, render_html
from .models import ExtractionResult


def html_to_pdf(html: str, path: str, timeout_ms: int = 120_000) -> bool:
    from PySide6.QtCore import QEventLoop, QMarginsF, QTimer, QUrl
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtWebEngineCore import QWebEnginePage

    # Written to a temp file and loaded by URL: setHtml() silently fails above ~2 MB, which embedded images exceed.
    fd, tmp = tempfile.mkstemp(prefix="gemini_pdf_", suffix=".html")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(html)
        page = QWebEnginePage()
        loop = QEventLoop()
        state = {"ok": False}

        def printed(_p, success):
            state["ok"] = bool(success)
            loop.quit()

        def loaded(ok):
            if not ok:
                loop.quit()
                return
            layout = QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                 QMarginsF(14, 14, 14, 14), QPageLayout.Unit.Millimeter)
            page.printToPdf(path, layout)

        page.loadFinished.connect(loaded)
        page.pdfPrintingFinished.connect(printed)
        QTimer.singleShot(timeout_ms, loop.quit)
        page.load(QUrl.fromLocalFile(tmp))
        loop.exec()
        page.deleteLater()
        return state["ok"] and os.path.isfile(path) and os.path.getsize(path) > 0
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def write_pdf(result: ExtractionResult, path: str, zip_paths=()) -> str:
    links = inline_image_links(result, zip_paths) if zip_paths and result.attachment_count else None
    if not html_to_pdf(render_html(result, links=links, mode="pdf"), path):
        raise OSError("Chromium could not create the PDF.")
    return path
