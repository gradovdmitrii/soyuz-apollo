"""
---
name: skill-machine-core
description: Shared paths, run state, receipts chain, hashing and atomic file writes for the Skill Machine run library.
type: script
inputs: imported by smlib modules and sm.py; env SM_RUNS_ROOT, SM_WORK_ROOT, SM_INSTALL_ROOT override paths (tests, demos)
outputs: Python functions only
side_effects: writes runs/<slug>/state.json and appends runs/<slug>/receipts.jsonl when called
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

SCRIPTS = Path(__file__).resolve().parent.parent  # <skill package>/scripts
TEMPLATES = Path(__file__).resolve().parent / "templates"

BRAINSTORM = "brainstorm"
STAGES: tuple[str, ...] = ("brief", "research", "cases", "build", "verify", "install", "manual-test", "closed")
KINDS: tuple[str, ...] = ("new", "light", "service")
PACKAGE_EXCLUDE_DIRS: frozenset[str] = frozenset({"tests", "fixtures", "trials", "originals", "__pycache__"})
PACKAGE_EXCLUDE_FILE_RE = re.compile(r"^(test_.*\.py|.*\.pyc|.*\.pyo)$", re.IGNORECASE)
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TEXT_SUFFIXES: frozenset[str] = frozenset({".md", ".py", ".yaml", ".yml", ".json", ".txt", ".toml", ".csv", ".tsv", ".ini", ".cfg", ".html", ".xml"})
STATE_SCHEMA = 1
FAIL_STREAK_STOP = 3
# Runtime contract version. SKILL.md names the runtime it needs; state.json records the runtime that started the run.
RUNTIME = "sm-runtime-1"


class SmError(Exception):
    """Refusal or invalid input. The CLI prints it and exits 2."""


# ---------- paths ----------

def discover_install(start: Path | None = None) -> Path | None:
    """The topmost folder above start (default: this file) that holds both AGENTS.md and .agents/VERSION.
    Topmost, so that a copy of an old installation inside a project is never taken for the real one."""
    found = None
    for folder in (start or Path(__file__).resolve()).parents:
        if (folder / "AGENTS.md").is_file() and (folder / ".agents" / "VERSION").is_file():
            found = folder
    return found


def install_root() -> Path:
    env = os.environ.get("SM_INSTALL_ROOT")
    if env:
        return Path(env).resolve()
    found = discover_install()
    if found is None:
        raise SmError("sm.py is not inside a Soyuz-Apollo installation (no folder with AGENTS.md and .agents/VERSION above it)")
    return found


def project_dir() -> Path:
    """The Skill Machine system project: run records and the agent's work area."""
    return install_root() / "system-projects" / "skill-machine"


def runs_root() -> Path:
    env = os.environ.get("SM_RUNS_ROOT")
    return Path(env).resolve() if env else project_dir() / "runs"


def work_root() -> Path:
    env = os.environ.get("SM_WORK_ROOT")
    return Path(env).resolve() if env else project_dir() / "tmp"


def venv_python(venv: Path) -> Path:
    """Interpreter inside a virtual environment folder (Windows or POSIX layout)."""
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def runtime_venv(target: str | None, slug: str) -> Path | None:
    """Where an installed skill with requirements.txt keeps its environment: projects/<name>/.venv for a project
    skill, system-projects/<slug>/.venv for a system skill (both folders ignore .venv/ in Git)."""
    if not target:
        return None
    if target == "system":
        return install_root() / "system-projects" / slug / ".venv"
    if target == "library":
        return install_root() / "system-projects" / "skill-library" / ".venv"
    if target.startswith("project:"):
        return install_root() / "projects" / target.split(":", 1)[1] / ".venv"
    return None


TEMPLATE_START = "<!-- s-a:template-start -->"
TEMPLATE_END = "<!-- s-a:template-end -->"


