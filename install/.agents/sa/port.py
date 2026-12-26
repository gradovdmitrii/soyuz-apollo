"""
---
name: s-a-port-status
description: Inspect ordinary port files and declared cross-skill parcel status without opening archives.
type: script
inputs: Station root and optional JSON output
outputs: read-only port snapshot; no transfer, integrity proof or authorization
side_effects: none
destructive: false
requires_owner: false
version: 0.1.0-draft.1
origin: Soyuz-Apollo Framework | by Dmitrii Gradov | 2026-12
---
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

from .common import say

RECEIPT_SCHEMA = "sa-port-receipt/1"
OUTPUT_SCHEMA = "sa-port-status/1"
STATES = frozenset({
    "parcel_saved", "awaiting_send", "sent", "received", "parcel_intact",
    "copy_verified", "live_applied", "blocked",
})
TERMINAL = frozenset({"copy_verified", "live_applied"})
BOXES = ("inbox", "outbox")
SUFFIX = ".receipt.json"
RECEIPT_LIMIT = 16_384
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
ARCHIVE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,190}\.zip", re.ASCII)


def _kind(path: Path) -> tuple[str, os.stat_result | None]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "unreadable", None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & REPARSE:
        return "link_or_reparse", info
    if stat.S_ISDIR(info.st_mode):
        return "directory", info
    if stat.S_ISREG(info.st_mode):
        return "file", info
    return "non_regular", info


def _receipt(path: Path, expected: os.stat_result) -> dict | None:
    # Metadata alone is opened; a ZIP or arbitrary port file is never read.
    if expected.st_size > RECEIPT_LIMIT:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                     getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            observed = os.fstat(stream.fileno())
            if not stat.S_ISREG(observed.st_mode) or not os.path.samestat(expected, observed):
                return None
            raw = stream.read(RECEIPT_LIMIT + 1)
        if len(raw) > RECEIPT_LIMIT:
            return None
        obj = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("schema") != RECEIPT_SCHEMA:
        return None
    name, phase, parcel_id, digest = (obj.get(k) for k in ("archive", "status", "parcel_id", "sha256"))
    if not all(isinstance(s, str) for s in (name, phase, parcel_id, digest)):
        return None
    if not ARCHIVE.fullmatch(name) or name[:-4] + SUFFIX != path.name or phase not in STATES:
        return None
    if not re.fullmatch(r"[a-f0-9]{32}", parcel_id) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        return None
    return {"archive": name, "declared_status": phase, "parcel_id": parcel_id, "declared_sha256": digest}


def scan(root: Path) -> dict:
    entries, issues = [], []
    def rel(path):
        return path.relative_to(root).as_posix()
    def issue(path, reason):
        issues.append({"path": rel(path), "reason": reason})

    def directory(folder, dedicated=False):
        kind, _ = _kind(folder)
        if kind != "directory":
            if kind != "missing":
                issue(folder, kind)
            return
        try:
            children = sorted(folder.iterdir(), key=lambda p: p.name)
        except OSError:
            issue(folder, "unreadable")
            return
        files = {}
        for path in children:
            if path.name == ".gitkeep":
                continue
            kind, info = _kind(path)
            if path.name == "sa-cloud-clone" and not dedicated and kind == "directory":
                directory(path, True)
                continue
            if kind in {"file", "directory"}:
                files[path.name] = (path, kind, info)
            else:
                issue(path, kind)
        paired = set()
        for name, (path, kind, info) in files.items():
            if kind != "file" or not name.endswith(SUFFIX):
                continue
            record = _receipt(path, info)
            if record is None:
                issue(path, "invalid_or_unsupported_receipt")
                continue
            paired.add(name)
            item = files.get(record["archive"])
            archive_present = item is not None and item[1] == "file"
            if archive_present:
                paired.add(record["archive"])
            state = ("declared_parcel" if archive_present else
                     "retained_record" if record["declared_status"] in TERMINAL else "archive_missing")
            entries.append({"path": rel(path), "type": state, "archive_present": archive_present,
                            "integrity_verified": False, **record})
        for name, (path, kind, info) in files.items():
            if name not in paired:
                entries.append({"path": rel(path), "type": "unclassified_" + kind,
                                "bytes": info.st_size if kind == "file" else None})

    port = root / "port"
    port_kind, _ = _kind(port)
    if port_kind == "directory":
        for box in BOXES:
            directory(port / box)
    elif port_kind != "missing":
        issue(port, port_kind)
    seen = {}
    for entry in entries:
        if "parcel_id" in entry:
            seen.setdefault(entry["parcel_id"], set()).add(entry["declared_sha256"])
    conflicts = sorted(key for key, digests in seen.items() if len(digests) > 1)
    if conflicts:
        for entry in entries:
            if entry.get("parcel_id") in conflicts:
                entry["type"] = "conflicting_receipts"
    return {"schema": OUTPUT_SCHEMA, "network_used": False, "read_only": True,
            "entries": sorted(entries, key=lambda x: x["path"]),
            "issues": sorted(issues, key=lambda x: x["path"]), "conflicting_ids": conflicts}


def run(root: Path, as_json: bool = False) -> int:
    result = scan(root)
    if as_json:
        say(json.dumps(result, ensure_ascii=True, sort_keys=True))
    else:
        say("PORT: read-only; receipt status is declared, not verified")
        for entry in result["entries"]:
            phase = f" ({entry['declared_status']})" if "declared_status" in entry else ""
            say(f"  {entry['type']}{phase}: {json.dumps(entry['path'], ensure_ascii=True)}")
        for issue in result["issues"]:
            say(f"  skipped {issue['reason']}: {json.dumps(issue['path'], ensure_ascii=True)}")
        if not result["entries"] and not result["issues"]:
            say("  no items in the scanned inbox or outbox")
    return 0
