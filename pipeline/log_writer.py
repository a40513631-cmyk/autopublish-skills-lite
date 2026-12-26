#!/usr/bin/env python3
"""log_writer.py — append-only JSONL publishing log.

Every publish attempt (success, failure, dry run) appends one JSON object per
line with a UTC timestamp, so you always have a record of what went out where.

Usage:
  python3 pipeline/log_writer.py --log out/publish_log.jsonl --list
  python3 pipeline/log_writer.py --log out/publish_log.jsonl --list --limit 5

As a library:
  import log_writer
  log_writer.append_log("out/publish_log.jsonl", {"action": "publish", "ok": True, ...})
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

try:
    import kitlib
except ImportError:  # allow running from any working directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kitlib

LOG_FIELDS = [
    "ts",
    "run_id",
    "action",
    "target",
    "slug",
    "title",
    "status",
    "ok",
    "dry_run",
    "qa_status",
    "post_id",
    "url",
    "path",
    "http_status",
    "live_status",
    "draft_sha256",
    "report",
    "duration_ms",
    "error",
]


def build_entry(action: str = "publish", **fields) -> dict:
    """Create a log entry with a UTC timestamp and the standard field order."""
    entry = {"ts": kitlib.utc_now_iso(), "action": action}
    for key in LOG_FIELDS:
        if key == "ts" or key == "action":
            continue
        if key in fields:
            entry[key] = fields[key]
    for key, value in fields.items():
        if key not in entry:
            entry[key] = value
    return entry


def append_log(log_path: str | Path, entry: dict) -> dict:
    """Append one JSON line to the log file (creating parent directories)."""
    record = dict(entry)
    record.setdefault("ts", kitlib.utc_now_iso())
    record.setdefault("action", "publish")
    p = Path(log_path)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=False)
    # O_APPEND keeps a single write atomic for small lines on local filesystems.
    # O_BINARY stops Windows from turning \n into \r\n so every line stays valid JSONL.
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(str(p), flags, 0o644)
    data = (line + "\n").encode("utf-8")
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    finally:
        os.close(fd)
    return record


def read_log(log_path: str | Path) -> list[dict]:
    """Read a JSONL log, skipping malformed lines."""
    p = Path(log_path)
    if not p.exists():
        return []
    entries: list[dict] = []
    for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def find_previous_publish(log_path: str | Path, slug: str, target: str) -> dict | None:
    """Return the most recent successful real publish of this slug+target, if any.

    Used by the orchestrator to warn before a re-run creates a second CMS post.
    """
    try:
        entries = read_log(log_path)
    except (OSError, UnicodeDecodeError):
        return None
    wanted_slug = str(slug or "").strip().lower()
    wanted_target = str(target or "").strip().lower()
    found: dict | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if not entry.get("ok") or entry.get("dry_run"):
            continue
        if str(entry.get("slug") or "").strip().lower() != wanted_slug:
            continue
        if str(entry.get("target") or "").strip().lower() != wanted_target:
            continue
        found = entry
    return found


def main(argv: list[str] | None = None) -> int:
    kitlib.configure_stdout()
    parser = argparse.ArgumentParser(prog="log_writer.py", description="Inspect a JSONL publishing log.")
    parser.add_argument("--log", required=True, help="Path to the JSONL log file.")
    parser.add_argument("--list", action="store_true", help="Print the log entries.")
    parser.add_argument("--limit", type=int, default=20, help="Show only the last N entries (0 shows none).")
    parser.add_argument("--version", action="version", version=f"%(prog)s {kitlib.KIT_VERSION}")
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error("--limit must be 0 or greater")
    try:
        entries = read_log(args.log)
    except OSError as exc:
        print(json.dumps({"ok": False, "error": f"Cannot read log file: {exc}"}, ensure_ascii=False))
        return 1
    if args.list:
        shown = entries[-args.limit :] if args.limit > 0 else []
        print(json.dumps({"count": len(entries), "entries": shown}, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"count": len(entries)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
