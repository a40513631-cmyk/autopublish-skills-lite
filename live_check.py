#!/usr/bin/env python3
"""live_check.py — Post-Publish Live Check (free Lite edition): local file check.

Check a finished local .md or .html file and catch what would be broken once
it is published:

  1. Title present        — front matter `title` (Markdown) or <title>/<h1> (HTML)
  2. Images intact        — every local image file the post points to exists
  3. Links intact         — every local link target exists
  4. File fingerprint     — SHA-256 of the file, plus the QA gate summary
  5. Result badge         — LOCAL FILE / LIVE CHECK FAILED

It writes a result JSON, a one-page report (Markdown + HTML) and one line in
publish_log.jsonl. This free edition reads local files only: remote addresses
(https://...) are listed but never fetched, and there is no --url mode.
Opening the real public URL after publishing (live_check.py --url ...) is part
of the full AutoPublish Skills Kit.

Usage:
  python3 pipeline/live_check.py --file out/my-post.md
  python3 pipeline/live_check.py --file page.html

Exit codes: 0 = LOCAL FILE, 1 = LIVE CHECK FAILED, 2 = usage or input error.
"""
from __future__ import annotations

import argparse
import hashlib
import html as _html
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

try:
    import kitlib
    import log_writer
    import qa_gate
except ImportError:  # allow running from any working directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kitlib
    import log_writer
    import qa_gate

TOOL_NAME = "autopublish-live-check"
TOOL_VERSION = kitlib.KIT_VERSION

STATUS_LIVE_OK = "LIVE OK"
STATUS_FAILED = "LIVE CHECK FAILED"
STATUS_LOCAL = "LOCAL FILE"
STATUS_NOT_CHECKED = "NOT CHECKED"

LIVE_URL_UPGRADE_MESSAGE = (
    "Live URL checking is part of the full AutoPublish Skills Kit. "
    "In the free Lite edition, check a local .md or .html file with: "
    "python3 pipeline/live_check.py --file path/to/file"
)

_SKIP_SCHEMES = ("mailto:", "tel:", "sms:", "javascript:", "data:", "about:")


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _norm_text(value) -> str:
    """Normalize a title for comparison: entities, unicode forms, quotes, spaces, case."""
    s = _html.unescape(str(value or ""))
    s = unicodedata.normalize("NFKC", s)
    for bad, good in (("\u2018", "'"), ("\u2019", "'"), ("\u201c", '"'), ("\u201d", '"'),
                      ("\u2013", "-"), ("\u2014", "-"), ("\u2026", "...")):
        s = s.replace(bad, good)
    s = re.sub(r"\s+", " ", s).strip().casefold()
    return s


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _short(text: str, width: int = 110) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    return s if len(s) <= width else s[: width - 1] + "…"


# ---------------------------------------------------------------------------
# HTML page parsing (stdlib html.parser)
# ---------------------------------------------------------------------------

