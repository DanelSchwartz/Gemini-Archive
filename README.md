# Gemini Archive

An offline desktop viewer, full-text search tool, and multi-format exporter for your Google Takeout **Gemini Apps** history.

Load one or more Takeout `.zip` archives directly—no manual extraction required—to browse conversations, preview attachments, and export clean archives locally.

---

## Features

- **Multi-Format Export:** Export conversations to **HTML** (self-contained with styling, print CSS, and bundled attachments), **PDF**, **JSON**, and **Plain Text (`.txt`)**.
- **Full-Text Search:** Search across both conversation titles and full message body content.
- **Local Timestamps:** Automatically converts Takeout timestamps to your system's local timezone.
- **Safe Attachment Resolution:** Extracts and links images and attached files from Takeout archives, comparing file size and SHA-256 digests to flag `ambiguous` filename collisions instead of linking the wrong file.
- **Streaming Indexing & Audit Integrity:** Uses streaming JSON parsing (`ijson`) with payload-hashed deduplication (preserving distinct turns that share a timestamp) and records SHA-256 archive checksums in audit reports.
- **Offline & Security-Hardened:**
  - Runs 100% locally with no network requests or telemetry.
  - Sanitizes HTML content via `nh3`, stripping unsafe attributes and restricting links to `http://`, `https://`, and `mailto:`.
  - Enforces a strict Content Security Policy (CSP) in exported HTML files and blocks direct execution of dangerous file extensions when opening local attachments.

---

## Exporting Your Data from Google Takeout

1. Open [Google Takeout](https://takeout.google.com/).
2. Click **Deselect all**.
3. Scroll down and select **My Activity**.
4. Click **All activity data included**, click **Deselect all**, select only **Gemini Apps**, and click **OK**.
5. Click **Next step**, choose **Export once** and `.zip` format, then click **Create export**.
6. Once ready, download the `.zip` archive(s) and load them directly into the application.

---

## Installation & Usage

### Prerequisites
- Python 3.10 or newer

### Setup
```bash
git clone [https://github.com/DanelSchwartz/Gemini-Archive.git](https://github.com/DanelSchwartz/Gemini-Archive.git)
cd Gemini-Archive
pip install -r requirements.txt
```

### Run the Application
```bash
python -m gemini_exporter
```

### Run the Test Suite
```bash
pytest
```

---

## Project Structure

```text
Gemini-Archive/
├── LICENSE
├── README.md
├── requirements.txt
├── gemini_exporter/
│   ├── __init__.py
│   ├── __main__.py        # CLI/module entry point (python -m gemini_exporter)
│   ├── attachments.py     # Attachment extraction, SHA-256 verification & collision checks
│   ├── export_html.py     # Self-contained HTML exporter with CSP and print CSS
│   ├── export_json.py     # Structured JSON exporter
│   ├── export_pdf.py      # PDF document exporter
│   ├── export_txt.py      # Plain-text exporter
│   ├── gui.py             # PySide6 desktop interface and conversation viewer
│   ├── htmltext.py        # HTML-to-text conversion and formatting helpers
│   ├── indexer.py         # Streaming Takeout archive indexer, deduplication & audit report
│   ├── models.py          # Core data structures for conversations, turns & attachments
│   ├── sanitize.py        # nh3 HTML sanitizer and strict URL scheme filtering
│   ├── takeout.py         # Takeout ZIP/HTML/JSON parsing utilities
│   └── urls.py            # URL extraction and validation helpers
└── tests/
    ├── conftest.py
    ├── test_archive_features.py
    ├── test_attachments.py
    ├── test_contrast.py
    ├── test_core.py
    ├── test_csp.py
    ├── test_gui.py
    ├── test_html_attachments.py
    ├── test_indexer.py
    ├── test_print_css.py
    ├── test_regressions.py
    └── test_titles.py
```

---

## License

This project is licensed under the [MIT License](LICENSE).
