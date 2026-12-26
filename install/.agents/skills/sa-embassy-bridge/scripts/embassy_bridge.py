"""
---
name: sa-embassy-bridge-cli
description: Deterministic 5-point Station verifier, multi-sphere read-only planner, create-only writer, staging-only queue restorer, bypass auditor, per-agent policy manager, plugin bundler, and hash-chained JSONL logger for [S-A] Embassy Bridge.
type: script
inputs: subcommands plan, preflight, deliver, queue-stage, queue-restore, verify-log, audit, policy-check, policy-set, pack-plugin with Station, Sphere, source, ticket, grant, queue, policy, and journal paths
outputs: English ASCII key-value status lines on stdout; exit 0 ok, 1 refused or check failed, 2 unexpected or usage error
side_effects: plan/preflight creates optional ticket and appends journal; deliver and queue-restore create new files only without overwriting existing files; audit and verify-log are read-only; policy-set updates gitignored instance.toml; pack-plugin creates a staging bundle
destructive: false
requires_owner: false
version: 0.6.0-cloud.2
origin: Soyuz-Apollo Framework | by Antigravity (Gemini 4 Carbon) | 2026-12
---
"""
from __future__ import annotations

import argparse
import codecs
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
from typing import Any
import uuid

GENESIS_HASH = "0" * 64
FILE_ATTR_REPARSE_POINT = 0x400
TEXT_SUFFIXES = frozenset({
    ".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".py", ".csv", ".toml",
})
MAX_PDF_BYTES = 20 * 1024 * 1024
FORBIDDEN_WRITE_FLAGS = ("--allow-write", "--force", "--overwrite")
FORBIDDEN_CLOUD_FLAGS = ("--cloud-provider-manifest", "--claim-cloud", "--force-cloud")
SECRET_FILENAME_RE = re.compile(
    r"^(?:\.env(?:\..+)?|.*\.(?:pem|key|p12|pfx)(?:\..+)?|id_(?:rsa|ed25519).*)$",
    re.IGNORECASE,
)
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE" + r" KEY-----")),
    ("github-pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("gitlab-pat", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("aws-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9]{24,}\b")),
)
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SEMVER_LINE_RE = re.compile(r"^\d+\.\d+\.\d+\b")
NO_TZ_STAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
POLICY_MODES = ("ask", "declined", "auto_embassy")


def ascii_safe(text: Any) -> str:
    return str(text).encode("ascii", "backslashreplace").decode("ascii")


def say(line: str) -> None:
    print(ascii_safe(line))