class PageParser(HTMLParser):
    """Collect <title>, <h1>, <img> and <a href> from an HTML document."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.titles: list[str] = []
        self.h1s: list[str] = []
        self.images: list[dict] = []
        self.links: list[str] = []
        self._in_title = False
        self._title_buf: list[str] = []
        self._h1_depth = 0
        self._h1_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if t == "title" and not self._in_title:
            self._in_title = True
            self._title_buf = []
        elif t == "h1":
            if self._h1_depth == 0:
                self._h1_buf = []
            self._h1_depth += 1
        elif t == "img":
            self.images.append({"src": a.get("src", "").strip(), "alt": a.get("alt", "").strip()})
        elif t == "a" and "href" in a:
            self.links.append(a.get("href", "").strip())

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title" and self._in_title:
            self._in_title = False
            text = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
            if text:
                self.titles.append(text)
        elif t == "h1" and self._h1_depth > 0:
            self._h1_depth -= 1
            if self._h1_depth == 0:
                text = re.sub(r"\s+", " ", "".join(self._h1_buf)).strip()
                if text:
                    self.h1s.append(text)

    def handle_data(self, data):
        if self._in_title:
            self._title_buf.append(data)
        if self._h1_depth > 0:
            self._h1_buf.append(data)


def parse_html(html_text: str) -> PageParser:
    parser = PageParser()
    try:
        parser.feed(html_text or "")
        parser.close()
    except Exception:  # a malformed page still yields whatever was collected
        pass
    return parser


# ---------------------------------------------------------------------------
# Markdown parsing (draft images / links)
# ---------------------------------------------------------------------------

_DEST = r"((?:[^()\s]|\([^()\s]*\))*)"
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(" + _DEST + r"(?:\s+\"[^\"]*\")?\)")
_MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(" + _DEST + r"(?:\s+\"[^\"]*\")?\)")
_HTML_IMG_RE = re.compile(r"<img\b([^>]*)>", re.I)
_HTML_A_RE = re.compile(r"<a\b([^>]*)>", re.I)
_ATTR_RE = re.compile(r"\b(src|href)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)


def _attr_value(attrs: str, name: str) -> str:
    for m in _ATTR_RE.finditer(attrs or ""):
        if m.group(1).lower() == name.lower():
            return next((g for g in m.groups()[1:] if g is not None), "").strip()
    return ""


def parse_markdown_assets(body: str) -> tuple[list[str], list[str]]:
    """Return (image_srcs, link_hrefs) from a Markdown body (fenced code is ignored)."""
    masked = re.sub(r"```.*?```", "", body or "", flags=re.S)
    masked = re.sub(r"`[^`\n]*`", "", masked)
    images = [m.group(2).strip() for m in _MD_IMAGE_RE.finditer(masked)]
    for m in _HTML_IMG_RE.finditer(masked):
        src = _attr_value(m.group(1), "src")
        if src and src not in images:
            images.append(src)
    links = [m.group(2).strip() for m in _MD_LINK_RE.finditer(masked)]
    for m in _HTML_A_RE.finditer(masked):
        href = _attr_value(m.group(1), "href")
        if href and href not in links:
            links.append(href)
    return images, links




# ---------------------------------------------------------------------------
# Result builders
# ---------------------------------------------------------------------------

def _check(checks: list, cid: str, label: str, ok: bool, detail: str, role: str = "gate") -> dict:
    item = {"id": cid, "label": label, "ok": bool(ok), "detail": detail, "role": role}
    checks.append(item)
    return item


def not_checked_result(reason: str = "", url: str | None = None, file_path: str | None = None,
                       title: str | None = None, slug: str | None = None) -> dict:
    """A NOT CHECKED result (live check was not run: disabled, dry run or not public yet)."""
    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "generated_at": kitlib.utc_now_iso(),
        "mode": "none",
        "status": STATUS_NOT_CHECKED,
        "ok": None,
        "exit_code": 0,
        "badge": STATUS_NOT_CHECKED,
        "reason": reason,
        "title": {"expected": title or "", "page_title": "", "h1": "", "title_match": None, "h1_match": None,
                  "ok": None},
        "target": {"url": url or "", "final_url": "", "file": file_path or ""},
        "http": {"status": None, "ok": None, "redirects": [], "elapsed_ms": 0, "content_type": ""},
        "images": {"count": 0, "checked": 0, "broken": 0, "items": []},
        "links": {"count": 0, "internal": 0, "external": 0, "checked": 0, "broken": 0, "items": []},
        "draft": {"path": "", "sha256": "", "bytes": 0, "title": title or ""},
        "qa": None,
        "checks": [],
        "problems": [],
        "notes": [reason] if reason else [],
        "slug": slug or "",
        "elapsed_ms": 0,
    }


def failed_result(error: str, mode: str = "url", url: str | None = None, file_path: str | None = None,
                  title: str | None = None) -> dict:
    """A LIVE CHECK FAILED result for an unexpected error inside the check itself."""
    res = not_checked_result(reason="", url=url, file_path=file_path, title=title)
    res["mode"] = mode
    res["status"] = STATUS_FAILED
    res["badge"] = STATUS_FAILED
    res["ok"] = False
    res["exit_code"] = 1
    res["problems"] = [f"live check error: {error}"]
    res["notes"] = []
    _check(res["checks"], "runner", "Live check ran", False, f"error: {error}")
    return res


def _qa_summary(qa_report) -> dict | None:
    """Compact summary of a qa_gate report (counts are keyed on check['status'])."""
    if not isinstance(qa_report, dict):
        return None
    checks = qa_report.get("checks") or []
    return {
        "status": qa_report.get("status"),
        "error_count": qa_report.get("error_count", 0),
        "warning_count": qa_report.get("warning_count", 0),
        "checks_total": len(checks),
        "checks_passed": sum(1 for c in checks if c.get("status") == "pass"),
    }


# ---------------------------------------------------------------------------
# Local file check (HTML or Markdown) — the free Lite edition's only mode
# ---------------------------------------------------------------------------

_LOCAL_FILE_SUFFIXES = (".md", ".markdown", ".html", ".htm")


def _local_path_exists(base_dir: Path, href: str) -> bool:
    clean = urllib.parse.unquote(href.split("#", 1)[0].split("?", 1)[0])
    if not clean:
        return True
    try:
        candidate = (base_dir / clean).resolve()
        return candidate.is_file()
    except (OSError, ValueError):
        return False


def _looks_like_local_file(href: str) -> bool:
    if href.startswith(("./", "../")):
        return True
    path_part = href.split("#", 1)[0].split("?", 1)[0]
    suffix = Path(path_part).suffix.lower()
    return suffix in (".md", ".markdown", ".html", ".htm", ".png", ".jpg", ".jpeg", ".gif", ".webp",
                      ".svg", ".pdf", ".txt", ".json", ".css", ".js", ".zip")


def check_local_file(
    file_path: str | Path,
    config: dict | None = None,
) -> dict:
    """Check a local .md or .html file: title present, images and links not broken (LOCAL FILE)."""
    started = time.time()
    cfg = config if config is not None else kitlib.load_config(None)
    p = Path(file_path)
    if not p.is_file():
        raise kitlib.KitError(f"File not found: {p}")
    suffix = p.suffix.lower()
    if suffix not in _LOCAL_FILE_SUFFIXES:
        raise kitlib.KitError(
            f"Unsupported file type '{p.suffix or '(none)'}' — the live check reads a .md or .html file."
        )
    data = p.read_bytes()
    sha = _sha256_bytes(data)
    text = data.decode("utf-8-sig", "replace")
    base_dir = p.parent
    checks: list[dict] = []
    problems: list[str] = []
    notes: list[str] = []
    qa_info = None
    is_html = suffix in (".html", ".htm")

    if is_html:
        parser = parse_html(text)
        page_title = parser.titles[0] if parser.titles else ""
        h1 = parser.h1s[0] if parser.h1s else ""
        expected_title = page_title or h1
        raw_images = [(i["src"], i["alt"]) for i in parser.images]
        raw_links = list(parser.links)
        title_ok = bool(_norm_text(page_title) or _norm_text(h1))
        if not title_ok:
            problems.append("[title] The HTML file has neither a <title> nor an <h1>.")
        detail = f"<title>: “{_short(page_title, 60) or '(missing)'}”, <h1>: “{_short(h1, 60) or '(missing)'}”"
        if page_title and h1 and _norm_text(page_title) != _norm_text(h1):
            notes.append("<title> and <h1> differ (normal for a title with a site name).")
        _check(checks, "title", "Title present", title_ok, detail)
    else:
        parsed = kitlib.split_front_matter(text)
        expected_title = str(parsed.data.get("title") or "").strip()
        title_ok = bool(expected_title)
        if parsed.errors:
            title_ok = False
            problems.append("[title] Front matter could not be parsed: " + "; ".join(parsed.errors))
        elif not expected_title:
            problems.append("[title] The draft has no title in its front matter.")
        page_title = ""
        h1 = ""
        detail = f"front matter title: “{_short(expected_title, 70) or '(missing)'}”"
        _check(checks, "title", "Title present", title_ok, detail)
        raw_images, raw_links = parse_markdown_assets(parsed.body)
        raw_images = [(src, "") for src in raw_images]
        try:
            report = qa_gate.run_qa(text, config=cfg, source=str(p))
            qa_info = _qa_summary(report)
        except Exception as exc:
            notes.append(f"QA gate could not run on this file: {exc}")

    # ---- images -------------------------------------------------------------
    img_items: list[dict] = []
    img_seen: set[str] = set()
    for src, _alt in raw_images:
        item = {"src": src, "resolved": "", "status": "unchecked", "http_status": None, "detail": ""}
        img_items.append(item)
        if not src:
            item["status"] = "broken"
            item["detail"] = "missing src attribute"
            continue
        low = src.lower()
        if low.startswith("data:"):
            item["status"] = "inline"
            item["detail"] = "inline data: image (not fetched)"
            continue
        if low.startswith(("http://", "https://")):
            item["resolved"] = src
            if src in img_seen:
                item["status"] = "duplicate"
                item["detail"] = "same image as an earlier one"
                continue
            img_seen.add(src)
            item["detail"] = "remote image — not fetched (the free Lite edition checks local files only)"
            continue
        if src.startswith("/"):
            item["resolved"] = src
            item["detail"] = "site-absolute path — cannot be verified from a local file"
            continue
        if low.startswith(_SKIP_SCHEMES):
            item["status"] = "broken"
            item["detail"] = f"unsupported image address scheme ({src.split(':', 1)[0]}:)"
            continue
        item["resolved"] = str((base_dir / urllib.parse.unquote(src.split('#', 1)[0].split('?', 1)[0])).resolve()) if src.split("#", 1)[0].split("?", 1)[0] else ""
        if _local_path_exists(base_dir, src):
            item["status"] = "ok"
            item["detail"] = "local file found"
        else:
            item["status"] = "broken"
            item["detail"] = f"local file not found next to {p.name}"
    broken_imgs = [i for i in img_items if i["status"] == "broken"]
    for item in broken_imgs:
        problems.append(f"[images] Broken image: {_short(item['src'], 90) or '(empty src)'} — {item['detail']}")
    checked_imgs = sum(1 for i in img_items if i["status"] in ("ok", "broken"))
    local_ok = sum(1 for i in img_items if i["status"] == "ok")
    if broken_imgs:
        img_detail = f"{len(broken_imgs)} of {len(img_items)} image(s) broken"
    elif img_items:
        img_detail = f"{len(img_items)} image(s) · {local_ok} local file(s) found · {len(img_items) - local_ok} not verifiable locally"
    else:
        img_detail = "no images in this file"
    _check(checks, "images", "Images intact", not broken_imgs, img_detail)

    # ---- links --------------------------------------------------------------
    link_items: list[dict] = []
    link_seen: set[str] = set()
    internal = external = 0
    for href in raw_links:
        item = {"href": href, "resolved": "", "kind": "internal", "status": "unchecked", "http_status": None, "detail": ""}
        link_items.append(item)
        if not href:
            item["status"] = "broken"
            item["detail"] = "empty href"
            continue
        if href.startswith("#"):
            item["status"] = "anchor"
            item["detail"] = "in-page anchor"
            continue
        low = href.lower()
        if low.startswith(("mailto:", "tel:", "sms:", "javascript:", "data:", "about:")):
            item["status"] = "skipped"
            item["detail"] = f"{href.split(':', 1)[0]}: link (not checked)"
            continue
        if low.startswith(("http://", "https://")):
            item["kind"] = "external"
            external += 1
            item["resolved"] = href
            key = href.split("#", 1)[0]
            if key in link_seen:
                item["status"] = "duplicate"
                item["detail"] = "same target as an earlier link"
                continue
            link_seen.add(key)
            item["detail"] = "external link — not tested (the free Lite edition checks local files only)"
            continue
        internal += 1
        if href.startswith("/") and not _looks_like_local_file(href):
            item["resolved"] = href
            item["detail"] = "site-absolute path — cannot be verified from a local file"
            continue
        if not _looks_like_local_file(href):
            item["resolved"] = href
            item["detail"] = "relative page link — cannot be verified from a local file"
            continue
        path_part = urllib.parse.unquote(href.split("#", 1)[0].split("?", 1)[0])
        item["resolved"] = str((base_dir / path_part).resolve())
        if _local_path_exists(base_dir, href):
            item["status"] = "ok"
            item["detail"] = "local file found"
        else:
            item["status"] = "broken"
            item["detail"] = "local file not found"
    broken_links = [i for i in link_items if i["status"] == "broken"]
    for item in broken_links:
        problems.append(f"[links] Dead link: {_short(item['href'], 90) or '(empty href)'} — {item['detail']}")
    checked_links = sum(1 for i in link_items if i["status"] in ("ok", "broken"))
    if broken_links:
        link_detail = f"{len(broken_links)} of {len(link_items)} link(s) dead"
    else:
        link_detail = f"{len(link_items)} link(s) · {internal} internal / {external} external"
    _check(checks, "links", "Links intact", not broken_links, link_detail)

    # ---- fingerprint + QA summary -------------------------------------------
    sha_detail = f"SHA-256 {sha[:16]}… · {len(data):,} bytes"
    if qa_info:
        sha_detail += f" · QA {qa_info['status']} ({qa_info['checks_passed']}/{qa_info['checks_total']} checks, {qa_info['error_count']} errors)"
        if qa_info.get("status") != "PASS":
            notes.append(f"The QA gate status of this draft is {qa_info.get('status')}.")
    _check(checks, "draft_hash", "File fingerprint + QA gate", True, sha_detail, role="info")

    ok = all(c["ok"] for c in checks if c["role"] == "gate")
    return {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "generated_at": kitlib.utc_now_iso(),
        "mode": "local",
        "status": STATUS_LOCAL if ok else STATUS_FAILED,
        "ok": ok,
        "exit_code": 0 if ok else 1,
        "badge": STATUS_LOCAL if ok else STATUS_FAILED,
        "reason": "",
        "slug": str(kitlib.split_front_matter(text).data.get("slug") or "") if not is_html else "",
        "title": {"expected": expected_title, "page_title": page_title, "h1": h1,
                  "title_match": None, "h1_match": None, "ok": title_ok},
        "target": {"url": "", "final_url": "", "file": str(p)},
        "http": {"status": None, "ok": None, "redirects": [], "elapsed_ms": 0, "content_type": "", "error": ""},
        "images": {"count": len(img_items), "checked": checked_imgs, "broken": len(broken_imgs), "items": img_items},
        "links": {"count": len(link_items), "internal": internal, "external": external,
                  "checked": checked_links, "broken": len(broken_links), "items": link_items},
        "draft": {"path": str(p), "sha256": sha, "bytes": len(data), "title": expected_title},
        "qa": qa_info,
        "checks": checks,
        "problems": problems,
        "notes": notes,
        "elapsed_ms": int((time.time() - started) * 1000),
    }


# ---------------------------------------------------------------------------
# Reports: human text, Markdown one-pager, HTML one-pager
# ---------------------------------------------------------------------------

def _badge_class(status: str) -> str:
    if status == STATUS_LIVE_OK:
        return "ok"
    if status == STATUS_FAILED:
        return "fail"
    if status == STATUS_LOCAL:
        return "local"
    return "none"


def format_human(result: dict) -> str:
    lines = [
        f"Post-Publish Live Check v{result.get('version', TOOL_VERSION)} — {result['status']}",
    ]
    if result["mode"] == "url":
        lines.append(f"  URL   : {result['target']['url']}" + (f" -> {result['target']['final_url']}" if result["target"].get("final_url") and result["target"]["final_url"] != result["target"]["url"] else ""))
    elif result["mode"] == "local":
        lines.append(f"  File  : {result['target']['file']}")
    if result.get("reason"):
        lines.append(f"  Reason: {result['reason']}")
    for c in result.get("checks") or []:
        tag = "OK  " if c["ok"] else "FAIL"
        lines.append(f"  [{tag}] {c['label']} — {c['detail']}")
    if result.get("draft", {}).get("sha256"):
        lines.append(f"  Draft SHA-256: {result['draft']['sha256']}")
    for p in result.get("problems") or []:
        lines.append(f"  PROBLEM: {p}")
    for n in result.get("notes") or []:
        lines.append(f"  note: {n}")
    reports = result.get("report_files") or {}
    if reports:
        lines.append("  Reports:")
        for kind in ("json", "markdown", "html"):
            if reports.get(kind):
                lines.append(f"    {kind:<8} {reports[kind]}")
    lines.append(f"  Badge : {result['status']}")
    return "\n".join(lines)


def format_markdown(result: dict) -> str:
    status = result["status"]
    lines = [f"# Post-Publish Live Check — {status}", ""]
    lines.append(f"- **Result:** `{status}`")
    lines.append(f"- **Checked at:** {result.get('generated_at', '')}")
    if result["mode"] == "url":
        lines.append(f"- **URL:** {result['target']['url']}")
        if result["target"].get("final_url") and result["target"]["final_url"] != result["target"]["url"]:
            lines.append(f"- **Final URL:** {result['target']['final_url']}")
    elif result["mode"] == "local":
        lines.append(f"- **File:** {result['target']['file']}")
    if result.get("slug"):
        lines.append(f"- **Slug:** `{result['slug']}`")
    if result.get("reason"):
        lines.append(f"- **Reason:** {result['reason']}")
    lines.append("")
    if result.get("checks"):
        lines.append("| Check | Result | Detail |")
        lines.append("|---|---|---|")
        for c in result["checks"]:
            mark = "PASS" if c["ok"] else "FAIL"
            detail = str(c["detail"]).replace("|", "\\|")
            lines.append(f"| {c['label']} | {mark} | {detail} |")
        lines.append("")
    if result.get("problems"):
        lines.append("## Problems found")
        lines.append("")
        for p in result["problems"]:
            lines.append(f"- {p}")
        lines.append("")
    images = result.get("images") or {}
    if images.get("items"):
        lines.append("## Images")
        lines.append("")
        lines.append("| # | Image | Status | Detail |")
        lines.append("|---|---|---|---|")
        for i, item in enumerate(images["items"][:30], 1):
            src = str(item.get("resolved") or item.get("src") or "").replace("|", "\\|")
            lines.append(f"| {i} | {_short(src, 80)} | {item.get('status')} | {str(item.get('detail', '')).replace('|', '/')} |")
        lines.append("")
    links = result.get("links") or {}
    if links.get("items"):
        lines.append("## Links")
        lines.append("")
        lines.append("| # | Link | Kind | Status | Detail |")
        lines.append("|---|---|---|---|---|")
        shown = [i for i in links["items"] if i.get("status") not in ("duplicate", "anchor", "skipped")][:30]
        for i, item in enumerate(shown, 1):
            href = str(item.get("resolved") or item.get("href") or "").replace("|", "\\|")
            lines.append(f"| {i} | {_short(href, 80)} | {item.get('kind', '')} | {item.get('status')} | {str(item.get('detail', '')).replace('|', '/')} |")
        lines.append("")
    draft = result.get("draft") or {}
    if draft.get("sha256"):
        lines.append("## Draft fingerprint")
        lines.append("")
        lines.append(f"- File: `{draft.get('path', '')}`")
        lines.append(f"- SHA-256: `{draft['sha256']}`")
        lines.append(f"- Size: {draft.get('bytes', 0):,} bytes")
        qa = result.get("qa")
        if qa:
            lines.append(f"- QA gate: **{qa.get('status')}** — {qa.get('checks_passed')}/{qa.get('checks_total')} checks passed, "
                         f"{qa.get('error_count')} error(s), {qa.get('warning_count')} warning(s)")
        lines.append("")
    if result.get("notes"):
        lines.append("## Notes")
        lines.append("")
        for n in result["notes"]:
            lines.append(f"- {n}")
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("Local file check only: no network request was made.")
    lines.append(f"AutoPublish Skills Kit v{result.get('version', TOOL_VERSION)} · Independent product.")
    return "\n".join(lines) + "\n"


def _html_escape(value) -> str:
    return _html.escape(str(value if value is not None else ""), quote=True)


def format_html(result: dict) -> str:
    status = result["status"]
    cls = _badge_class(status)
    rows = []
    for c in result.get("checks") or []:
        icon = "✓" if c["ok"] else "✗"
        c_cls = "pass" if c["ok"] else "fail"
        rows.append(
            f'<tr><td class="lbl">{_html_escape(c["label"])}</td>'
            f'<td class="res {c_cls}">{icon} {"PASS" if c["ok"] else "FAIL"}</td>'
            f'<td class="det">{_html_escape(c["detail"])}</td></tr>'
        )
    checks_html = "\n".join(rows) or '<tr><td colspan="3" class="det">No checks were run.</td></tr>'

    problems_html = ""
    if result.get("problems"):
        items = "".join(f"<li>{_html_escape(p)}</li>" for p in result["problems"])
        problems_html = f'<section class="problems"><h2>Problems found</h2><ul>{items}</ul></section>'

    img_items = (result.get("images") or {}).get("items") or []
    img_rows = []
    for i, item in enumerate(img_items[:12], 1):
        src = item.get("resolved") or item.get("src") or ""
        st = item.get("status", "")
        st_cls = "bad" if st == "broken" else ("good" if st in ("ok", "inline") else "neutral")
        img_rows.append(
            f'<tr><td class="num">{i}</td><td class="mono">{_html_escape(_short(src, 86))}</td>'
            f'<td><span class="chip {st_cls}">{_html_escape(st)}</span></td>'
            f'<td class="det">{_html_escape(item.get("detail", ""))}</td></tr>'
        )
    images_html = ""
    if img_rows:
        more = f'<div class="more">+{len(img_items) - 12} more</div>' if len(img_items) > 12 else ""
        images_html = (
            '<section><h2>Images</h2><table class="list"><thead><tr><th>#</th><th>Source</th><th>Status</th><th>Detail</th></tr></thead>'
            f'<tbody>{"".join(img_rows)}</tbody></table>{more}</section>'
        )

    link_items = [l for l in ((result.get("links") or {}).get("items") or [])
                  if l.get("status") not in ("duplicate", "anchor", "skipped")]
    link_rows = []
    for i, item in enumerate(link_items[:12], 1):
        href = item.get("resolved") or item.get("href") or ""
        st = item.get("status", "")
        st_cls = "bad" if st == "broken" else ("good" if st == "ok" else "neutral")
        link_rows.append(
            f'<tr><td class="num">{i}</td><td class="mono">{_html_escape(_short(href, 86))}</td>'
            f'<td class="det">{_html_escape(item.get("kind", ""))}</td>'
            f'<td><span class="chip {st_cls}">{_html_escape(st)}</span></td>'
            f'<td class="det">{_html_escape(item.get("detail", ""))}</td></tr>'
        )
    links_html = ""
    if link_rows:
        more = f'<div class="more">+{len(link_items) - 12} more</div>' if len(link_items) > 12 else ""
        links_html = (
            '<section><h2>Links</h2><table class="list"><thead><tr><th>#</th><th>Link</th><th>Kind</th><th>Status</th><th>Detail</th></tr></thead>'
            f'<tbody>{"".join(link_rows)}</tbody></table>{more}</section>'
        )

    draft = result.get("draft") or {}
    qa = result.get("qa")
    chip_html = ""
    if draft.get("sha256"):
        qa_bits = ""
        if qa:
            qa_cls = "good" if qa.get("status") == "PASS" else "bad"
            qa_bits = (f'<span class="chip {qa_cls}">QA {_html_escape(qa.get("status"))}</span> '
                       f'<span class="muted">{qa.get("checks_passed")}/{qa.get("checks_total")} checks · '
                       f'{qa.get("error_count")} errors · {qa.get("warning_count")} warnings</span>')
        chip_html = f"""
    <section class="fingerprint">
      <div><div class="k">Draft fingerprint (SHA-256)</div><div class="mono big">{_html_escape(draft.get("sha256"))}</div>
      <div class="muted">{_html_escape(draft.get("path", ""))} · {draft.get("bytes", 0):,} bytes</div></div>
      <div class="qa">{qa_bits}</div>
    </section>"""

    notes_html = ""
    if result.get("notes"):
        notes_html = '<section class="notes"><h2>Notes</h2><ul>' + "".join(
            f"<li>{_html_escape(n)}</li>" for n in result["notes"]) + "</ul></section>"

    if result["mode"] == "url":
        target_label = "Published URL"
        target_value = result["target"]["url"]
        if result["target"].get("final_url") and result["target"]["final_url"] != result["target"]["url"]:
            target_value = f'{result["target"]["url"]} → {result["target"]["final_url"]}'
    elif result["mode"] == "local":
        target_label = "Local file"
        target_value = result["target"]["file"]
    else:
        target_label = "Target"
        target_value = result.get("reason", "")

    http = result.get("http") or {}
    req_bits = []
    if result["mode"] == "url":
        req_bits.append(f"GET · HTTP {http.get('status') if http.get('status') is not None else '—'} · {http.get('elapsed_ms', 0)} ms")
        if http.get("redirects"):
            req_bits.append(f"{len(http['redirects'])} redirect(s)")
        req_bits.append("read-only")
    else:
        req_bits.append("local file · read-only")
    req_bits.append(f"draft SHA-256 {'on' if draft.get('sha256') else 'not recorded'}")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Post-Publish Live Check — {_html_escape(status)}</title>
<style>
  :root {{ --navy:#0f1a30; --ink:#1c2536; --muted:#66738a; --line:#dfe5ee; --bg:#f4f6fa; --card:#ffffff;
           --green:#127a5a; --green-bg:#e2f5ec; --red:#b3261e; --red-bg:#fde8e6; --amber:#8a5a00; --amber-bg:#fff3d6; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink); font-family: "Liberation Sans", "Noto Sans", Arial, Helvetica, sans-serif; line-height:1.45; }}
  .wrap {{ max-width: 1120px; margin: 0 auto; padding: 36px 40px 44px; }}
  header.top {{ display:flex; justify-content:space-between; align-items:baseline; border-bottom:2px solid var(--navy); padding-bottom:10px; margin-bottom:22px; }}
  .brand {{ font-size:13px; letter-spacing:.12em; font-weight:700; color:var(--navy); }}
  .stamp {{ font-size:13px; color:var(--muted); }}
  .hero {{ display:flex; gap:22px; align-items:center; margin-bottom:18px; }}
  .badge {{ font-size:30px; font-weight:800; letter-spacing:.02em; padding:12px 26px; border-radius:12px; white-space:nowrap; }}
  .badge.ok {{ background:var(--green-bg); color:var(--green); border:2px solid var(--green); }}
  .badge.fail {{ background:var(--red-bg); color:var(--red); border:2px solid var(--red); }}
  .badge.local {{ background:#e7ecfa; color:#27408b; border:2px solid #27408b; }}
  .badge.none {{ background:#eceff3; color:#4a5568; border:2px solid #8a95a5; }}
  .hero .t meta {{ display:block; }}
  h1 {{ font-size:24px; margin:0 0 4px; color:var(--navy); }}
  .target {{ font-size:15px; color:var(--ink); word-break:break-all; }}
  .target b {{ color:var(--muted); font-weight:600; margin-right:6px; }}
  .reqline {{ font-size:13px; color:var(--muted); margin-top:4px; }}
  .cards {{ display:grid; grid-template-columns: repeat(4, 1fr); gap:12px; margin: 0 0 20px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:12px 14px; }}
  .card .k {{ font-size:11px; letter-spacing:.08em; text-transform:uppercase; color:var(--muted); font-weight:700; }}
  .card .v {{ font-size:19px; font-weight:700; color:var(--navy); margin-top:2px; }}
  .card .v.good {{ color:var(--green); }} .card .v.bad {{ color:var(--red); }}
  h2 {{ font-size:15px; letter-spacing:.04em; text-transform:uppercase; color:var(--muted); margin:22px 0 8px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:10px; overflow:hidden; font-size:14px; }}
  th {{ text-align:left; background:#eef2f8; color:var(--navy); font-size:12px; letter-spacing:.05em; text-transform:uppercase; padding:8px 10px; }}
  td {{ padding:8px 10px; border-top:1px solid var(--line); vertical-align:top; }}
  td.lbl {{ font-weight:700; width:210px; }}
  td.res {{ width:92px; font-weight:800; font-size:13px; }}
  td.res.pass {{ color:var(--green); }} td.res.fail {{ color:var(--red); }}
  td.det {{ color:#3a465c; font-size:13px; }}
  td.num {{ width:34px; color:var(--muted); }}
  .mono {{ font-family:"Liberation Mono","Noto Sans Mono","SFMono-Regular",Consolas,monospace; font-size:12.5px; word-break:break-all; }}
  .mono.big {{ font-size:14px; color:var(--navy); }}
  .chip {{ display:inline-block; font-size:11.5px; font-weight:700; padding:2px 8px; border-radius:20px; }}
  .chip.good {{ background:var(--green-bg); color:var(--green); }}
  .chip.bad {{ background:var(--red-bg); color:var(--red); }}
  .chip.neutral {{ background:#eef1f6; color:#55617a; }}
  .fingerprint {{ display:flex; justify-content:space-between; gap:24px; background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; margin-top:22px; }}
  .fingerprint .k {{ font-size:11px; letter-spacing:.08em; text-transform:uppercase; color:var(--muted); font-weight:700; margin-bottom:2px; }}
  .fingerprint .qa {{ text-align:right; }}
  .muted {{ color:var(--muted); font-size:13px; }}
  .more {{ font-size:12px; color:var(--muted); margin-top:4px; text-align:right; }}
  .problems {{ background:var(--red-bg); border:1px solid var(--red); border-radius:10px; padding:10px 16px; margin-top:18px; }}
  .problems h2 {{ color:var(--red); margin:4px 0 6px; }}
  .problems li {{ font-size:13.5px; }}
  .notes li {{ font-size:13.5px; color:#3a465c; }}
  footer {{ margin-top:26px; padding-top:12px; border-top:1px solid var(--line); display:flex; justify-content:space-between; font-size:12px; color:var(--muted); }}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div class="brand">AUTOPUBLISH SKILLS KIT · POST-PUBLISH LIVE CHECK</div>
    <div class="stamp">{_html_escape(result.get('generated_at', ''))}</div>
  </header>
  <div class="hero">
    <div class="badge {cls}">{_html_escape(status)}</div>
    <div class="t">
      <h1>{_html_escape(result.get('title', {}).get('expected') or result.get('slug') or 'Live check report')}</h1>
      <div class="target"><b>{_html_escape(target_label)}</b>{_html_escape(target_value)}</div>
      <div class="reqline">{_html_escape(' · '.join(req_bits))}</div>
    </div>
  </div>
  <div class="cards">
    <div class="card"><div class="k">HTTP status</div><div class="v {'good' if http.get('ok') else ('bad' if result['mode']=='url' else '')}">{_html_escape(('HTTP ' + str(http.get('status')) + (' OK' if http.get('ok') else '')) if http.get('status') is not None else ('—' if result['mode']=='url' else 'local file'))}</div></div>
    <div class="card"><div class="k">Title / H1</div><div class="v {'good' if (result.get('title') or {}).get('ok') else ('bad' if result['mode']=='url' else '')}">{'matched' if (result.get('title') or {}).get('ok') else ('missing' if result['mode']=='url' else 'present')}</div></div>
    <div class="card"><div class="k">Images</div><div class="v {'bad' if (result.get('images') or {}).get('broken') else 'good'}">{result.get('images', {}).get('count', 0)} found · {result.get('images', {}).get('broken', 0)} broken</div></div>
    <div class="card"><div class="k">Links</div><div class="v {'bad' if (result.get('links') or {}).get('broken') else 'good'}">{result.get('links', {}).get('count', 0)} found · {result.get('links', {}).get('broken', 0)} dead</div></div>
  </div>
  <h2>Checks</h2>
  <table>
    <thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead>
    <tbody>
{checks_html}
    </tbody>
  </table>
  {problems_html}
  {images_html}
  {links_html}
  {chip_html}
  {notes_html}
  <footer>
    <span>Local file check · no network request was made · read-only</span>
    <span>AutoPublish Skills Kit v{_html_escape(result.get('version', TOOL_VERSION))} · Independent product</span>
  </footer>
</div>
</body>
</html>
"""


