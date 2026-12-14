"""Self-contained HTML exporter: inline CSS/JS, no external requests."""
from __future__ import annotations

import base64
import hashlib
from urllib.parse import quote as _urlquote

from .attachments import is_image as _is_image
import html as _h
import os
from datetime import datetime

from .models import ActivityRecord, ExtractionResult, fmt_local, local_dt
from .sanitize import sanitize_html

CSS = '''
:root{--bg:#f6f7fb;--surface:#fff;--text:#1d2330;--muted:#6b7385;--border:#e3e6ee;--user:#e8f0fe;--user-text:#14213d;--accent:#4f6bed;--code:#f1f3f9;--shadow:0 1px 3px rgba(20,30,60,.08)}
[data-theme=dark]{--bg:#12141a;--surface:#1c1f27;--text:#e6e8ee;--muted:#9099ad;--border:#2c303b;--user:#26324f;--user-text:#e6ecff;--accent:#8fa3ff;--code:#14161c;--shadow:none}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.65 'Segoe UI',system-ui,-apple-system,Roboto,Arial,sans-serif}
.wrap{max-width:860px;margin:0 auto;padding:24px 16px 64px}
header.top{background:var(--surface);border:1px solid var(--border);border-radius:16px;padding:20px 22px;box-shadow:var(--shadow);margin-bottom:24px}
header.top h1{margin:0 0 6px;font-size:1.4rem}
.meta{color:var(--muted);font-size:.9rem;display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px}
.meta a{color:var(--accent);word-break:break-all}
.toolbar{display:flex;gap:8px;margin-top:14px}
button{font:inherit;font-size:.85rem;border:1px solid var(--border);background:var(--surface);color:var(--text);border-radius:8px;padding:5px 12px;cursor:pointer}
button:hover{border-color:var(--accent);color:var(--accent)}
.chat{display:flex;flex-direction:column;gap:18px}
.msg{max-width:88%;border:1px solid var(--border);border-radius:16px;padding:12px 16px;background:var(--surface);box-shadow:var(--shadow);position:relative;min-width:0}
.msg.user{align-self:flex-end;background:var(--user);color:var(--user-text);border-color:transparent}
.msg.gemini{align-self:flex-start;width:88%}
.head{display:flex;align-items:center;gap:12px;font-size:.78rem;color:var(--muted);margin-bottom:6px}
.head .who{font-weight:600;letter-spacing:.04em;text-transform:uppercase}
.msg.user .head{color:inherit;opacity:.75}
.copy{font-size:.72rem;padding:2px 8px;margin-inline-start:auto}
.body{overflow-wrap:anywhere}
.body.plain{white-space:pre-wrap}
.body h1,.body h2,.body h3,.body h4{line-height:1.3;margin:1em 0 .4em}
.body p{margin:.5em 0}
.body a{color:var(--accent)}
.body code{background:var(--code);padding:1px 5px;border-radius:5px;font:.9em Consolas,'Cascadia Mono',monospace}
.body pre{background:var(--code);border:1px solid var(--border);border-radius:10px;padding:12px;overflow-x:auto;direction:ltr;text-align:left}
.body pre code{background:none;padding:0}
.body table{border-collapse:collapse;display:block;overflow-x:auto;max-width:100%;margin:.8em 0}
.body th,.body td{border:1px solid var(--border);padding:6px 10px}
.body th{background:var(--code)}
.body blockquote{margin:.8em 0;padding:.1em 1em;border-inline-start:4px solid var(--accent);color:var(--muted)}
.atts{margin-top:8px;display:flex;flex-wrap:wrap;gap:6px}
.att{font-size:.78rem;border:1px solid var(--border);border-radius:999px;padding:2px 10px;background:var(--surface);color:var(--text)}
.empty{color:var(--muted);font-style:italic}
.att{text-decoration:none}a.att:hover{border-color:var(--accent);color:var(--accent)}
.att.missing{opacity:.75;border-style:dashed;color:var(--muted)}
.attimg{display:inline-flex;flex-direction:column;gap:4px;align-items:flex-start}
.thumb{max-width:220px;max-height:160px;border-radius:10px;border:1px solid var(--border);display:block;object-fit:cover}
html,body{overflow-x:hidden}.wrap,.chat{min-width:0}.msg{overflow-wrap:anywhere}.body img{max-width:100%}
.body p,.body li,.body h1,.body h2,.body h3,.body h4,.body h5,.body h6,.body blockquote,.body td,.body th{unicode-bidi:plaintext}
.body pre,.body pre *{unicode-bidi:normal}
@media(max-width:600px){.msg{max-width:100%}.msg.gemini{width:100%}.wrap{padding:12px 8px 48px}}
@media print{:root,:root[data-theme]{--bg:#fff;--surface:#fff;--text:#000;--muted:#444;--border:#bbb;--user:#f2f2f2;--user-text:#000;--accent:#1a0dab;--code:#f1f3f9;--shadow:none}body{background:#fff;color:#000}header.top{background:#fff;color:#000;border:1px solid #bbb}.msg.user .body,.msg.gemini .body{color:#000}.body pre,.body code{color:#000}.toolbar,.copy{display:none}.msg{box-shadow:none;max-width:100%;break-inside:auto;background:#fff;color:#000;border:1px solid #bbb}.msg.gemini{width:100%}.head{break-after:avoid}.msg.user{background:#f2f2f2}header.top{box-shadow:none}}
'''