def template_text(name: str) -> str:
    """Body of templates/<name> between the s-a:template-start/end markers (the passport and frame are dropped)."""
    text = read_text(TEMPLATES / name)
    start, end = text.find(TEMPLATE_START), text.rfind(TEMPLATE_END)
    if start < 0 or end < start:
        raise SmError(f"template {name} has no s-a:template-start/end markers")
    return text[start + len(TEMPLATE_START):end].strip("\n") + "\n"


def check_slug(slug: str) -> str:
    if not SLUG_RE.match(slug or ""):
        raise SmError(f"invalid slug {slug!r}: use kebab-case ASCII")
    return slug


def run_dir(slug: str) -> Path:
    return runs_root() / check_slug(slug)


def work_dir(slug: str) -> Path:
    return work_root() / check_slug(slug)


def draft_root(slug: str, n: int) -> Path:
    return run_dir(slug) / "revisions" / f"draft-{n}"


def draft_package(slug: str, n: int) -> Path:
    """Package folder of draft N: revisions/draft-N/<slug>/ (or revisions/draft-N/ if SKILL.md lies there)."""
    root = draft_root(slug, n)
    nested = root / slug
    if (nested / "SKILL.md").is_file() or not (root / "SKILL.md").is_file():
        return nested
    return root


def latest_draft(slug: str) -> int | None:
    revs = run_dir(slug) / "revisions"
    if not revs.is_dir():
        return None
    nums = [int(m.group(1)) for d in revs.iterdir() if d.is_dir() and (m := re.match(r"^draft-(\d+)$", d.name))]
    return max(nums) if nums else None


def cases_dir(slug: str) -> Path:
    return run_dir(slug) / "tests" / "cases"


def list_cases(slug: str) -> list[Path]:
    """Case folders, sorted; folders starting with '_' or '.' are examples and are skipped."""
    base = cases_dir(slug)
    if not base.is_dir():
        return []
    return sorted(d for d in base.iterdir() if d.is_dir() and not d.name.startswith(("_", ".")))


# ---------- text, time, hashing ----------

def ascii_safe(text: str) -> str:
    return str(text).encode("ascii", "backslashreplace").decode("ascii")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_hash(package: Path) -> str:
    """Same algorithm as sm.py revision_hash: sorted relative paths and file digests, skipping dot-parts, __pycache__, *.pyc/*.pyo."""
    if not (package / "SKILL.md").is_file():
        raise SmError(f"not a package (no SKILL.md): {package}")
    files = []
    for path in package.rglob("*"):
        rel = path.relative_to(package)
        if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        if path.is_file() and path.suffix.lower() not in {".pyc", ".pyo"}:
            files.append(rel)
    tree = hashlib.sha256()
    for rel in sorted(files, key=lambda p: tuple(part.casefold() for part in p.parts)):
        tree.update(f"{rel.as_posix()}\t{sha256_file(package / rel)}\n".encode("utf-8"))
    return tree.hexdigest()


def is_package_file(rel: Path) -> bool:
    """True if a file at this package-relative path ships to the live skill (promote copies it)."""
    if any(part.startswith(".") or part.casefold() in PACKAGE_EXCLUDE_DIRS for part in rel.parts[:-1]):
        return False
    if rel.name.startswith(".") or PACKAGE_EXCLUDE_FILE_RE.match(rel.name):
        return False
    return True


def norm_url(url: str) -> str:
    """Canonical form used to match research URLs with probe receipts: trimmed, no trailing slash or fragment, lower-case scheme and host."""
    u = url.strip().strip("<>").split("#", 1)[0].rstrip("/")
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://([^/?]+)(.*)$", u)
    if not m:
        return u
    return f"{m.group(1).lower()}://{m.group(2).lower()}{m.group(3)}"


URL_RE = re.compile(r"https?://[^\s|<>)\]`\"']+")


# ---------- markdown helpers ----------