def now_stamp() -> str:
    """Return neutral YYYY-MM-DD HH:MM:SS without timezone offset or geographic hint."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def scrub_secrets(text: str) -> str:
    cleaned = text
    for label, pattern in SECRET_PATTERNS:
        cleaned = pattern.sub(f"<redacted:{label}>", cleaned)
    return cleaned


def has_reparse_or_symlink(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = os.lstat(path)
        attrs = int(getattr(st, "st_file_attributes", 0))
        return bool(attrs & FILE_ATTR_REPARSE_POINT)
    except OSError:
        return False


def path_chain_has_symlink(path: Path) -> bool:
    cur = path
    checked: list[Path] = []
    while True:
        checked.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for node in reversed(checked):
        if node.exists() and has_reparse_or_symlink(node):
            return True
    return False


def check_sa_fingerprint_files(folder: Path) -> tuple[bool, str]:
    """Verify the 4 local file/structure points of the 5-point Soyuz-Apollo Station fingerprint."""
    if not folder.exists() or not folder.is_dir():
        return False, "station directory does not exist"
    if has_reparse_or_symlink(folder):
        return False, "station root is a symlink or reparse point"

    # Point 1: Executable Station skeleton (sa.py + .agents/sa/ + projects/ or system-projects/)
    if not (folder / "sa.py").is_file() or not (folder / ".agents" / "sa").is_dir():
        return False, "missing sa.py or .agents/sa/ core package"
    if not ((folder / "projects").is_dir() or (folder / "system-projects").is_dir()):
        return False, "missing projects/ or system-projects/ contour directory"

    # Point 2: Version stamp (.agents/VERSION starting with semver)
    ver_file = folder / ".agents" / "VERSION"
    if not ver_file.is_file() or has_reparse_or_symlink(ver_file):
        return False, "missing .agents/VERSION"
    try:
        ver_lines = [ln.strip() for ln in ver_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, UnicodeDecodeError):
        return False, "unreadable .agents/VERSION"
    if not ver_lines or not SEMVER_LINE_RE.match(ver_lines[0]):
        return False, "invalid .agents/VERSION format"

    # Point 3: Core operating manual passport (.agents/AGENTS.md)
    manual_file = folder / ".agents" / "AGENTS.md"
    if not manual_file.is_file() or has_reparse_or_symlink(manual_file):
        return False, "missing .agents/AGENTS.md"
    try:
        manual_txt = manual_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False, "unreadable .agents/AGENTS.md"
    if "name: core-manual" not in manual_txt or "origin: Soyuz-Apollo Framework" not in manual_txt:
        return False, ".agents/AGENTS.md lacks core-manual / Soyuz-Apollo Framework passport"

    # Point 4: Root federal constitution (AGENTS.md with Soyuz-Apollo header and required B2..B9)
    root_agents = folder / "AGENTS.md"
    if not root_agents.is_file() or has_reparse_or_symlink(root_agents):
        return False, "missing root AGENTS.md"
    try:
        root_txt = root_agents.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False, "unreadable root AGENTS.md"
    if "# Soyuz-Apollo installation" not in root_txt and "GENERATED by s-a-satellite" not in root_txt:
        return False, "root AGENTS.md lacks Soyuz-Apollo installation marker"
    for b_idx in range(2, 10):
        if f"- B{b_idx}." not in root_txt:
            return False, f"root AGENTS.md lacks federal boundary B{b_idx}"

    return True, "ok"


def discover_topmost_sa_station(start: Path) -> Path | None:
    resolved = start.resolve()
    found: Path | None = None
    for folder in (resolved, *resolved.parents):
        ok, _ = check_sa_fingerprint_files(folder)
        if ok:
            found = folder
    return found


def resolve_station_root(
    *,
    sandbox_root: str | None = None,
    station_root: str | None = None,
    install_root: str | None = None,
    expected_root: str | None = None,
    config_path: str | None = None,
) -> tuple[Path | None, str, str | None]:
    """Resolve and authenticate the target Soyuz-Apollo Station using the 5-point fingerprint.

    Returns (resolved_root, error_status_code, error_reason).
    """
    is_sandbox = bool(sandbox_root)
    candidate_raw: str | None = sandbox_root or station_root or install_root

    if candidate_raw is None and config_path:
        cfg_file = Path(config_path)
        if cfg_file.is_file():
            try:
                cfg_obj = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(cfg_obj, dict) and cfg_obj.get("station_root"):
                    candidate_raw = str(cfg_obj["station_root"])
            except (OSError, ValueError):
                pass

    if candidate_raw is not None:
        cand = Path(candidate_raw)
        if not cand.exists() or not cand.is_dir():
            return None, "not_a_soyuz_apollo_station", "station directory does not exist"
        if has_reparse_or_symlink(cand):
            return None, "not_a_soyuz_apollo_station", "station root is a symlink or reparse point"
        resolved = cand.resolve()
        if install_root and expected_root:
            exp_resolved = Path(expected_root).resolve()
            if os.path.normcase(str(resolved)) != os.path.normcase(str(exp_resolved)):
                return None, "wrong_installation", "canonical install_root does not match expected_root"
    else:
        script_here = Path(__file__).resolve()
        auto_found = discover_topmost_sa_station(script_here.parent)
        if auto_found is None:
            return (
                None,
                "not_a_soyuz_apollo_station",
                "script is not inside a Soyuz-Apollo Station and no --station-root or --config was given",
            )
        resolved = auto_found

    ok, reason = check_sa_fingerprint_files(resolved)
    if not ok:
        return None, "not_a_soyuz_apollo_station", reason

    # Point 5: Topmost-ancestor supremacy (prevent operating inside a nested archive copy)
    topmost = discover_topmost_sa_station(resolved)
    if topmost is not None and topmost != resolved:
        rel_parts = [p.lower() for p in resolved.relative_to(topmost).parts]
        if "tmp" not in rel_parts:
            return (
                None,
                "not_a_soyuz_apollo_station",
                "station folder is nested inside an outer Soyuz-Apollo installation outside tmp/",
            )
        if not is_sandbox and not install_root:
            return (
                None,
                "not_a_soyuz_apollo_station",
                "nested tmp/ station copy requires --sandbox-root",
            )

    return resolved, "ok", None


def load_allowed_spheres(root: Path, config_path: str | None = None) -> tuple[list[str] | None, str | None]:
    spheres: list[str] = []

    toml_file = root / ".agents" / "config" / "instance.toml"
    if toml_file.is_file() and not has_reparse_or_symlink(toml_file):
        try:
            data = tomllib.loads(toml_file.read_text(encoding="utf-8"))
            emb = data.get("embassy")
            if isinstance(emb, dict) and "allowed_spheres" in emb:
                raw_list = emb["allowed_spheres"]
                if not isinstance(raw_list, list):
                    return None, "instance.toml [embassy].allowed_spheres must be a list"
                spheres = [str(x).strip() for x in raw_list]
        except (OSError, ValueError) as exc:
            return None, f"invalid instance.toml: {exc}"

    if config_path:
        cfile = Path(config_path)
        if not cfile.is_file() or has_reparse_or_symlink(cfile):
            return None, "config file is missing or unsafe"
        try:
            if cfile.suffix.lower() == ".toml":
                cdata = tomllib.loads(cfile.read_text(encoding="utf-8"))
                raw_cfg = cdata.get("embassy", {}).get("allowed_spheres")
            else:
                cdata = json.loads(cfile.read_text(encoding="utf-8"))
                raw_cfg = cdata.get("allowed_spheres") if isinstance(cdata, dict) else None
            if raw_cfg is not None:
                if not isinstance(raw_cfg, list):
                    return None, "config allowed_spheres must be a list"
                spheres = [str(x).strip() for x in raw_cfg]
        except (OSError, ValueError) as exc:
            return None, f"invalid config file: {exc}"

    cleaned: list[str] = []
    for sp in spheres:
        if not SLUG_RE.match(sp):
            return None, f"invalid sphere name '{sp}' in allowed_spheres"
        if sp not in cleaned:
            cleaned.append(sp)
    return cleaned, None


def read_rules_snapshot(
    root: Path,
    sphere: str,
    allowed_spheres: list[str],
) -> tuple[dict[str, Any] | None, str, str | None]:
    if not SLUG_RE.match(sphere) or sphere not in allowed_spheres:
        return (
            None,
            "sphere_not_allowed",
            f"sphere '{sphere}' is not in allowed_spheres ({', '.join(allowed_spheres)})",
        )
    rel_paths = (
        "AGENTS.md",
        ".agents/VERSION",
        ".agents/AGENTS.md",
        f"projects/{sphere}/AGENTS.md",
    )
    digests: dict[str, str] = {}
    version_str = "unknown"
    for rel in rel_paths:
        fpath = root / rel
        if not fpath.is_file() or has_reparse_or_symlink(fpath):
            return None, "missing_rules", f"missing or unsafe rule file: {rel}"
        raw = fpath.read_bytes()
        digests[rel] = sha256_bytes(raw)
        if rel == ".agents/VERSION":
            lines = raw.decode("utf-8", errors="replace").splitlines()
            if lines:
                version_str = lines[0].split("(", 1)[0].strip() or "unknown"
    joined = "\n".join(f"{rel}\t{digests[rel]}" for rel in rel_paths) + "\n"
    return (
        {
            "rules_version": version_str,
            "rules_files": digests,
            "rules_sha256": sha256_bytes(joined.encode("utf-8")),
        },
        "ok",
        None,
    )


def validate_target_syntax(sphere: str, target_rel: str) -> tuple[str | None, str | None]:
    if not SLUG_RE.match(sphere):
        return None, f"invalid sphere slug '{sphere}'"
    raw = target_rel.strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None, "target_rel must be a relative POSIX path without drive or root prefix"
    parts = [p for p in raw.split("/") if p != ""]
    if len(parts) != 4:
        return None, f"target_rel must be projects/{sphere}/artifacts/<filename>"
    if parts[0] != "projects" or parts[1] != sphere or parts[2] != "artifacts":
        return None, f"target_rel must lie directly under projects/{sphere}/artifacts/"
    fname = parts[3]
    if fname in (".", "..") or not SAFE_NAME_RE.match(fname):
        return None, "invalid artifact filename"
    if fname.casefold() == "embassy-journal.jsonl":
        return None, "reserved artifact journal filename"
    if SECRET_FILENAME_RE.match(fname):
        return None, "secret-like filename is forbidden (B3)"
    return "/".join(parts), None


def validate_target_on_disk(root: Path, sphere: str, target_rel: str) -> tuple[Path | None, str | None, str | None]:
    norm_rel, err = validate_target_syntax(sphere, target_rel)
    if err or norm_rel is None:
        return None, None, err
    cur = root
    for part in norm_rel.split("/")[:-1]:
        cur = cur / part
        if cur.exists() and has_reparse_or_symlink(cur):
            return None, norm_rel, f"symlink or reparse point in path segment: {part}"
    allowed_dir = (root / "projects" / sphere / "artifacts").resolve()
    root_resolved = root.resolve()
    if not allowed_dir.is_relative_to(root_resolved):
        return None, norm_rel, "artifacts directory escapes Station root"
    target_path = cur / norm_rel.split("/")[-1]
    if target_path.exists() and has_reparse_or_symlink(target_path):
        return None, norm_rel, "target file is a symlink or reparse point"
    if target_path.exists() and target_path.is_dir():
        return None, norm_rel, "target path is an existing directory"
    parent_resolved = target_path.parent.resolve()
    if parent_resolved != allowed_dir:
        return None, norm_rel, "resolved target parent differs from Sphere artifacts folder"
    return target_path, norm_rel, None


def is_safe_staging_destination(target_path: Path) -> tuple[bool, str | None]:
    """Ensure queue-restore or pack-plugin output lies in tmp/ or staging/ and never inside live Station contours."""
    abs_target = (target_path if target_path.is_absolute() else (Path.cwd() / target_path)).resolve()
    for anc in (abs_target, *abs_target.parents):
        has_markers = (anc / "AGENTS.md").is_file() and (anc / ".agents" / "VERSION").is_file()
        ok_fp, _ = check_sa_fingerprint_files(anc)
        if has_markers or ok_fp:
            if anc == abs_target:
                return False, "destination cannot be a Station root"
            rel_parts = [p.lower() for p in abs_target.relative_to(anc).parts]
            if "tmp" not in rel_parts and "staging" not in rel_parts:
                return (
                    False,
                    "destination lies inside a Soyuz-Apollo Station outside tmp/ or staging/; "
                    "restore to staging first, then run plan and deliver",
                )
    lowered_parts = {p.lower() for p in abs_target.parts}
    sys_tmp = Path(tempfile.gettempdir()).resolve()
    if not (lowered_parts & {"tmp", "temp", "staging"} or abs_target.is_relative_to(sys_tmp)):
        return False, "destination must lie inside a tmp/, temp/, or staging/ directory"
    return True, None


def validate_payload(source_path: Path, target_rel: str) -> tuple[bytes | None, str | None, str | None]:
    if not source_path.is_file() or has_reparse_or_symlink(source_path):
        return None, "source_missing", "source file is missing or unsafe"
    if SECRET_FILENAME_RE.match(source_path.name):
        return None, "secret_detected", "source filename matches secret pattern (B3)"
    source_suffix = source_path.suffix.lower()
    target_suffix = Path(target_rel).suffix.lower()
    if source_suffix == ".pdf" or target_suffix == ".pdf":
        if source_suffix != ".pdf" or target_suffix != ".pdf":
            return None, "unsupported_payload_type", "PDF requires a .pdf source and destination"
        with source_path.open("rb") as stream:
            data = stream.read(MAX_PDF_BYTES + 1)
        if len(data) > MAX_PDF_BYTES:
            return None, "pdf_too_large", "PDF exceeds the 20 MiB delivery limit"
        if not re.match(rb"%PDF-[12]\.[0-9](?:\r\n|\r|\n)", data) or not data.rstrip(b" \t\r\n\f").endswith(b"%%EOF"):
            return None, "invalid_pdf_format", "missing PDF header or end marker"
        return data, None, None
    if source_suffix not in TEXT_SUFFIXES or target_suffix not in TEXT_SUFFIXES:
        return None, "unsupported_payload_type", "only supported text types and .pdf can be delivered"
    data = source_path.read_bytes()
    if data.startswith(codecs.BOM_UTF8):
        return None, "encoding_violation", "UTF-8 BOM is forbidden (B8/S10)"
    if source_path.suffix.lower() in TEXT_SUFFIXES:
        if b"\r\n" in data:
            return None, "encoding_violation", "CRLF line endings are forbidden; use LF (S10)"
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return None, "encoding_violation", "invalid UTF-8 byte sequence (B8/S10)"
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                return None, "secret_detected", f"payload matched secret pattern ({label}) (B3)"
    return data, None, None


def _atomic_create_no_overwrite(src: Path, dst: Path) -> None:
    """Atomically place src at dst ONLY if dst does not exist. Raises FileExistsError if dst exists."""
    if os.name == "nt":
        os.rename(src, dst)
    else:
        os.link(src, dst)
        os.unlink(src)


def _create_or_verify_bytes(dst: Path, data: bytes) -> tuple[str, str | None, str | None]:
    src_sha = sha256_bytes(data)
    src_size = len(data)
    abs_dst = dst if dst.is_absolute() else (Path.cwd() / dst)
    if path_chain_has_symlink(abs_dst):
        return "path_violation", None, "destination or ancestor is a symlink or reparse point"
    if abs_dst.exists():
        if abs_dst.is_dir():
            return "path_violation", None, "destination path is an existing directory"
        try:
            existing = abs_dst.read_bytes()
        except PermissionError:
            return "access_denied", None, "OS PermissionError reading existing destination; never retried"
        existing_sha = sha256_bytes(existing)
        if existing_sha == src_sha and len(existing) == src_size:
            return "idempotent_already_present", existing_sha, None
        return (
            "version_conflict",
            existing_sha,
            "existing file has different bytes; create-only policy never overwrites",
        )

    tmp_path: Path | None = None
    try:
        abs_dst.parent.mkdir(parents=True, exist_ok=True)
        if path_chain_has_symlink(abs_dst.parent):
            return "path_violation", None, "destination parent directory is a symlink or reparse point"
        fd, tmp_name = tempfile.mkstemp(dir=abs_dst.parent, prefix=".embassy-", suffix=".tmp")
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        _atomic_create_no_overwrite(tmp_path, abs_dst)
    except PermissionError:
        return (
            "access_denied",
            None,
            "OS PermissionError during create-only write; never retried or bypassed",
        )
    except FileExistsError:
        try:
            race_bytes = abs_dst.read_bytes()
        except PermissionError:
            return "access_denied", None, "OS PermissionError reading race destination"
        race_sha = sha256_bytes(race_bytes)
        if race_sha == src_sha and len(race_bytes) == src_size:
            return "idempotent_already_present", race_sha, None
        return (
            "version_conflict",
            race_sha,
            "destination file with different bytes appeared during write race; preserved untouched",
        )
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    if has_reparse_or_symlink(abs_dst) or not abs_dst.is_file():
        return "error", None, "destination missing or unsafe on independent read-back"
    rb_bytes = abs_dst.read_bytes()
    rb_sha = sha256_bytes(rb_bytes)
    if len(rb_bytes) != src_size or rb_sha != src_sha:
        return "error", rb_sha, "independent read-back SHA-256 or byte size mismatch"
    return "created_and_verified", rb_sha, None


def _canonical_record_json(record_without_hash: dict[str, Any]) -> str:
    return json.dumps(record_without_hash, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _write_journal_line(journal_path: Path, line: str) -> None:
    journal_path.parent.mkdir(parents=True, exist_ok=True)
    with journal_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def append_journal(journal_path: Path | None, fields: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Append one hash-chained JSONL entry; returns (record_or_none, journal_ok).

    Survives PermissionError / OSError on read-only filesystems without crashing or claiming journal write.
    """
    if journal_path is None:
        return None, True
    if fields.get("saved_in_cloud") is True or fields.get("cloud_verified") is True or fields.get("status") == "saved_in_cloud":
        raise ValueError("local stdlib package cannot emit positive saved_in_cloud records")

    try:
        if path_chain_has_symlink(journal_path):
            return None, False
        seq = 1
        prev_hash = GENESIS_HASH
        if journal_path.is_file():
            lines = [ln for ln in journal_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines:
                last = json.loads(lines[-1])
                seq = int(last["seq"]) + 1
                prev_hash = str(last["entry_hash"])

        clean_reason = scrub_secrets(str(fields["stop_reason"])) if fields.get("stop_reason") else None
        base: dict[str, Any] = {
            "seq": seq,
            "ts": now_stamp(),
            "prev_hash": prev_hash,
            "operation_id": str(fields.get("operation_id") or uuid.uuid4()),
            "artifact_id": str(fields.get("artifact_id") or "unknown"),
            "artifact_version": str(fields.get("artifact_version") or "unknown"),
            "agent": str(fields.get("agent") or "dot/unknown"),
            "environment": str(fields.get("environment") or "windows-local"),
            "target_rel": str(fields.get("target_rel") or ""),
            "source_sha256": fields.get("source_sha256"),
            "source_size": fields.get("source_size"),
            "rules_version": str(fields.get("rules_version") or "unknown"),
            "rules_sha256": fields.get("rules_sha256"),
            "permission_state": scrub_secrets(str(fields.get("permission_state") or "none")),
            "status": str(fields["status"]),
            "outcome": str(fields.get("outcome") or "halted"),
            "attempts": int(fields.get("attempts", 1)),
            "readback_verified": bool(fields.get("readback_verified", False)),
            "readback_sha256": fields.get("readback_sha256"),
            "disk_sha256": fields.get("disk_sha256"),
            "saved_in_cloud": False,
            "cloud_verified": False,
            "delivery_status": str(fields.get("delivery_status") or "not_delivered_to_sphere"),
            "commit_status": str(fields.get("commit_status") or "not_committed"),
            "stop_reason": clean_reason,
            "next_step": str(fields.get("next_step") or "inspect_status"),
        }
        entry_hash = sha256_bytes(_canonical_record_json(base).encode("utf-8"))
        record = {**base, "entry_hash": entry_hash}
        line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        _write_journal_line(journal_path, line)
        return record, True
    except (OSError, ValueError, KeyError, TypeError):
        return None, False


def cmd_plan(args: argparse.Namespace) -> int:
    journal = Path(args.journal) if args.journal else None
    root, root_code, root_err = resolve_station_root(
        sandbox_root=getattr(args, "sandbox_root", None),
        station_root=getattr(args, "station_root", None),
        install_root=getattr(args, "install_root", None),
        expected_root=getattr(args, "expected_root", None),
        config_path=getattr(args, "config", None),
    )
    if root is None:
        _, j_ok = append_journal(journal, {
            "agent": args.agent,
            "environment": args.environment,
            "target_rel": args.target_rel,
            "status": root_code,
            "stop_reason": root_err,
            "next_step": "verify_authentic_soyuz_apollo_station",
        })
        say(f"STATUS: {root_code}")
        if journal is not None:
            say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
        say(f"REASON: {root_err}")
        return 1

    allowed_spheres, cfg_err = load_allowed_spheres(root, getattr(args, "config", None))
    if allowed_spheres is None:
        _, j_ok = append_journal(journal, {
            "agent": args.agent,
            "environment": args.environment,
            "target_rel": args.target_rel,
            "status": "sphere_not_allowed",
            "stop_reason": cfg_err,
            "next_step": "check_embassy_sphere_config",
        })
        say("STATUS: sphere_not_allowed")
        if journal is not None:
            say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
        say(f"REASON: {cfg_err}")
        return 1

    rules, rules_code, rules_err = read_rules_snapshot(root, args.sphere, allowed_spheres)
    if rules is None:
        _, j_ok = append_journal(journal, {
            "agent": args.agent,
            "environment": args.environment,
            "target_rel": args.target_rel,
            "status": rules_code,
            "stop_reason": rules_err,
            "next_step": "check_sphere_allowlist_and_rules",
        })
        say(f"STATUS: {rules_code}")
        if journal is not None:
            say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
        say(f"REASON: {rules_err}")
        return 1

    target_path, norm_rel, path_err = validate_target_on_disk(root, args.sphere, args.target_rel)
    if target_path is None or norm_rel is None:
        _, j_ok = append_journal(journal, {
            "agent": args.agent,
            "environment": args.environment,
            "target_rel": args.target_rel,
            "rules_version": rules["rules_version"],
            "rules_sha256": rules["rules_sha256"],
            "status": "path_violation",
            "stop_reason": path_err,
            "next_step": "use_allowed_sphere_artifacts_path",
        })
        say("STATUS: path_violation")
        if journal is not None:
            say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
        say(f"REASON: {path_err}")
        return 1

    payload, pay_code, pay_err = validate_payload(Path(args.source), norm_rel)
    if payload is None:
        _, j_ok = append_journal(journal, {
            "agent": args.agent,
            "environment": args.environment,
            "artifact_id": Path(norm_rel).name,
            "target_rel": norm_rel,
            "rules_version": rules["rules_version"],
            "rules_sha256": rules["rules_sha256"],
            "status": pay_code or "encoding_violation",
            "stop_reason": pay_err,
            "next_step": "fix_payload_encoding_or_remove_secrets",
        })
        say(f"STATUS: {pay_code}")
        if journal is not None:
            say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
        say(f"REASON: {pay_err}")
        return 1

    src_sha = sha256_bytes(payload)
    src_size = len(payload)
    disk_state = "absent"
    disk_sha: str | None = None
    if target_path.is_file():
        existing = target_path.read_bytes()
        disk_sha = sha256_bytes(existing)
        disk_state = "same_bytes" if (disk_sha == src_sha and len(existing) == src_size) else "different_bytes"

    ticket = {
        "schema": 1,
        "sphere": args.sphere,
        "target_rel": norm_rel,
        "source_sha256": src_sha,
        "source_size": src_size,
        "rules_version": rules["rules_version"],
        "rules_sha256": rules["rules_sha256"],
        "rules_files": rules["rules_files"],
        "disk_state_at_preflight": disk_state,
    }
    if args.ticket_out:
        ticket_bytes = (json.dumps(ticket, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        t_out, _, t_err = _create_or_verify_bytes(Path(args.ticket_out), ticket_bytes)
        if t_out not in ("created_and_verified", "idempotent_already_present"):
            say(f"STATUS: {t_out}")
            say(f"REASON: ticket_out write refused: {t_err}")
            return 1

    _, j_ok = append_journal(journal, {
        "agent": args.agent,
        "environment": args.environment,
        "artifact_id": Path(norm_rel).name,
        "artifact_version": src_sha[:12],
        "target_rel": norm_rel,
        "source_sha256": src_sha,
        "source_size": src_size,
        "rules_version": rules["rules_version"],
        "rules_sha256": rules["rules_sha256"],
        "permission_state": "read_checked",
        "status": "rules_checked",
        "outcome": "preflight_ok",
        "disk_sha256": disk_sha,
        "next_step": "obtain_bound_write_grant_before_deliver",
    })
    say("STATUS: rules_checked")
    say(f"SPHERE: {args.sphere}")
    say(f"DISK_STATE: {disk_state}")
    say(f"RULES_SHA256: {rules['rules_sha256']}")
    say(f"SOURCE_SHA256: {src_sha}")
    say("TIMESTAMP_FORMAT: YYYY-MM-DD HH:MM:SS (no-tz-no-geo)")
    if journal is not None:
        say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
    return 0


def _halt_deliver(
    journal: Path | None,
    base_meta: dict[str, Any],
    status: str,
    reason: str,
    next_step: str,
    disk_sha: str | None = None,
) -> int:
    _, j_ok = append_journal(journal, {
        **base_meta,
        "status": status,
        "outcome": "halted",
        "attempts": 1,
        "readback_verified": False,
        "disk_sha256": disk_sha,
        "delivery_status": "not_delivered_to_sphere",
        "commit_status": "not_committed",
        "stop_reason": reason,
        "next_step": next_step,
    })
    say(f"STATUS: {status}")
    say("OUTCOME: halted")
    say("ATTEMPTS: 1")
    say("WROTE_DISK: false")
    say("READBACK_VERIFIED: false")
    if journal is not None:
        say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
    say(f"REASON: {reason}")
    return 1


def cmd_deliver(args: argparse.Namespace) -> int:
    journal = Path(args.journal) if args.journal else None
    base_meta: dict[str, Any] = {
        "agent": args.agent,
        "environment": args.environment,
        "target_rel": args.target_rel,
        "permission_state": "unverified",
    }

    root, root_code, root_err = resolve_station_root(
        sandbox_root=getattr(args, "sandbox_root", None),
        station_root=getattr(args, "station_root", None),
        install_root=getattr(args, "install_root", None),
        expected_root=getattr(args, "expected_root", None),
        config_path=getattr(args, "config", None),
    )
    if root is None:
        return _halt_deliver(journal, base_meta, root_code, root_err or "invalid station", "verify_station_root")

    allowed_spheres, cfg_err = load_allowed_spheres(root, getattr(args, "config", None))
    if allowed_spheres is None:
        return _halt_deliver(journal, base_meta, "sphere_not_allowed", cfg_err or "bad config", "check_sphere_config")

    rules, rules_code, rules_err = read_rules_snapshot(root, args.sphere, allowed_spheres)
    if rules is None:
        return _halt_deliver(journal, base_meta, rules_code, rules_err or "missing rules", "check_rules")

    base_meta["rules_version"] = rules["rules_version"]
    base_meta["rules_sha256"] = rules["rules_sha256"]

    target_path, norm_rel, path_err = validate_target_on_disk(root, args.sphere, args.target_rel)
    if target_path is None or norm_rel is None:
        return _halt_deliver(journal, base_meta, "path_violation", path_err or "bad target path", "fix_target_path")

    base_meta["target_rel"] = norm_rel
    base_meta["artifact_id"] = Path(norm_rel).name

    payload, pay_code, pay_err = validate_payload(Path(args.source), norm_rel)
    if payload is None:
        return _halt_deliver(journal, base_meta, pay_code or "encoding_violation", pay_err or "bad payload", "fix_payload")

    src_sha = sha256_bytes(payload)
    src_size = len(payload)
    base_meta["artifact_version"] = src_sha[:12]
    base_meta["source_sha256"] = src_sha
    base_meta["source_size"] = src_size

    ticket_arg = args.plan_ticket or args.preflight_ticket
    if not ticket_arg or not Path(ticket_arg).is_file():
        return _halt_deliver(journal, base_meta, "missing_preflight", "plan/preflight ticket is required", "run_plan_first")
    try:
        ticket = json.loads(Path(ticket_arg).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _halt_deliver(journal, base_meta, "missing_preflight", f"invalid plan ticket: {exc}", "run_plan_first")

    if (
        ticket.get("sphere") != args.sphere
        or ticket.get("target_rel") != norm_rel
        or ticket.get("source_sha256") != src_sha
        or ticket.get("source_size") != src_size
    ):
        return _halt_deliver(
            journal, base_meta, "preflight_mismatch", "plan ticket does not match target or payload", "rerun_plan"
        )

    if ticket.get("rules_sha256") != rules["rules_sha256"]:
        return _halt_deliver(
            journal,
            base_meta,
            "rules_changed",
            f"rules SHA-256 changed after plan ({ticket.get('rules_sha256')} -> {rules['rules_sha256']})",
            "re_read_updated_rules_and_rerun_plan",
        )

    if not args.auth_grant or not Path(args.auth_grant).is_file():
        base_meta["permission_state"] = "missing_grant"
        return _halt_deliver(journal, base_meta, "awaiting_permission", "bound auth grant file is missing", "request_owner_grant")
    try:
        grant = json.loads(Path(args.auth_grant).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        base_meta["permission_state"] = "invalid_grant"
        return _halt_deliver(journal, base_meta, "awaiting_permission", f"invalid auth grant JSON: {exc}", "request_owner_grant")

    access_mode = str(grant.get("access_mode") or "").strip()
    base_meta["permission_state"] = access_mode or "unspecified"
    if access_mode in ("read_only", "denied"):
        return _halt_deliver(
            journal,
            base_meta,
            "access_denied",
            f"write permission is '{access_mode}'; never retry or bypass",
            "report_access_blocker_to_owner",
        )
    if access_mode != "write_granted" or not str(grant.get("owner_quote") or "").strip():
        return _halt_deliver(
            journal,
            base_meta,
            "awaiting_permission",
            "auth grant lacks write_granted mode or non-empty owner_quote",
            "request_explicit_owner_write_permission",
        )
    if (
        grant.get("approved_sphere") != args.sphere
        or grant.get("approved_target_rel") != norm_rel
        or grant.get("approved_source_sha256") != src_sha
    ):
        return _halt_deliver(
            journal,
            base_meta,
            "awaiting_permission",
            "auth grant scope does not match sphere, target_rel, or source_sha256",
            "request_grant_for_exact_artifact",
        )
    if grant.get("approved_rules_sha256") != rules["rules_sha256"]:
        return _halt_deliver(
            journal,
            base_meta,
            "rules_changed",
            "live rules SHA-256 differs from approved_rules_sha256 in auth grant",
            "re_read_rules_and_reauthorize",
        )

    # Re-verify live rules right before touching disk (TOCTOU guard)
    live_rules, _, live_err = read_rules_snapshot(root, args.sphere, allowed_spheres)
    if live_rules is None or live_rules["rules_sha256"] != rules["rules_sha256"]:
        return _halt_deliver(
            journal, base_meta, "rules_changed", live_err or "rules changed right before write", "re_read_rules"
        )

    outcome_code, disk_sha, write_err = _create_or_verify_bytes(target_path, payload)
    if outcome_code not in ("created_and_verified", "idempotent_already_present"):
        next_map = {
            "version_conflict": "preserve_owner_file_and_ask_owner",
            "access_denied": "report_os_permission_blocker",
            "path_violation": "inspect_sphere_paths",
        }
        return _halt_deliver(
            journal,
            base_meta,
            outcome_code,
            write_err or "delivery halted",
            next_map.get(outcome_code, "inspect_disk"),
            disk_sha=disk_sha,
        )

    if journal is None:
        journal = target_path.parent / "embassy-journal.jsonl"
    wrote_disk = outcome_code == "created_and_verified"
    final_outcome = "delivered_and_verified" if wrote_disk else "idempotent_already_present"
    _, j_ok = append_journal(journal, {
        **base_meta,
        "status": "verified_on_disk",
        "outcome": final_outcome,
        "attempts": 1,
        "readback_verified": True,
        "readback_sha256": disk_sha,
        "disk_sha256": disk_sha,
        "delivery_status": "verified_on_disk",
        "commit_status": "not_committed",
        "next_step": "await_owner_commit_decision_or_done",
    })
    say("STATUS: verified_on_disk" if j_ok else "STATUS: verified_on_disk_audit_incomplete")
    say(f"OUTCOME: {final_outcome}")
    say("ATTEMPTS: 1")
    say(f"WROTE_DISK: {'true' if wrote_disk else 'false'}")
    say("READBACK_VERIFIED: true")
    say(f"JOURNAL_WRITTEN: {'true' if j_ok else 'false'}")
    say("COMMIT_STATUS: not_committed")
    return 0 if j_ok else 1


def cmd_queue_stage(args: argparse.Namespace) -> int:
    journal = Path(args.journal) if args.journal else None
    norm_rel, path_err = validate_target_syntax(args.sphere, args.target_rel)
    if norm_rel is None:
        say("STATUS: path_violation")
        say(f"REASON: {path_err}")
        return 1

    payload, pay_code, pay_err = validate_payload(Path(args.source), norm_rel)
    if payload is None:
        say(f"STATUS: {pay_code}")
        say(f"REASON: {pay_err}")
        return 1

    src_sha = sha256_bytes(payload)
    src_size = len(payload)
    if args.backend != "simulation":
        append_journal(journal, {
            "agent": args.agent,
            "environment": "cloud-adapter",
            "artifact_id": Path(norm_rel).name,
            "artifact_version": src_sha[:12],
            "target_rel": norm_rel,
            "source_sha256": src_sha,
            "source_size": src_size,
            "permission_state": "cloud_unavailable",
            "status": "cloud_adapter_unavailable",
            "outcome": "halted",
            "delivery_status": "not_delivered_to_sphere",
            "stop_reason": (
                "no live cloud storage adapter is implemented or connected in this stdlib package; "
                "local storage, config files, or session-id strings never grant saved_in_cloud"
            ),
            "next_step": "leave_live_cloud_queue_open_unverified_or_use_simulation",
        })
        say("STATUS: cloud_adapter_unavailable")
        say("SAVED_IN_CLOUD: false")
        say("CLOUD_VERIFIED: false")
        say("DELIVERY_STATUS: not_delivered_to_sphere")
        say("REFUSED: live cloud adapter is unavailable and unverified; local storage never receives saved_in_cloud")
        return 1

    item_id = args.item_id or uuid.uuid4().hex[:12]
    if not SAFE_NAME_RE.match(item_id):
        say("STATUS: error")
        say("REASON: invalid item_id")
        return 1

    qdir = Path(args.queue_dir)
    payload_file = qdir / f"{item_id}.payload"
    meta_file = qdir / f"{item_id}.json"
    if payload_file.exists() or meta_file.exists():
        say("STATUS: version_conflict")
        say("WROTE_DISK: false")
        say("REASON: queue item_id already exists; create-only queue never overwrites")
        return 1

    p_out, _, p_err = _create_or_verify_bytes(payload_file, payload)
    if p_out != "created_and_verified":
        say(f"STATUS: {p_out}")
        say("WROTE_DISK: false")
        say(f"REASON: {p_err}")
        return 1

    meta = {
        "schema": 1,
        "item_id": item_id,
        "backend": "simulation",
        "created_at": now_stamp(),
        "enqueue_session_id": args.session_id,
        "sphere": args.sphere,
        "target_rel": norm_rel,
        "source_sha256": src_sha,
        "source_size": src_size,
        "status": "queued_simulation",
        "saved_in_cloud": False,
        "cloud_verified": False,
        "delivery_status": "not_delivered_to_sphere",
    }
    meta_bytes = (json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    m_out, _, m_err = _create_or_verify_bytes(meta_file, meta_bytes)
    if m_out != "created_and_verified":
        say(f"STATUS: {m_out}")
        say("WROTE_DISK: false")
        say(f"REASON: {m_err}")
        return 1

    append_journal(journal, {
        "agent": args.agent,
        "environment": "simulation",
        "artifact_id": Path(norm_rel).name,
        "artifact_version": src_sha[:12],
        "target_rel": norm_rel,
        "source_sha256": src_sha,
        "source_size": src_size,
        "permission_state": "offline_simulation",
        "status": "queued_simulation",
        "outcome": "queued_not_delivered",
        "readback_verified": True,
        "readback_sha256": src_sha,
        "delivery_status": "not_delivered_to_sphere",
        "next_step": "restore_to_staging_then_run_plan_and_deliver_when_online",
    })
    say("STATUS: queued_simulation")
    say(f"ITEM_ID: {item_id}")
    say("SAVED_IN_CLOUD: false")
    say("CLOUD_VERIFIED: false")
    say("DELIVERY_STATUS: not_delivered_to_sphere")
    say("QUEUE_BYTES_VERIFIED: true")
    return 0


def cmd_queue_restore(args: argparse.Namespace) -> int:
    journal = Path(args.journal) if args.journal else None
    out_path = Path(args.out)
    safe_staging, staging_err = is_safe_staging_destination(out_path)
    if not safe_staging:
        append_journal(journal, {
            "agent": args.agent,
            "environment": "simulation",
            "artifact_id": out_path.name,
            "target_rel": "",
            "permission_state": "staging_violation",
            "status": "restore_must_target_staging",
            "outcome": "halted",
            "readback_verified": False,
            "delivery_status": "not_delivered_to_sphere",
            "stop_reason": staging_err,
            "next_step": "restore_into_tmp_or_staging_then_run_plan_and_deliver",
        })
        say("STATUS: restore_must_target_staging")
        say("OUTCOME: halted")
        say("ATTEMPTS: 1")
        say("WROTE_DISK: false")
        say("READBACK_VERIFIED: false")
        say("SAVED_IN_CLOUD: false")
        say("CLOUD_VERIFIED: false")
        say("DELIVERY_STATUS: not_delivered_to_sphere")
        say(f"REASON: {staging_err}")
        return 1

    if not SAFE_NAME_RE.match(args.item_id):
        say("STATUS: error")
        say("WROTE_DISK: false")
        say("REASON: invalid item_id")
        return 1
    qdir = Path(args.queue_dir)
    meta_file = qdir / f"{args.item_id}.json"
    payload_file = qdir / f"{args.item_id}.payload"
    if not meta_file.is_file() or not payload_file.is_file():
        say("STATUS: error")
        say("WROTE_DISK: false")
        say("REASON: queue item metadata or payload bytes missing")
        return 1
    if has_reparse_or_symlink(meta_file) or has_reparse_or_symlink(payload_file):
        say("STATUS: path_violation")
        say("WROTE_DISK: false")
        say("REASON: queue item file is a symlink or reparse point")
        return 1

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        say("STATUS: error")
        say("WROTE_DISK: false")
        say(f"REASON: invalid queue item JSON: {exc}")
        return 1

    target_rel = str(meta.get("target_rel") or "")
    if (
        meta.get("backend") != "simulation"
        or meta.get("saved_in_cloud") is True
        or meta.get("cloud_verified") is True
    ):
        append_journal(journal, {
            "agent": args.agent,
            "environment": "cloud-adapter",
            "artifact_id": Path(target_rel).name if target_rel else args.item_id,
            "target_rel": target_rel,
            "permission_state": "cloud_unavailable",
            "status": "cloud_adapter_unavailable",
            "outcome": "halted",
            "readback_verified": False,
            "delivery_status": "not_delivered_to_sphere",
            "stop_reason": "local queue storage cannot claim cloud-adapter backend or saved_in_cloud=true",
            "next_step": "use_real_cloud_adapter_when_available",
        })
        say("STATUS: cloud_adapter_unavailable")
        say("OUTCOME: halted")
        say("ATTEMPTS: 1")
        say("WROTE_DISK: false")
        say("READBACK_VERIFIED: false")
        say("SAVED_IN_CLOUD: false")
        say("CLOUD_VERIFIED: false")
        say("DELIVERY_STATUS: not_delivered_to_sphere")
        say("REFUSED: local queue metadata cannot claim cloud-adapter or saved_in_cloud")
        return 1

    raw = payload_file.read_bytes()
    raw_sha = sha256_bytes(raw)
    raw_size = len(raw)
    if raw_size != int(meta.get("source_size", -1)) or raw_sha != str(meta.get("source_sha256") or ""):
        say("STATUS: error")
        say("WROTE_DISK: false")
        say("REASON: stored queue payload failed SHA-256 or byte size check")
        return 1

    outcome_code, disk_sha, restore_err = _create_or_verify_bytes(out_path, raw)
    if outcome_code not in ("created_and_verified", "idempotent_already_present"):
        append_journal(journal, {
            "agent": args.agent,
            "environment": "simulation",
            "artifact_id": Path(target_rel).name if target_rel else out_path.name,
            "artifact_version": raw_sha[:12],
            "target_rel": target_rel,
            "source_sha256": raw_sha,
            "source_size": raw_size,
            "permission_state": "offline_simulation",
            "status": outcome_code,
            "outcome": "halted",
            "attempts": 1,
            "readback_verified": False,
            "disk_sha256": disk_sha,
            "delivery_status": "not_delivered_to_sphere",
            "stop_reason": restore_err,
            "next_step": "preserve_existing_destination_and_inspect",
        })
        say(f"STATUS: {outcome_code}")
        say("OUTCOME: halted")
        say("ATTEMPTS: 1")
        say("WROTE_DISK: false")
        say("READBACK_VERIFIED: false")
        say("SAVED_IN_CLOUD: false")
        say("CLOUD_VERIFIED: false")
        say("DELIVERY_STATUS: not_delivered_to_sphere")
        say(f"REASON: {restore_err}")
        return 1

    wrote_disk = outcome_code == "created_and_verified"
    final_outcome = "restored_and_verified" if wrote_disk else "idempotent_already_present"
    append_journal(journal, {
        "agent": args.agent,
        "environment": "simulation",
        "artifact_id": Path(target_rel).name if target_rel else out_path.name,
        "artifact_version": raw_sha[:12],
        "target_rel": target_rel,
        "source_sha256": raw_sha,
        "source_size": raw_size,
        "permission_state": "offline_simulation",
        "status": "restored_from_simulation",
        "outcome": final_outcome,
        "attempts": 1,
        "readback_verified": True,
        "readback_sha256": disk_sha,
        "disk_sha256": disk_sha,
        "delivery_status": "not_delivered_to_sphere",
        "next_step": "run_plan_and_deliver_for_sphere_admission",
    })
    say("STATUS: restored_from_simulation")
    say(f"OUTCOME: {final_outcome}")
    say("ATTEMPTS: 1")
    say(f"WROTE_DISK: {'true' if wrote_disk else 'false'}")
    say("READBACK_VERIFIED: true")
    say("SAVED_IN_CLOUD: false")
    say("CLOUD_VERIFIED: false")
    say("DELIVERY_STATUS: not_delivered_to_sphere")
    say("QUEUE_BYTES_VERIFIED: true")
    return 0


def _parse_and_verify_journal(jpath: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not jpath.is_file():
        return None, "journal file does not exist"
    raw = jpath.read_bytes()
    if raw.startswith(codecs.BOM_UTF8) or b"\r\n" in raw:
        return None, "journal has UTF-8 BOM or CRLF"
    text = raw.decode("utf-8")
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return None, f"secret pattern ({label}) found in journal"

    lines = [ln for ln in text.split("\n") if ln.strip()]
    expected_prev = GENESIS_HASH
    records: list[dict[str, Any]] = []
    for idx, ln in enumerate(lines, 1):
        try:
            rec = json.loads(ln)
        except ValueError as exc:
            return None, f"invalid JSON at line {idx}: {exc}"
        if rec.get("seq") != idx or rec.get("prev_hash") != expected_prev:
            return None, f"broken sequence or prev_hash at line {idx}"
        ts_val = str(rec.get("ts") or "")
        if not NO_TZ_STAMP_RE.match(ts_val):
            return None, f"timestamp at line {idx} violates timezone-free YYYY-MM-DD HH:MM:SS format"
        if (
            rec.get("saved_in_cloud") is True
            or rec.get("cloud_verified") is True
            or rec.get("status") == "saved_in_cloud"
        ):
            return None, f"unverified saved_in_cloud claim in local journal at line {idx}"
        recorded_hash = rec.get("entry_hash")
        without_hash = {k: v for k, v in rec.items() if k != "entry_hash"}
        recomputed = sha256_bytes(_canonical_record_json(without_hash).encode("utf-8"))
        if recorded_hash != recomputed:
            return None, f"entry_hash mismatch at line {idx}"
        expected_prev = recomputed
        records.append(rec)
    return records, None


def cmd_verify_log(args: argparse.Namespace) -> int:
    records, err = _parse_and_verify_journal(Path(args.journal))
    if records is None:
        say("CHAIN_VALID: false")
        say(f"REASON: {err}")
        return 1

    latest_by_target: dict[str, str] = {}
    for rec in records:
        t_rel = str(rec.get("target_rel") or "")
        st = str(rec.get("status") or "")
        if t_rel and st != "rules_checked":
            latest_by_target[t_rel] = st

    all_delivered = bool(latest_by_target) and all(
        st == "verified_on_disk" for st in latest_by_target.values()
    )
    say("CHAIN_VALID: true")
    say("NO_TZ_NO_GEO: true")
    say(f"ENTRIES: {len(records)}")
    say(f"ALL_DELIVERED: {'true' if all_delivered else 'false'}")
    for t_rel in sorted(latest_by_target):
        say(f"FILE_STATUS: {t_rel} -> {latest_by_target[t_rel]}")
    return 0


def _git_tracked_clean_artifacts(sphere_dir: Path) -> set[str]:
    if not (sphere_dir / ".git").exists():
        return set()
    try:
        ls_proc = subprocess.run(
            ["git", "-C", str(sphere_dir), "ls-files", "-z", "--", "artifacts"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        st_proc = subprocess.run(
            ["git", "-C", str(sphere_dir), "status", "--porcelain", "-z", "--", "artifacts"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if ls_proc.returncode != 0 or st_proc.returncode != 0:
        return set()
    tracked = {p for p in ls_proc.stdout.split("\0") if p}
    dirty: set[str] = set()
    for tok in st_proc.stdout.split("\0"):
        if len(tok) >= 4:
            dirty.add(tok[3:])
    return tracked - dirty


def cmd_audit(args: argparse.Namespace) -> int:
    root, root_code, root_err = resolve_station_root(
        sandbox_root=getattr(args, "sandbox_root", None),
        station_root=getattr(args, "station_root", None),
        config_path=getattr(args, "config", None),
    )
    if root is None:
        say(f"STATUS: {root_code}")
        say(f"REASON: {root_err}")
        return 1

    allowed_spheres, cfg_err = load_allowed_spheres(root, getattr(args, "config", None))
    if allowed_spheres is None:
        say("STATUS: sphere_not_allowed")
        say(f"REASON: {cfg_err}")
        return 1
    if args.sphere not in allowed_spheres:
        say("STATUS: sphere_not_allowed")
        say(f"REASON: sphere '{args.sphere}' is not in allowed_spheres")
        return 1

    sphere_dir = root / "projects" / args.sphere
    artifacts_dir = sphere_dir / "artifacts"
    journal_path = Path(args.journal) if args.journal else (artifacts_dir / "embassy-journal.jsonl")

    verified_shas: dict[str, str] = {}
    if journal_path.is_file():
        records, j_err = _parse_and_verify_journal(journal_path)
        if records is None:
            say("STATUS: journal_tampered")
            say(f"REASON: {j_err}")
            return 1
        for rec in records:
            if rec.get("status") == "verified_on_disk" and rec.get("target_rel") and rec.get("readback_sha256"):
                verified_shas[str(rec["target_rel"])] = str(rec["readback_sha256"])

    git_clean = _git_tracked_clean_artifacts(sphere_dir)
    verified_count = 0
    git_preexisting_count = 0
    unregistered: list[str] = []

    if artifacts_dir.is_dir():
        for fpath in sorted(p for p in artifacts_dir.rglob("*") if p.is_file()):
            if fpath.resolve() == journal_path.resolve():
                continue
            rel_root = fpath.relative_to(root).as_posix()
            rel_sphere = fpath.relative_to(sphere_dir).as_posix()
            if SECRET_FILENAME_RE.match(fpath.name):
                unregistered.append(rel_root)
                continue
            if rel_root in verified_shas:
                cur_sha = sha256_bytes(fpath.read_bytes())
                if cur_sha == verified_shas[rel_root]:
                    verified_count += 1
                else:
                    unregistered.append(rel_root)
            elif rel_sphere in git_clean:
                git_preexisting_count += 1
            else:
                unregistered.append(rel_root)

    if unregistered:
        say("STATUS: unregistered_writes_detected")
        say(f"VERIFIED_COUNT: {verified_count}")
        say(f"GIT_PREEXISTING_COUNT: {git_preexisting_count}")
        say(f"UNREGISTERED_COUNT: {len(unregistered)}")
        for rel in unregistered:
            say(f"UNREGISTERED_WRITE: {rel}")
        return 1

    say("STATUS: audit_clean")
    say(f"VERIFIED_COUNT: {verified_count}")
    say(f"GIT_PREEXISTING_COUNT: {git_preexisting_count}")
    say("UNREGISTERED_COUNT: 0")
    return 0


def _resolve_policy_file(args: argparse.Namespace) -> tuple[Path | None, str, str | None]:
    if args.policy_file:
        return Path(args.policy_file), "ok", None
    root, code, err = resolve_station_root(
        sandbox_root=getattr(args, "sandbox_root", None),
        station_root=getattr(args, "station_root", None),
    )
    if root is None:
        return None, code, err
    return root / ".agents" / "config" / "instance.toml", "ok", None


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _serialize_instance_toml(data: dict[str, Any]) -> str:
    chunks: list[str] = []
    emb = data.get("embassy")
    if isinstance(emb, dict) and "allowed_spheres" in emb:
        items = ", ".join(f'"{_toml_escape(str(s))}"' for s in emb["allowed_spheres"])
        chunks.append(f"[embassy]\nallowed_spheres = [{items}]\n")
    agents = data.get("cloud_agents")
    if isinstance(agents, dict):
        for aid in sorted(agents):
            entry = agents[aid]
            if not isinstance(entry, dict):
                continue
            lines = [f"[cloud_agents.{aid}]"]
            lines.append(f'mode = "{_toml_escape(str(entry.get("mode", "ask")))}"')
            if "owner_quote" in entry:
                lines.append(f'owner_quote = "{_toml_escape(str(entry.get("owner_quote", "")))}"')
            if "updated_at" in entry:
                lines.append(f'updated_at = "{_toml_escape(str(entry.get("updated_at", "")))}"')
            chunks.append("\n".join(lines) + "\n")
    return "\n".join(chunks) if chunks else "# Local Soyuz-Apollo instance configuration\n"


def cmd_policy_check(args: argparse.Namespace) -> int:
    if not SLUG_RE.match(args.agent_id):
        say("STATUS: error")
        say("REASON: agent_id must be kebab-case ASCII")
        return 1
    pfile, code, err = _resolve_policy_file(args)
    if pfile is None:
        say(f"STATUS: {code}")
        say(f"REASON: {err}")
        return 1
    if not pfile.is_file():
        say("STATUS: policy_loaded")
        say(f"AGENT_ID: {args.agent_id}")
        say("MODE: ask")
        return 0
    try:
        data = tomllib.loads(pfile.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        say("STATUS: error")
        say(f"REASON: unreadable policy TOML: {exc}")
        return 1

    entry = data.get("cloud_agents", {}).get(args.agent_id)
    if not isinstance(entry, dict):
        say("STATUS: policy_loaded")
        say(f"AGENT_ID: {args.agent_id}")
        say("MODE: ask")
        return 0

    mode = str(entry.get("mode") or "ask").strip()
    if mode not in POLICY_MODES:
        say("STATUS: error")
        say(f"REASON: unknown policy mode '{mode}'")
        return 1
    quote = str(entry.get("owner_quote") or "").strip()
    stamp = str(entry.get("updated_at") or "").strip()
    if mode in ("declined", "auto_embassy"):
        if not quote:
            say("STATUS: invalid_policy_missing_owner_quote")
            say(f"AGENT_ID: {args.agent_id}")
            say("REASON: declined or auto_embassy policy requires a non-empty owner_quote")
            return 1
        if not NO_TZ_STAMP_RE.match(stamp):
            say("STATUS: error")
            say("REASON: policy updated_at violates timezone-free YYYY-MM-DD HH:MM:SS format")
            return 1

    say("STATUS: policy_loaded")
    say(f"AGENT_ID: {args.agent_id}")
    say(f"MODE: {mode}")
    say("NO_TZ_NO_GEO: true")
    return 0


def cmd_policy_set(args: argparse.Namespace) -> int:
    if not SLUG_RE.match(args.agent_id):
        say("STATUS: error")
        say("REASON: agent_id must be kebab-case ASCII")
        return 1
    quote = scrub_secrets(str(args.owner_quote or "").strip())
    if args.mode in ("declined", "auto_embassy") and not quote:
        say("STATUS: refused_missing_owner_quote")
        say("REFUSED: declined and auto_embassy modes require a non-empty --owner-quote")
        return 1

    pfile, code, err = _resolve_policy_file(args)
    if pfile is None:
        say(f"STATUS: {code}")
        say(f"REASON: {err}")
        return 1

    data: dict[str, Any] = {}
    if pfile.is_file():
        try:
            data = tomllib.loads(pfile.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            say("STATUS: error")
            say(f"REASON: unreadable policy TOML: {exc}")
            return 1

    agents = dict(data.get("cloud_agents") or {})
    stamp = now_stamp()
    agents[args.agent_id] = {
        "mode": args.mode,
        "owner_quote": quote,
        "updated_at": stamp,
    }
    data["cloud_agents"] = agents
    rendered = _serialize_instance_toml(data)
    pfile.parent.mkdir(parents=True, exist_ok=True)
    with pfile.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(rendered)

    say("STATUS: policy_updated")
    say(f"AGENT_ID: {args.agent_id}")
    say(f"MODE: {args.mode}")
    say(f"UPDATED_AT: {stamp}")
    say("NO_TZ_NO_GEO: true")
    return 0


def cmd_pack_plugin(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    safe_staging, staging_err = is_safe_staging_destination(out_dir)
    if not safe_staging:
        say("STATUS: restore_must_target_staging")
        say(f"REASON: {staging_err}")
        return 1

    pkg_root = Path(__file__).resolve().parents[1]
    rel_files = (
        "SKILL.md",
        "README.md",
        "agents/openai.yaml",
        "references/state-schema.md",
        "references/deploy-card.md",
        "scripts/embassy_bridge.py",
        "scripts/embassy_snapshot.py",
        "tests/test_embassy_snapshot.py",
        "references/snapshot.md",
        "tests/test_embassy_release.py",
        "references/cli.md",
        "references/registry.md",
        "scripts/family_registry.py",
        "scripts/parcel_engine.py",
        "scripts/sa_cloud_clone.py",
        "scripts/station_contract.py",
        "tests/test_clone.py",
    )
    digests: list[str] = []
    for rel in rel_files:
        src = pkg_root / rel
        if not src.is_file():
            say("STATUS: error")
            say(f"REASON: missing package source file {rel}")
            return 1
        raw = src.read_bytes()
        digests.append(f"{rel}\t{sha256_bytes(raw)}")
        dst = out_dir / "skills" / "sa-embassy-bridge" / rel
        outcome, _, err = _create_or_verify_bytes(dst, raw)
        if outcome not in ("created_and_verified", "idempotent_already_present"):
            say(f"STATUS: {outcome}")
            say(f"REASON: {err}")
            return 1

    manifest = {
        "name": "sa-embassy-bridge",
        "version": "0.4.0-rc.1",
        "description": "[S-A] Облачный мост",
        "skills": "./skills/",
    }
    m_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    for folder_name in ("", ".codex-plugin", ".claude-plugin"):
        outcome, _, err = _create_or_verify_bytes(out_dir / folder_name / "plugin.json", m_bytes)
        if outcome not in ("created_and_verified", "idempotent_already_present"):
            say(f"STATUS: {outcome}")
            say(f"REASON: {err}")
            return 1

    pkg_sha = sha256_bytes(("\n".join(digests) + "\n").encode("utf-8"))
    say("STATUS: plugin_packed")
    say(f"PACKAGE_SHA256: {pkg_sha}")
    say("SINGLE_SOURCE: true")
    say("MCP_INCLUDED: false")
    return 0


def _add_root_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--station-root", help="Path to target Soyuz-Apollo Station (auto-detected if omitted).")
    p.add_argument("--sandbox-root", help="Path to synthetic test Station inside tmp/.")
    p.add_argument("--install-root", help="Legacy alias for --station-root / --sandbox-root.")
    p.add_argument("--expected-root", help="Legacy expected canonical root guard.")
    p.add_argument("--config", help="Optional JSON or TOML binding config with station_root and allowed_spheres.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="embassy_bridge.py",
        description="Deterministic 5-point Station verifier, create-only writer, auditor, and policy CLI for [S-A] Embassy Bridge.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd_name in ("plan", "preflight"):
        p_pre = sub.add_parser(cmd_name, help="Read-only check of 5-point SA fingerprint, Sphere allowlist, rules, and payload.")
        _add_root_args(p_pre)
        p_pre.add_argument("--sphere", required=True)
        p_pre.add_argument("--source", required=True)
        p_pre.add_argument("--target-rel", required=True)
        p_pre.add_argument("--ticket-out")
        p_pre.add_argument("--journal")
        p_pre.add_argument("--agent", default="dot/unknown")
        p_pre.add_argument("--environment", default="windows-local")

    p_del = sub.add_parser("deliver", help="Deliver one new artifact without overwrite after live rule and grant checks.")
    _add_root_args(p_del)
    p_del.add_argument("--sphere", required=True)
    p_del.add_argument("--source", required=True)
    p_del.add_argument("--target-rel", required=True)
    p_del.add_argument("--plan-ticket")
    p_del.add_argument("--preflight-ticket")
    p_del.add_argument("--auth-grant")
    p_del.add_argument("--journal")
    p_del.add_argument("--agent", default="dot/unknown")
    p_del.add_argument("--environment", default="windows-local")

    p_qs = sub.add_parser("queue-stage", help="Stage artifact bytes in local simulation mode; cloud mode refuses without real adapter.")
    p_qs.add_argument("--backend", choices=("simulation", "cloud-adapter"), required=True)
    p_qs.add_argument("--queue-dir", required=True)
    p_qs.add_argument("--session-id", required=True)
    p_qs.add_argument("--item-id")
    p_qs.add_argument("--sphere", required=True)
    p_qs.add_argument("--source", required=True)
    p_qs.add_argument("--target-rel", required=True)
    p_qs.add_argument("--journal")
    p_qs.add_argument("--agent", default="dot/unknown")

    p_qr = sub.add_parser("queue-restore", help="Create-only staging restore of simulation queue bytes without cloud claims.")
    p_qr.add_argument("--queue-dir", required=True)
    p_qr.add_argument("--item-id", required=True)
    p_qr.add_argument("--session-id", default="local-restore")
    p_qr.add_argument("--out", required=True)
    p_qr.add_argument("--journal")
    p_qr.add_argument("--agent", default="dot/unknown")

    p_vl = sub.add_parser("verify-log", help="Verify JSONL hash chain, timezone-free timestamps, and per-file outcomes.")
    p_vl.add_argument("--journal", required=True)

    p_au = sub.add_parser("audit", help="Detect unregistered bypass writes in Sphere artifacts/ against embassy-journal.jsonl.")
    _add_root_args(p_au)
    p_au.add_argument("--sphere", required=True)
    p_au.add_argument("--journal")

    p_pc = sub.add_parser("policy-check", help="Check per-agent cloud bridge mode (ask, declined, auto_embassy).")
    _add_root_args(p_pc)
    p_pc.add_argument("--agent-id", required=True)
    p_pc.add_argument("--policy-file")

    p_ps = sub.add_parser("policy-set", help="Set per-agent cloud bridge mode with mandatory owner quote and geo-free timestamp.")
    _add_root_args(p_ps)
    p_ps.add_argument("--agent-id", required=True)
    p_ps.add_argument("--mode", choices=POLICY_MODES, required=True)
    p_ps.add_argument("--owner-quote", default="")
    p_ps.add_argument("--policy-file")

    p_pp = sub.add_parser("pack-plugin", help="Generate single-source plugin.json wrapper bundle in a staging folder.")
    p_pp.add_argument("--out", required=True)
    sub.add_parser("snapshot", help="Plan, pack or restore a portable snapshot in isolated staging.")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if any(
        arg in FORBIDDEN_WRITE_FLAGS or any(arg.startswith(flag + "=") for flag in FORBIDDEN_WRITE_FLAGS)
        for arg in raw_argv
    ):
        say("STATUS: refused_cli_flag_cannot_grant_write")
        say("REFUSED: CLI flags never create write permission or overwrite authority")
        return 1

    if any(
        arg in FORBIDDEN_CLOUD_FLAGS or any(arg.startswith(flag + "=") for flag in FORBIDDEN_CLOUD_FLAGS)
        for arg in raw_argv
    ):
        say("STATUS: cloud_adapter_unavailable")
        say("SAVED_IN_CLOUD: false")
        say("CLOUD_VERIFIED: false")
        say("DELIVERY_STATUS: not_delivered_to_sphere")
        say("REFUSED: self-declared config files or CLI flags never grant saved_in_cloud")
        return 1

    if raw_argv and raw_argv[0] == "snapshot":
        sys.dont_write_bytecode = True
        from embassy_snapshot import main as snapshot_main
        return snapshot_main(raw_argv[1:])

    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        if args.command in ("plan", "preflight"):
            return cmd_plan(args)
        if args.command == "deliver":
            return cmd_deliver(args)
        if args.command == "queue-stage":
            return cmd_queue_stage(args)
        if args.command == "queue-restore":
            return cmd_queue_restore(args)
        if args.command == "verify-log":
            return cmd_verify_log(args)
        if args.command == "audit":
            return cmd_audit(args)
        if args.command == "policy-check":
            return cmd_policy_check(args)
        if args.command == "policy-set":
            return cmd_policy_set(args)
        if args.command == "pack-plugin":
            return cmd_pack_plugin(args)
    except OSError as exc:
        say("STATUS: error")
        say(f"REASON: {scrub_secrets(str(exc))}")
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