JS = '''
(function(){
 var root=document.documentElement;
 function setTheme(t){root.setAttribute('data-theme',t);}
 var dark=window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches;
 setTheme(dark?'dark':'light');
 document.addEventListener('click',function(e){
  var b=e.target.closest('button');if(!b)return;
  if(b.id==='theme'){setTheme(root.getAttribute('data-theme')==='dark'?'light':'dark');}
  else if(b.id==='print'){window.print();}
  else if(b.classList.contains('copy')){
   var text=b.closest('.msg').querySelector('.body').innerText;
   var done=function(){var o=b.textContent;b.textContent='Copied';setTimeout(function(){b.textContent=o;},1200);};
   if(fallback(text)){done();}else if(navigator.clipboard){navigator.clipboard.writeText(text).then(done,function(){});}
   
  }
 });
 function fallback(text){var ok=false,t=document.createElement('textarea');t.value=text;t.setAttribute('readonly','');t.style.position='fixed';t.style.opacity='0';document.body.appendChild(t);t.select();try{ok=document.execCommand('copy');}catch(x){}document.body.removeChild(t);return ok;}
})();
'''


def _ts(rec: ActivityRecord) -> str:
    return fmt_local(rec.dt) if rec.dt else (rec.time or "unknown")


def _esc(s: str) -> str:
    return _h.escape(s, quote=True)


def _att_chip(a, links: dict | None, mode: str = "export") -> str:
    name = _esc(a.display_name)
    rel = (links or {}).get(a.filename)
    if links is None:  # no attachment information supplied: plain label, as before
        return f"<span class='att'>&#128206; {name}</span>"
    if not rel:
        return f"<span class='att missing' title='Missing from the archive, ambiguous, or not copied'>&#128206; {name} <em>(not in archive or ambiguous)</em></span>"
    if rel.startswith("data:"):   # PDF mode: image embedded as a data: URI, no clickable link
        return f"<span class='attimg'><img class='thumb' src='{_esc(rel)}' alt='{name}'><span class='att'>&#128206; {name}</span></span>"
    if mode == "pdf":
        return f"<span class='att'>&#128206; {name}</span>"
    href = _esc(_urlquote(rel, safe='/'))
    chip = f"<a class='att' href='{href}' rel='noopener noreferrer'>&#128206; {name}</a>"
    if _is_image(a.filename):
        chip = f"<span class='attimg'><a href='{href}'><img class='thumb' loading='lazy' src='{href}' alt='{name}'></a>{chip}</span>"
    return chip


def _message(role: str, label: str, ts: str, body: str, plain: bool, atts=None, links: dict | None = None, mode: str = "export") -> str:
    cls = "body plain" if plain else "body"
    att_html = ""
    if atts:
        chips = "".join(_att_chip(a, links, mode) for a in atts)
        att_html = f"<div class='atts'>{chips}</div>"
    return (
        f"<article class='msg {role}'>"
        f"<div class='head'><span class='who'>{label}</span><span>{_esc(ts)}</span>"
        + ("" if mode != "export" else "<button type='button' class='copy'>Copy</button>") + "</div>"
        f"<div class='{cls}' dir='auto'>{body}</div>{att_html}</article>"
    )