def md_sections(text: str) -> dict[str, str]:
    """Map each '## Heading' (exact text, stripped) to its body up to the next '## ' heading. Fenced code is not special-cased."""
    sections: dict[str, str] = {}
    current: str | None = None
    buf: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buf).strip()
            current, buf = line[3:].strip(), []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf).strip()
    return sections


def md_table(body: str) -> list[list[str]]:
    """Data rows of the first markdown table in body (header and separator rows dropped). Cells are stripped."""
    rows: list[list[str]] = []
    lines = [ln.strip() for ln in body.split("\n")]
    started = False
    for i, ln in enumerate(lines):
        if not ln.startswith("|"):
            if started:
                break
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if not started:
            started = True  # header row
            continue
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue  # separator row
        rows.append(cells)
    return rows


def md_bullets(body: str) -> list[str]:
    """Top-level '- ' or '* ' or '1. ' list items in body, without the marker."""
    out = []
    for ln in body.split("\n"):
        m = re.match(r"^(?:[-*]|\d+\.)\s+(.*\S)\s*$", ln)
        if m:
            out.append(m.group(1))
    return out


TODO_LINE_RE = re.compile(r"^\s*(?:[-*]\s+|\d+\.\s+)?TODO:", re.MULTILINE)


def todo_lines(text: str) -> list[str]:
    """Lines that are unfinished placeholders: they start with 'TODO:' (optionally after a list marker).
    The word TODO inside normal text (a skill about TODO lists) does not count."""
    return [ln.strip() for ln in text.split("\n") if TODO_LINE_RE.match(ln)]


def has_todo(text: str) -> bool:
    return bool(todo_lines(text))


# ---------- atomic writes (UTF-8, no BOM, LF) ----------

