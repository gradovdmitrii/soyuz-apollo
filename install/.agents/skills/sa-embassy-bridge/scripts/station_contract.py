"""
---
name: cloud-bridge-station-contract
description: Validate a Station fingerprint, source name and receiving role.
type: script
inputs: Station path, name, role, number
outputs: validated version, names or refusal
side_effects: none
destructive: false
requires_owner: false
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (SA-Cloud-Clone packaging) | 2026-12
---
Portable Station fingerprint and name rules; never execute incoming code.
"""
from pathlib import Path
import re
import stat

SECRET_PATTERNS = tuple((name, re.compile(pat)) for name, pat in (
 ("private-key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
 ("git-token", r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_\-]{20,})\b"),
 ("aws-key", r"\bAKIA[0-9A-Z]{16}\b"),
 ("api-key", r"\bsk-[A-Za-z0-9]{24,}\b"),
))

def station_version(root: Path, require_contour=True):
    def plain(rel, flag):
        path = root
        for part in Path(rel).parts:
            path = path / part
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 1024:
                raise ValueError("not_a_soyuz_apollo_station")
        if not flag(st.st_mode):
            raise ValueError("not_a_soyuz_apollo_station")
        return path
    try:
        plain("sa.py", stat.S_ISREG)
        plain(".agents/sa", stat.S_ISDIR)
        if require_contour and not any((root / k).is_dir() for k in ("projects", "system-projects")):
            raise ValueError("not_a_soyuz_apollo_station")
        stamp = plain(".agents/VERSION", stat.S_ISREG).read_text(encoding="utf-8").strip()
        core = plain(".agents/AGENTS.md", stat.S_ISREG).read_text(encoding="utf-8")
        rules = plain("AGENTS.md", stat.S_ISREG).read_text(encoding="utf-8")
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?: \(src [0-9A-Za-z-]+\))?", stamp):
            raise ValueError("not_a_soyuz_apollo_station")
        if ("name: core-manual" not in core or "origin: Soyuz-Apollo Framework" not in core or
                "# Soyuz-Apollo installation" not in rules or
                any(not re.search(rf"(?m)^- B{i}\.", rules) for i in range(2, 10))):
            raise ValueError("not_a_soyuz_apollo_station")
        return stamp
    except (OSError, UnicodeError) as err:
        raise ValueError("not_a_soyuz_apollo_station") from err

STATION_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)


def station_slug(owner_name):
    if not isinstance(owner_name, str):
        raise ValueError("invalid_station_name")
    if owner_name.startswith("S-A-C-"):
        base = owner_name[len("S-A-C-"):]
    elif owner_name.startswith("S-A-"):
        base = owner_name[len("S-A-"):]
    else:
        base = owner_name
    if len(base) > 60 or not STATION_SLUG.fullmatch(base):
        raise ValueError("invalid_station_name_use_ascii_kebab_case")
    return base


def environment_name(kind, owner_station_name):
    return {"new": "S-A-", "clone": "S-A-C-"}[kind] + station_slug(owner_station_name)


def named_source(root, owner_station_name=None):
    known = station_slug(root.name) if root.name.startswith(("S-A-", "S-A-C-")) else None
    explicit = station_slug(owner_station_name) if owner_station_name is not None else None
    if known is not None and explicit is not None and known != explicit:
        raise ValueError("station_name_conflict")
    if known is None and explicit is None:
        raise ValueError("owner_station_name_required")
    return environment_name("new", known or explicit)

def destination_name(origin, kind, clone_number=None):
    base = station_slug(origin)
    if kind == "original" and clone_number is None:
        return "S-A-" + base
    if kind == "clone" and type(clone_number) is int and 1 <= clone_number <= 999999:
        return f"S-A-C-{base}-{clone_number}"
    raise ValueError("explicit_clone_number_required_or_invalid")


def reception_role(origin, label):
    base = station_slug(origin)
    if label == "S-A-" + base:
        return "original", None
    match = re.fullmatch(r"S-A-C-" + re.escape(base) + r"-([1-9][0-9]{0,5})", label)
    if match:
        return "clone", int(match.group(1))
    raise ValueError("invalid_target_root_for_origin")
