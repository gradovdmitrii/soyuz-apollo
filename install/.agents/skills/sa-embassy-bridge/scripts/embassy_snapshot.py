"""
---
name: embassy-snapshot-cli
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

import argparse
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

from embassy_bridge import SECRET_PATTERNS, check_sa_fingerprint_files

FORMAT = "sa-embassy-snapshot/1"
HDR = "MANIFEST.json"
LIMIT = 2 * 1024**3
MAX_ROWS = 50_000
DIRECTIONS = ("local-to-cloud", "cloud-to-local")
EXCLUSIONS = (".agents/config/instance.toml", ".claude", ".codex", "port/inbox", "port/outbox", "port/large-files")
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
        if not (rel.startswith(("projects/", "system-projects/")) and len(rel.split("/")) >= 2):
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


def pack(station, snapshot, out):
    out = guarded(out)
    if out == station or station in out.parents:
        raise Refusal("bundle_must_be_outside_station")
    created = False
    try:
        with out.open("xb") as dest:
            created = True
            with ZipFile(dest, "w", compression=ZIP_STORED) as z:
                z.writestr(HDR, as_bytes(snapshot))
                for row in snapshot["entries"]:
                    if row["type"] != "file":
                        continue
                    source = guarded(station / row["path"])
                    if entry_type(source) != "file":
                        raise Refusal("source_changed")
                    with source.open("rb") as f, z.open("files/" + row["path"], "w", force_zip64=True) as w:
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


def validate(z, direction):
    infos = z.infolist()
    if len(infos) > MAX_ROWS + 1 or len({i.filename for i in infos}) != len(infos):
        raise Refusal("archive_entry_set")
    if any(i.compress_type != ZIP_STORED or i.flag_bits & 1 or i.is_dir() for i in infos):
        raise Refusal("unsupported_archive_entry")
    if HDR not in z.namelist() or z.getinfo(HDR).file_size > 32*1024**2:
        raise Refusal("manifest_missing_or_large")
    m = json.loads(z.read(HDR))
    if m["format"] != FORMAT or m["direction"] != direction or m["excluded_by_policy"] != list(EXCLUSIONS):
        raise Refusal("format_direction_or_policy_mismatch")
    scope = m["scope"]
    if scope != ["."] and (not scope or any(not s.startswith(("projects/", "system-projects/")) for s in scope)):
        raise Refusal("invalid_scope")
    if scope != ["."] and list(choose(Path.cwd(), scope, check_disk=False)) != scope:
        raise Refusal("invalid_scope")
    rows = m["entries"]
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise Refusal("entry_limit")
    seen, required, dirs, total = set(), {HDR}, set(), 0
    mapped = {i.filename: i for i in infos}
    found = set()
    for row in sorted(rows, key=lambda r: r["path"]):
        rel = row["path"]
        key = portable(rel)
        if key in seen or excluded(rel) or banned(rel):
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
            member = "files/" + rel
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
    if set(z.namelist()) != required or (scope != ["."] and not set(scope) <= found):
        raise Refusal("archive_entry_set")
    return sorted(rows, key=lambda r: r["path"])


def restore(bundle, staging, expected, direction):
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
                rows = validate(z, direction)
                parent = Path(tempfile.mkdtemp(prefix="snapshot-", dir=staging))
                incoming = parent / "pending"
                incoming.mkdir()
                for row in rows:
                    target = incoming / row["path"]
                    if row["type"] == "dir":
                        target.mkdir()
                    else:
                        with z.open("files/" + row["path"]) as src, target.open("xb") as dest:
                            digest(src, dest, row["size"], check_secrets=True)
                        with target.open("rb") as f:
                            result = digest(f, limit=row["size"])
                        if result != (row["size"], row["sha256"]):
                            raise Refusal("file_digest_mismatch")
            payload.seek(0)
            if digest(payload, limit=LIMIT+100*1024**2)[1] != expected:
                raise Refusal("bundle_changed")
        ready = parent / "verified"
        incoming.rename(ready)
        return ready, len(rows)
    except BaseException:
        if parent is not None:
            shutil.rmtree(parent)
        raise


def main(argv=None):
    p = argparse.ArgumentParser(description="Offline snapshots; authorization and transport are external.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "pack", "restore"):
        c = sub.add_parser(name)
        c.add_argument("--direction", required=True, choices=DIRECTIONS)
        if name in ("plan", "pack"):
            c.add_argument("--station", required=True, type=Path)
            scope = c.add_mutually_exclusive_group(required=True)
            scope.add_argument("--include", action="append", default=[])
            scope.add_argument("--whole-station", action="store_true")
        if name == "pack":
            c.add_argument("--out", required=True, type=Path)
            c.add_argument("--plan-sha256", required=True)
        if name == "restore":
            c.add_argument("--bundle", required=True, type=Path)
            c.add_argument("--sha256", required=True)
            c.add_argument("--staging", required=True, type=Path)
    a = p.parse_args(argv)
    try:
        if a.cmd == "restore":
            path, rows = restore(a.bundle, a.staging, a.sha256, a.direction)
            print(json.dumps({"status": "verified_in_staging", "path": str(path), "entries": rows}))
        else:
            station = guarded(a.station)
            valid, _ = check_sa_fingerprint_files(station)
            if not valid:
                raise Refusal("not_a_soyuz_apollo_station")
            manifest = plan(station, choose(station, a.include), a.direction)
            token = hashlib.sha256(as_bytes(manifest)).hexdigest()
            if a.cmd == "plan":
                print(json.dumps({"status": "planned", "plan_sha256": token, "manifest": manifest}))
            elif token != a.plan_sha256:
                raise Refusal("plan_changed")
            else:
                sha = pack(station, manifest, a.out)
                print(json.dumps({"status": "packed", "sha256": sha, "entries": len(manifest["entries"])}))
        return 0
    except Refusal as e:
        print(json.dumps({"status": str(e)}))
        return 1
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, BadZipFile) as e:
        print(json.dumps({"status": "invalid_input_or_io", "kind": type(e).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
