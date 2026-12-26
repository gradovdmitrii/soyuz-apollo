"""
---
name: sa-cloud-clone-parcel-engine
description: Pack and verify portable Soyuz-Apollo snapshots in offline staging.
type: script
inputs: plan or pack against a Station, or restore a separately approved archive in staging
outputs: JSON status, inventory digest, bundle digest, or verified staging path
side_effects: pack creates one new archive; restore creates one isolated tree
destructive: false
requires_owner: true
version: 0.6.1-rc.3
origin: Soyuz-Apollo Framework | by Codex (packaging only) | 2026-12
---
Original engine by Dmitrii Gradov, Soyuz-Apollo Framework, 2026-12.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
from zipfile import BadZipFile, ZIP_STORED, ZipFile

sys.dont_write_bytecode = True

from station_contract import SECRET_PATTERNS

FORMAT = "sa-cloud-clone/4"
REGISTRY_PATH = ".sa-clone/registry.json"
HDR = ".sa-clone-manifest.json"
LIMIT = 2 * 1024**3
MAX_ROWS = 50_000
DIRECTIONS = ("local-to-cloud", "cloud-to-local", "cloud-to-cloud", "local-to-local")
CORE_PATHS = (".agents", "AGENTS.md", "LICENSE", "README.en.md", "README.md", ".ignore", "sa.py", "update.py")
EXCLUSIONS = (".agents/update-backup", ".claude", ".codex", ".gemini", "port/inbox", "port/outbox", "port/large-files")
RESERVED = {"con", "prn", "aux", "nul", *(f"{p}{i}" for p in ("com", "lpt") for i in "123456789¹²³")}


class Refusal(ValueError):
    pass


def guarded(path):
    if ".." in path.parts:
        raise Refusal("unsafe_path")
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        try:
            entry_type(part)
        except FileNotFoundError:
            continue
    return path.resolve()


def portable(rel):
    parts = rel.split("/")
    if any(
        not p or p in (".", "..") or p.endswith((" ", ".")) or
        p.split(".")[0].rstrip().casefold() in RESERVED or
        any(ord(c) < 32 or c in '<>:"\\|?*' for c in p)
        for p in parts
    ):
        raise Refusal("nonportable_path")
    return "/".join(unicodedata.normalize("NFC", p).casefold() for p in parts)


def banned(rel):
    for p in rel.lower().split("/"):
        if (p == ".env" or p.startswith(".env.") or p in {
            ".git-credentials", ".netrc", ".npmrc", ".pypirc", ".ssh", "id_rsa", "id_ed25519",
        } or p.endswith((".pem", ".key", ".pfx", ".p12"))):
            return True
    return False


def excluded(rel):
    folded = portable(rel)
    if folded.startswith(".agents/config/") and folded != ".agents/config/instance.example.toml":
        return True
    if folded.startswith(".sa-clone/") and folded != REGISTRY_PATH:
        return True
    parts = folded.split("/")
    if any(x in parts for x in ("__pycache__", ".pytest_cache", ".venv", ".claude", ".codex", ".gemini")):
        return True
    if ".git" in parts:
        subsequent = parts[parts.index(".git") + 1:]
        if subsequent and (subsequent[0] in {"config", "config.worktree", "hooks"} or subsequent[-1].endswith(".lock")):
            return True
    return any(folded == p or folded.startswith(p + "/") for p in EXCLUSIONS)


def entry_type(path):
    s = path.lstat()
    if getattr(s, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise Refusal("reparse_point")
    if stat.S_ISDIR(s.st_mode):
        return "dir"
    if stat.S_ISREG(s.st_mode) and s.st_nlink == 1:
        return "file"
    raise Refusal("unsupported_link_or_special_file")


def digest(stream, target=None, limit=LIMIT, check_secrets=False):
    h = hashlib.sha256()
    n = 0
    tail = b""
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        n += len(chunk)
        if n > limit:
            raise Refusal("size_limit")
        if check_secrets:
            text = (tail + chunk).decode("utf-8", errors="replace")
            if any(pattern.search(text) for _, pattern in SECRET_PATTERNS) or re.search(
                r"https?://[^\s/@:]+:[^\s/@]+@", text
            ):
                raise Refusal("potential_secret_content")
            tail = chunk[-1024:]
        h.update(chunk)
        if target is not None:
            target.write(chunk)
    return n, h.hexdigest()


def choose(station, picks, check_disk=True):
    if not picks:
        return (".",)
    out = sorted(picks, key=portable)
    seen = set()
    for rel in out:
        name = portable(rel)
        if name in seen or any(name.startswith(p + "/") for p in seen):
            raise Refusal("overlapping_scope")
        if rel not in (*CORE_PATHS, "projects", REGISTRY_PATH) and not (rel.startswith(("projects/", "system-projects/")) and len(rel.split("/")) >= 2):
            raise Refusal("scope_must_be_under_projects")
        if ".git" in name.split("/"):
            raise Refusal("select_project_not_git_internals")
        if excluded(rel) or banned(rel):
            raise Refusal("protected_scope")
        if check_disk:
            guarded(station / rel)
        seen.add(name)
    return tuple(out)


def scan(station, scope):
    rows = {}
    names = set()
    total = 0

    def add(rel, descend):
        nonlocal total
        key = portable(rel)
        if excluded(rel):
            return
        if banned(rel):
            raise Refusal("potential_secret_path")
        p = station / rel
        kind = entry_type(p)
        if rel in rows:
            if descend and kind == "dir":
                for child in sorted(p.iterdir()):
                    add(rel + "/" + child.name, True)
            return
        if key in names:
            raise Refusal("case_or_unicode_collision")
        names.add(key)
        if len(names) > MAX_ROWS:
            raise Refusal("entry_limit")
        if kind == "file":
            if p.name == ".git" or rel.lower().endswith("/.git/objects/info/alternates"):
                raise Refusal("nonstandalone_git_repository")
            with p.open("rb") as f:
                size, sha = digest(f, limit=LIMIT-total, check_secrets=True)
            total += size
            rows[rel] = {"path": rel, "type": kind, "size": size, "sha256": sha}
        else:
            rows[rel] = {"path": rel, "type": kind}
            if descend:
                for child in sorted(p.iterdir()):
                    add(rel + "/" + child.name, True)

    if scope == (".",):
        for child in sorted(station.iterdir()):
            add(child.name, True)
    else:
        for rel in scope:
            for parent in reversed(Path(rel).parents):
                if parent != Path("."):
                    add(parent.as_posix(), False)
            add(rel, True)
    return [rows[p] for p in sorted(rows)]


def plan(station, scope, direction):
    return {"format": FORMAT, "direction": direction, "scope": list(scope),
            "excluded_by_policy": list(EXCLUSIONS), "entries": scan(station, scope)}


def as_bytes(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def parcel_root(name):
    if not isinstance(name, str) or not re.fullmatch(r"S-A-(?:C-)?[a-z0-9]+(?:-[a-z0-9]+)*",name) or len(name)>85:
        raise Refusal("invalid_target_root")
    portable(name)
    return name

def read_manifest(z):
    candidates = [i for i in z.infolist() if i.filename.count("/") == 1 and i.filename.endswith("/"+HDR)]
    if not candidates or len(candidates)!=1 or candidates[0].file_size>32*1024**2:
        raise Refusal("manifest_missing_or_large")
    member = candidates[0].filename
    root = parcel_root(member.split("/",1)[0])
    m = json.loads(z.read(candidates[0]))
    if m.get("target_root") != root:
        raise Refusal("target_root_mismatch")
    return m, member

def pack(station, snapshot, out):
    root = parcel_root(snapshot["target_root"])
    if any(row["path"].casefold() == HDR for row in snapshot["entries"]):
        raise Refusal("reserved_manifest_path")
    out = guarded(out)
    if out == station or station in out.parents:
        raise Refusal("bundle_must_be_outside_station")
    created = False
    try:
        with out.open("xb") as dest:
            created = True
            with ZipFile(dest, "w", compression=ZIP_STORED) as z:
                z.writestr(root + "/" + HDR, as_bytes(snapshot))
                for row in snapshot["entries"]:
                    if row["type"] != "file":
                        continue
                    source = guarded(station / row["path"])
                    if entry_type(source) != "file":
                        raise Refusal("source_changed")
                    with source.open("rb") as f, z.open(root + "/" + row["path"], "w", force_zip64=True) as w:
                        result = digest(f, w, row["size"], check_secrets=True)
                    if result != (row["size"], row["sha256"]):
                        raise Refusal("source_changed")
                if scan(station, tuple(snapshot["scope"])) != snapshot["entries"]:
                    raise Refusal("source_changed")
        with out.open("rb") as f:
            return digest(f, limit=LIMIT + 100*1024**2)[1]
    except BaseException:
        if created:
            out.unlink(missing_ok=True)
        raise


def validate(z, direction, expected_modules, expected_station, expected_root):
    infos = z.infolist()
    if len(infos) > MAX_ROWS + 1 or len({i.filename for i in infos}) != len(infos):
        raise Refusal("archive_entry_set")
    if any(i.compress_type != ZIP_STORED or i.flag_bits & 1 or i.is_dir() for i in infos):
        raise Refusal("unsupported_archive_entry")
    m, manifest_member = read_manifest(z)
    root = m["target_root"]
    if root != expected_root:
        raise Refusal("target_root_mismatch")
    if m["format"] != FORMAT or m["direction"] != direction or m["excluded_by_policy"] != list(EXCLUSIONS):
        raise Refusal("format_direction_or_policy_mismatch")
    if m["source_station"] != expected_station:
        raise Refusal("source_station_mismatch")
    if m["modules"] != sorted(expected_modules):
        raise Refusal("module_mismatch")
    scope = m["scope"]
    if expected_modules == ["station"] and scope != ["."]:
        raise Refusal("station_scope_mismatch")
    if expected_modules != ["station"]:
        allowed = {*[x for x in expected_modules if x != "core"], *["system-projects/nevalyashka/memory/" + x for x in expected_modules if x != "core"]}
        if "core" in expected_modules:
            allowed.update(CORE_PATHS)
        allowed.add(REGISTRY_PATH)
        if "." in scope or any(x not in allowed for x in scope) or any(x not in scope and not any(x.startswith(y + "/") for y in scope) for x in expected_modules if x != "core"):
            raise Refusal("module_scope_mismatch")
    if scope != ["."] and not scope:
        raise Refusal("invalid_scope")
    if scope != ["."] and list(choose(Path.cwd(), scope, check_disk=False)) != scope:
        raise Refusal("invalid_scope")
    rows = m["entries"]
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise Refusal("entry_limit")
    seen, required, dirs, total = set(), {manifest_member}, set(), 0
    mapped = {i.filename: i for i in infos}
    found = set()
    for row in sorted(rows, key=lambda r: r["path"]):
        rel = row["path"]
        key = portable(rel)
        if key == HDR or key in seen or excluded(rel) or banned(rel):
            raise Refusal("invalid_manifest_path")
        if scope != ["."] and not any(rel == p or rel.startswith(p + "/") or
                (row["type"] == "dir" and p.startswith(rel + "/")) for p in scope):
            raise Refusal("outside_snapshot_scope")
        found.add(rel)
        seen.add(key)
        if "/" in rel and rel.rsplit("/", 1)[0] not in dirs:
            raise Refusal("undeclared_parent")
        if row["type"] == "dir":
            dirs.add(rel)
        elif row["type"] == "file":
            if rel.lower().split("/")[-1] == ".git" or rel.lower().endswith("/.git/objects/info/alternates"):
                raise Refusal("nonstandalone_git_repository")
            member = root + "/" + rel
            size = row["size"]
            if member not in mapped or type(size) is not int or size < 0 or mapped[member].file_size != size:
                raise Refusal("size_or_entry_mismatch")
            if not re.fullmatch("[0-9a-f]{64}", row["sha256"]):
                raise Refusal("bad_file_digest")
            total += size
            if total > LIMIT:
                raise Refusal("size_limit")
            required.add(member)
        else:
            raise Refusal("invalid_manifest_type")
    if ("station" in expected_modules or "core" in expected_modules) and not {"sa.py", "AGENTS.md", ".agents/AGENTS.md", ".agents/VERSION", ".agents/sa"} <= found:
        raise Refusal("station_core_incomplete")
    if REGISTRY_PATH not in found:
        raise Refusal("family_registry_required")
    if set(z.namelist()) != required or (scope != ["."] and not set(scope) <= found):
        raise Refusal("archive_entry_set")
    return sorted(rows, key=lambda r: r["path"])


def restore(bundle, staging, expected, direction, label, expected_modules, expected_station):
    bundle, staging = guarded(bundle), guarded(staging)
    if entry_type(bundle) != "file" or entry_type(staging) != "dir" or staging.name != "staging":
        raise Refusal("restore_requires_existing_staging_directory")
    if any((p / ".agents" / "VERSION").is_file() and (p / "sa.py").is_file()
           for p in (staging, *staging.parents)):
        raise Refusal("staging_must_be_outside_station")
    parent = None
    try:
        with bundle.open("rb") as payload:
            if not re.fullmatch("[0-9a-f]{64}", expected) or digest(payload, limit=LIMIT+100*1024**2)[1] != expected:
                raise Refusal("bundle_digest_mismatch")
            payload.seek(0)
            with ZipFile(payload) as z:
                rows = validate(z, direction, expected_modules, expected_station, label)
                parent = Path(tempfile.mkdtemp(prefix="snapshot-", dir=staging))
                incoming = parent / "pending"
                incoming.mkdir()
                for row in rows:
                    target = incoming / row["path"]
                    if row["type"] == "dir":
                        target.mkdir()
                    else:
                        with z.open(label + "/" + row["path"]) as src, target.open("xb") as dest:
                            digest(src, dest, row["size"], check_secrets=True)
                        with target.open("rb") as f:
                            result = digest(f, limit=row["size"])
                        if result != (row["size"], row["sha256"]):
                            raise Refusal("file_digest_mismatch")
            payload.seek(0)
            if digest(payload, limit=LIMIT+100*1024**2)[1] != expected:
                raise Refusal("bundle_changed")
        if label is not None:
            portable(label)
            if "/" in label:
                raise Refusal("invalid_environment_name")
        ready = parent / (label or "verified")
        incoming.rename(ready)
        return ready, len(rows)
    except BaseException:
        if parent is not None:
            shutil.rmtree(parent)
        raise


