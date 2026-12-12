# Gemini Archive

**Gemini Archive** is a local, offline browser and exporter for the *Gemini Apps* data in your Google Takeout archive. Open your Takeout ZIP file(s), browse every conversation like a chat app, search them, and export any conversation to HTML, PDF, TXT or JSON.

Everything runs on your computer. Nothing is uploaded, no Google sign-in or API key is needed, and the ZIP files are only ever opened read-only.

## Features

- **Streaming, low-memory indexing** of multi-part Takeout ZIPs: the large `My Activity.json` is read as a stream, and a conversation is only fully parsed when you open it.
- **Smart conversation grouping:** records that mention several conversation URLs (for example "Branched" chats) are assigned to a single owner; nothing is merged, and an audit report lists every uncertain decision.
- **Full-text search** across conversation titles, dates, IDs and message content.
- **BiDi / RTL support:** Hebrew and Arabic text, mixed with English, is laid out correctly in the sidebar and per paragraph in the chat.
- **In-app attachment previews:** image attachments appear as clickable thumbnails and other files as chips, resolved across all imported ZIP parts. Clicking opens the file in your default application.
- **Dark / Light mode** for the whole app and the chat view; your choice is remembered between runs.
- **Local timestamps** everywhere (in your machine's time zone).
- **Export** one conversation at a time to **HTML** (self-contained page with an `attachments/` folder), **PDF**, **TXT** or **JSON**.

## Exporting your Gemini data from Google Takeout

1. Open <https://takeout.google.com/>.
2. Click **Deselect all**.
3. Find **Gemini Apps** (listed as *Gemini Apps* / *My Activity*) and select **only** that product.
4. Open the format options for Gemini Apps and make sure the format is **JSON** (not HTML). HTML exports do not work with this application.
5. Continue to the next step and create the export.
6. Wait for Google's email saying the export is ready, then download the ZIP file(s). Google may split a large export into several parts (`...-001.zip`, `...-002.zip`); download all of them. You do not need to extract them.

## Installation

Requires Python 3.10 or newer.

```bash
pip install -r requirements.txt
```

## Usage

```bash
python -m gemini_exporter
```

Drag your Takeout ZIP file(s) into the window (or use *Add ZIP files...*), click **Open archive**, pick a conversation in the sidebar and use the export buttons below the chat. *Save audit report...* writes a JSON file accounting for every record in the archive.

## Running the tests

```bash
pytest
```

The tests build small synthetic Takeout archives, so no personal data is needed. Optional checks against your own archive run when you set `GEMINI_TEST_TAKEOUT` to your ZIP paths separated by `;` on Windows or `:` on Linux/macOS; otherwise they are skipped.

## Project layout

```
gemini_exporter/
  indexer.py      two-pass archive index (summaries first, one conversation loaded lazily) + full-text search
  takeout.py      ZIP discovery and streaming extraction
  attachments.py  locate attachments across ZIPs, copy with size/hash verification, no duplicates on re-export
  sanitize.py     HTML allow-list sanitiser (nh3), per-block dir="auto", stray-bullet removal
  htmltext.py     response HTML -> clean plain text
  export_html.py  HTML export, desktop chat view and PDF layout (shared CSS, light/dark)
  export_pdf.py   PDF via Chromium (QtWebEngine)
  export_txt.py / export_json.py
  gui.py          PySide6 application
tests/            pytest suite
```

## Privacy and security

- Imported HTML is sanitised: scripts, event handlers, `javascript:`/`data:` URLs, frames, forms and SVG are removed, and exported HTML carries a strict Content-Security-Policy.
- Links in the chat open in your browser; attachment files open only from the app's temporary folder, and executable file types are never launched.
- Exported files can contain sensitive private conversations. Store them carefully, and keep Takeout ZIPs out of version control (the provided `.gitignore` excludes `*.zip`).

## Known limitations

- Takeout stores only the final text of each response; images or canvases Gemini generated are not included.
- Records with no conversation URL (for example "Created" or "Cleared") are counted but not listed.