def write_text_atomic(path: Path, text: str, *, normalize_newlines: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".sm-tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace("\r\n", "\n") if normalize_newlines else text)
    replace_with_retry(tmp, path)


def replace_with_retry(src: Path, dst: Path, attempts: int = 5) -> None:
    """os.replace that survives short Windows locks (Defender, indexer, an open reader). Removes src if it finally fails."""
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                try:
                    os.unlink(src)
                except OSError:
                    pass
                raise
            time.sleep(0.1 * (i + 1))


def write_json_atomic(path: Path, obj: Any) -> None:
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_text(path: Path) -> str:
    """Read UTF-8 text, tolerating a BOM and CRLF."""
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


# ---------- state ----------

def state_path(slug: str) -> Path:
    return run_dir(slug) / "state.json"


def has_state(slug: str) -> bool:
    return state_path(slug).is_file()


def run_stages(state: dict[str, Any]) -> tuple[str, ...]:
    return (BRAINSTORM, *STAGES) if state.get(BRAINSTORM) is True else STAGES


def new_state(slug: str, kind: str, draft: int, target: str | None, research: bool,
              *, brainstorm: bool = False) -> dict[str, Any]:
    if kind not in KINDS:
        raise SmError(f"invalid kind {kind!r}: one of {', '.join(KINDS)}")
    return {
        "schema": STATE_SCHEMA,
        "slug": check_slug(slug),
        "kind": kind,
        "target": target,
        "stage": BRAINSTORM if brainstorm else STAGES[0],
        **({BRAINSTORM: True} if brainstorm else {}),
        "draft": draft,
        "research": research,
        "fail_streak": 0,
        "owner": [],
        "history": [],
        "open": [],
        "receipts": {"count": 0, "last": None},
        "runtime": RUNTIME,
    }


def load_state(slug: str) -> dict[str, Any]:
    path = state_path(slug)
    if not path.is_file():
        raise SmError(f"no state.json for run {slug!r}: start it with 'sm.py new {slug}'")
    try:
        state = json.loads(read_text(path))
    except ValueError:
        raise SmError(f"STATE MISMATCH: state.json of {slug!r} does not parse. Stop and tell the owner.") from None
    if not isinstance(state, dict) or state.get("schema") != STATE_SCHEMA or state.get("stage") not in run_stages(state):
        raise SmError(f"STATE MISMATCH: state.json of {slug!r} is not a schema-{STATE_SCHEMA} state. Stop and tell the owner.")
    return state


def validated_state(slug: str) -> dict[str, Any]:
    """The one state validator every command uses: state parses and agrees with receipts.jsonl."""
    state = load_state(slug)
    if not receipts_consistent(slug, state):
        raise SmError(f"STATE MISMATCH: state.json or receipts.jsonl of {slug!r} was changed outside sm.py. Stop and tell the owner.")
    return state


def save_state(slug: str, state: dict[str, Any]) -> None:
    write_json_atomic(state_path(slug), state)


# ---------- receipts (append-only chain) ----------

def receipts_path(slug: str) -> Path:
    return run_dir(slug) / "receipts.jsonl"


def read_receipts(slug: str) -> list[dict[str, Any]]:
    path = receipts_path(slug)
    if not path.is_file():
        return []
    out = []
    for line in read_text(path).splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _last_line_hash(slug: str) -> str | None:
    path = receipts_path(slug)
    if not path.is_file():
        return None
    lines = [ln for ln in read_text(path).splitlines() if ln.strip()]
    return sha256_bytes(lines[-1].encode("utf-8")) if lines else None


def append_receipt(slug: str, kind: str, data: dict[str, Any], state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Append one receipt line and keep state.receipts in step. Never logs secrets: callers pass facts only.

    If the caller holds a state dict, pass it: it is updated in place and NOT saved (the caller saves it).
    Without it, an existing state.json is loaded, updated and saved here.
    """
    record = {"ts": now_iso(), "kind": kind, "prev": _last_line_hash(slug), **data}
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path = receipts_path(slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")
    stamp = sha256_bytes(line.encode("utf-8"))
    if state is not None:
        state["receipts"] = {"count": state["receipts"]["count"] + 1, "last": stamp}
    elif has_state(slug):
        loaded = load_state(slug)
        loaded["receipts"] = {"count": loaded["receipts"]["count"] + 1, "last": stamp}
        save_state(slug, loaded)
    return record


def receipts_consistent(slug: str, state: dict[str, Any]) -> bool:
    """True if state.receipts matches receipts.jsonl (count and hash of the last line)."""
    lines = [ln for ln in read_text(receipts_path(slug)).splitlines() if ln.strip()] if receipts_path(slug).is_file() else []
    last = sha256_bytes(lines[-1].encode("utf-8")) if lines else None
    return state["receipts"]["count"] == len(lines) and state["receipts"]["last"] == last


def find_receipts(slug: str, kind: str, **match: Any) -> list[dict[str, Any]]:
    return [r for r in read_receipts(slug) if r.get("kind") == kind and all(r.get(k) == v for k, v in match.items())]


# ---------- fingerprints for stale-result detection ----------

def cases_hash(slug: str) -> str:
    """Hash of every real case folder (case.json, input/, expected/ and any other file), so a changed case or reference makes old test results stale."""
    h = hashlib.sha256()
    for case in list_cases(slug):
        for path in sorted((p for p in case.rglob("*") if p.is_file()), key=lambda p: p.relative_to(case).as_posix().casefold()):
            rel = path.relative_to(case)
            if any(part == "__pycache__" for part in rel.parts) or path.suffix.lower() in {".pyc", ".pyo"}:
                continue
            h.update(f"{case.name}/{rel.as_posix()}\t{sha256_file(path)}\n".encode("utf-8"))
    return h.hexdigest()


def runner_hash() -> str:
    """Hash of the test runner code (testkit.py and core.py) plus the runtime version."""
    h = hashlib.sha256(RUNTIME.encode("utf-8"))
    for name in ("core.py", "testkit.py"):
        path = Path(__file__).resolve().parent / name
        h.update(sha256_file(path).encode("ascii") if path.is_file() else b"missing")
    return h.hexdigest()