def _report_stem(result: dict) -> str:
    slug = str(result.get("slug") or "").strip()
    if not slug:
        target = result.get("target") or {}
        src = target.get("url") or target.get("file") or ""
        pu = urllib.parse.urlparse(src)
        slug = Path(pu.path.rstrip("/") or "index").stem or Path(src).stem or "page"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"live-check-{kitlib.safe_filename(slug)}-{stamp}"


def write_reports(result: dict, report_dir: str | Path | None = None, name: str | None = None) -> dict:
    """Write <name>.json, <name>.md and <name>.html into report_dir; returns their paths."""
    out_dir = Path(report_dir) if report_dir else Path("out") / "live_check"
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = kitlib.safe_filename(name) if name else _report_stem(result)
    json_path = out_dir / f"{stem}.json"
    md_path = out_dir / f"{stem}.md"
    html_path = out_dir / f"{stem}.html"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_markdown(result), encoding="utf-8")
    html_path.write_text(format_html(result), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path), "html": str(html_path), "dir": str(out_dir)}


# ---------------------------------------------------------------------------
# One-call runner: check + reports + publish_log.jsonl line
# ---------------------------------------------------------------------------

def run_live_check(
    file_path: str | Path | None = None,
    config: dict | None = None,
    report_dir: str | Path | None = None,
    log_path: str | Path | None = None,
    append_to_log: bool = True,
    report_name: str | None = None,
    run_id: str | None = None,
    source_target: str | None = None,
    url: str | None = None,
) -> dict:
    """Run the local file check, write the 3 reports and append one log line.

    This free Lite edition checks local .md / .html files only. Passing `url`
    is refused with an upgrade message: live URL checking is part of the full
    AutoPublish Skills Kit.
    """
    if url:
        raise kitlib.KitError(LIVE_URL_UPGRADE_MESSAGE)
    if not file_path:
        raise kitlib.KitError("Give --file (a local .md or .html file). " + LIVE_URL_UPGRADE_MESSAGE)
    cfg = config if config is not None else kitlib.load_config(None)
    result = check_local_file(file_path, config=cfg)

    if report_dir is None:
        configured = str(kitlib.cfg_get(cfg, "live_check.report_dir", "") or "").strip()
        if configured:
            report_dir = configured
        elif log_path:
            report_dir = str(Path(log_path).parent / "live_check")
        else:
            report_dir = str(Path("out") / "live_check")
    report_files = write_reports(result, report_dir=report_dir, name=report_name)
    result["report_files"] = report_files
    # keep the JSON on disk in sync with the report_files block
    try:
        Path(report_files["json"]).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass

    run_id = run_id or (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8])
    result["run_id"] = run_id
    if append_to_log:
        target_log = log_path
        if target_log is None:
            target_log = str(kitlib.cfg_get(cfg, "publish.log_file", "out/publish_log.jsonl") or "out/publish_log.jsonl")
        entry = log_writer.build_entry(
            "live_check",
            run_id=run_id,
            target="live_check",
            slug=result.get("slug", ""),
            title=(result.get("title") or {}).get("expected", ""),
            status=result["status"],
            ok=bool(result["ok"]),
            url=result["target"].get("url") or "",
            path=result["target"].get("file") or "",
            http_status=(result.get("http") or {}).get("status"),
            qa_status=(result.get("qa") or {}).get("status", ""),
            live_status=result["status"],
            draft_sha256=(result.get("draft") or {}).get("sha256", ""),
            report=report_files.get("html", ""),
            duration_ms=result.get("elapsed_ms", 0),
            source_target=source_target or result["mode"],
        )
        try:
            log_writer.append_log(target_log, entry)
            result["log_file"] = str(target_log)
        except OSError as exc:
            result.setdefault("notes", []).append(f"Could not write the publish log '{target_log}': {exc}")
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    kitlib.configure_stdout()
    parser = argparse.ArgumentParser(
        prog="live_check.py",
        description="Post-Publish Live Check (free Lite edition): check a local .md or .html file for a missing title, broken local images or dead local links.",
    )
    parser.add_argument("--file", dest="file_path", help="A local .md or .html file to check (the free Lite edition checks local files only).")
    parser.add_argument("--url", help="Not available in the free Lite edition — live URL checking is a full-kit feature.")
    parser.add_argument("--config", help="Path to config.yaml (optional).")
    parser.add_argument("--report-dir", help="Directory for the JSON / Markdown / HTML report (default out/live_check).")
    parser.add_argument("--log", help="Path to publish_log.jsonl (default from config: out/publish_log.jsonl).")
    parser.add_argument("--no-log", action="store_true", help="Do not append a line to publish_log.jsonl.")
    parser.add_argument("--json", action="store_true", help="Print the full result JSON instead of the short summary.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {TOOL_VERSION}")
    args = parser.parse_args(argv)

    if args.url:
        print(json.dumps({"ok": False, "status": STATUS_NOT_CHECKED,
                          "error": LIVE_URL_UPGRADE_MESSAGE}, ensure_ascii=False))
        return 2
    if not args.file_path:
        print(json.dumps({"ok": False, "status": STATUS_NOT_CHECKED,
                          "error": "Give --file (a local .md or .html file). " + LIVE_URL_UPGRADE_MESSAGE},
                         ensure_ascii=False))
        return 2
    try:
        cfg = kitlib.load_config(args.config) if args.config else kitlib.load_config(None)
    except kitlib.KitError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    try:
        result = run_live_check(
            file_path=args.file_path, config=cfg,
            report_dir=args.report_dir, log_path=args.log, append_to_log=not args.no_log,
        )
    except kitlib.KitError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:  # unexpected bug: answer in JSON, never a bare traceback
        print(json.dumps({"ok": False, "error": f"Unexpected error: {exc!r}"}, ensure_ascii=False))
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_human(result))
    return int(result["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