def _render_html_raw(result: ExtractionResult, export_date: datetime | None = None, links: dict | None = None,
                     mode: str = "export", theme: str | None = None) -> str:
    """mode: 'export' (standalone file with toolbar + JS), 'viewer' (desktop chat view) or 'pdf' (print layout)."""
    export_date = export_date or datetime.now().astimezone()
    rng = result.date_range
    rng_s = f"{local_dt(rng[0]):%Y-%m-%d} to {local_dt(rng[1]):%Y-%m-%d}" if rng else "n/a"
    parts: list[str] = []
    for rec in result.records:
        ts = _ts(rec)
        if rec.prompt.strip() or rec.attachments:
            parts.append(_message("user", "You", ts, _esc(rec.prompt), True, rec.attachments, links, mode))
        safe = sanitize_html(rec.response_html)
        if not safe.strip() and rec.has_response:
            safe = _esc(rec.response_text).replace("\n", "<br>")
        if safe.strip():
            parts.append(_message("gemini", "Gemini", ts, safe, False, mode=mode))
        else:
            parts.append(_message("gemini", "Gemini", ts, "<span class='empty'>No response recorded.</span>", False, mode=mode))
    url = _esc(result.ref.url)
    title = (getattr(result, "title", "") or "").strip()
    heading = _esc(title) if title else "Gemini Conversation Export"
    page_title = _esc(title) if title else "Gemini Conversation Export"
    sub = "<div class='meta'><span>Gemini Conversation Export</span></div>" if title else ""
    toolbar = ("<div class='toolbar'><button type='button' id='theme'>Light / Dark</button>"
               "<button type='button' id='print'>Print</button></div>") if mode == "export" else ""
    if mode == "viewer":   # the app already shows title/metadata above the chat
        header = ""
    else:
        header = (
            f"<header class='top'><h1 dir='auto'>{heading}</h1>{sub}"
            f"<div class='meta'><span>Original URL: <a href='{url}' rel='noopener noreferrer'>{url}</a></span></div>"
            "<div class='meta'>"
            f"<span>Exported: {_esc(export_date.strftime('%Y-%m-%d %H:%M %Z').strip())}</span>"
            f"<span>Records: {result.record_count}</span><span>Prompts: {result.prompt_count}</span>"
            f"<span>Responses: {result.response_count}</span><span>Attachments: {result.attachment_count}</span>"
            f"<span>Range: {rng_s}</span></div>{toolbar}</header>"
        )
    csp = ("<meta http-equiv='Content-Security-Policy' content=\"default-src 'none'; style-src @@STYLE@@; "
           "script-src @@SCRIPT@@; base-uri 'none'; form-action 'none'; img-src @@IMG@@\">") if mode != "viewer" else ""
    script = f"<script>{JS}</script>" if mode == "export" else ""
    theme_attr = f" data-theme='{'dark' if theme == 'dark' else 'light'}'" if theme else ""
    return (
        f"<!DOCTYPE html>\n<html lang='en'{theme_attr}><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"{csp}<title>{page_title}</title>"
        f"<style>{CSS}</style></head><body><div class='wrap'>"
        f"{header}<main class='chat'>{''.join(parts)}</main></div>{script}</body></html>"
    )


def write_html(result: ExtractionResult, path: str, links: dict | None = None) -> str:
    text = render_html(result, links=links)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise OSError("The file could not be created.")
    return path


def write_html_bundle(result: ExtractionResult, path: str, zip_paths) -> dict:
    """Portable export: <path> plus an 'attachments' folder beside it, linked with relative URLs.

    Only attachments found in the ZIPs and copied with a verified size get a link. Returns a report dict.
    Existing files in the target attachments folder with the same name are overwritten; nothing else is touched.
    """
    from . import attachments as _att
    names = [a.filename for r in result.records for a in r.attachments]
    res = _att.resolve(names, list(zip_paths))
    copied = _att.copy_attachments(res, os.path.dirname(os.path.abspath(path)))
    write_html(result, path, links=copied.links)
    return {"html": path, "linked": len(copied.links), "missing": copied.missing, "ambiguous": copied.ambiguous, "failed": copied.failed}


# The CSP allows only this exact inline CSS/JS (by SHA-256 hash), not 'unsafe-inline'.
def _csp_hash(text: str) -> str:
    digest = base64.b64encode(hashlib.sha256(text.encode('utf-8')).digest()).decode('ascii')
    return chr(39) + 'sha256-' + digest + chr(39)


def render_html(result: ExtractionResult, export_date: datetime | None = None, links: dict | None = None,
                mode: str = "export", theme: str | None = None) -> str:
    page = _render_html_raw(result, export_date, links, mode, theme)
    if mode == "viewer":   # local desktop view: no CSP, no script; attachments are relative file links
        return page
    img = "data: file:" if links and any(_is_image(k) for k in links) and mode == "export" else "data:"
    script = _csp_hash(JS) if mode == "export" else "'none'"
    return page.replace('@@STYLE@@', _csp_hash(CSS), 1).replace('@@SCRIPT@@', script, 1).replace('@@IMG@@', img, 1)


def render_viewer_html(result: ExtractionResult, links: dict | None = None, theme: str = "light") -> str:
    """Chat layout for the desktop viewer (same CSS as the HTML export, no scripts or toolbar)."""
    return render_html(result, links=links, mode="viewer", theme=theme)


MAX_INLINE_IMAGE = 12 * 1024 * 1024


def inline_image_links(result: ExtractionResult, zip_paths) -> dict:
    """links for PDF mode: image attachments -> data: URI, other found attachments -> their name (rendered as chips)."""
    import mimetypes
    import zipfile
    from . import attachments as _att
    names = [a.filename for r in result.records for a in r.attachments]
    res = _att.resolve(names, list(zip_paths))
    links: dict = {}
    for name, loc in res.available.items():
        if not _is_image(name):
            links[name] = name
            continue
        if loc.size > MAX_INLINE_IMAGE:
            links[name] = name
            continue
        try:
            with zipfile.ZipFile(loc.zip_path) as zf:
                data = zf.read(loc.member)
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
            continue
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        links[name] = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    return links
