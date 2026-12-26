"""
---
name: skill-machine-cli
description: Run driver and checker for Soyuz-Apollo Skill Machine - stage conductor (new, next, done, status), probe, test block, promote, manual test, package check.
type: script
inputs: new <slug> [--kind] [--target] [--research] [--brainstorm]; next <slug>; done <slug> [--owner] [--result]; status; probe <slug> <url>...; test <slug>|<paths...>; promote <slug> [--to] [--apply --plan --owner]; manual-test <slug> [--lang] [--force]; check <target> [--self] [--cumulative] [--allow-framework-author] [--json]
outputs: English ASCII verdicts and next-step blocks; exit 0 ok, 1 gate or test failure, 2 refusal or error
side_effects: check is read-only; new/done/probe/test/promote/manual-test write state.json, receipts.jsonl, journal scaffolding and templates in runs/<slug>/ and scratch in system-projects/skill-machine/tmp/; probe makes read-only HTTPS requests to public APIs; promote --apply copies a verified package into a skill folder named by the owner
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Antigravity (Gemini 4 Neon) | 2026-11
---
"""
from __future__ import annotations

import argparse
import ast
import codecs
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import unquote
import re
import subprocess
import sys
import tempfile
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # smlib lives next to this file, in the skill package
from smlib import core  # noqa: E402

INSTALL_ROOT = core.discover_install()  # the real installation (not SM_INSTALL_ROOT): checks read its VERSION

S2_FIELDS = ("name", "description", "type", "audience", "load", "scope", "version", "origin")
S9_FIELDS = (
    "name", "description", "type", "inputs", "outputs",
    "side_effects", "destructive", "requires_owner", "version", "origin",
)
S4_ORDER = ("Purpose", "MUST", "ROUTES", "STEPS", "DEFAULT", "EXAMPLES", "IF UNSURE", "REFERENCES")
S4_SKILL_REQUIRED = ("Purpose", "STEPS", "EXAMPLES", "IF UNSURE")
TEXT_SUFFIXES = {".md", ".py", ".yaml", ".yml", ".json", ".txt", ".toml", ".csv"}
KEBAB_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DEV_WORDS_RE = re.compile(r"\b(trial|draft|candidate|development)\b", re.IGNORECASE)
B9_VER_RE = re.compile(r"Framework:\s*Soyuz-Apollo\s*\(c\)\s*\d{4}\s*\[([^\]]+)\]")
BOUNDARY_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("secret", re.compile(r"\bsecrets?\b", re.IGNORECASE), "B3"),
    ("commit", re.compile(r"\bcommit\b", re.IGNORECASE), "B4"),
    ("push", re.compile(r"\bpush\b", re.IGNORECASE), "B4"),
    ("reset", re.compile(r"\breset\b", re.IGNORECASE), "B4"),
    ("delete", re.compile(r"\bdelete\b", re.IGNORECASE), "B5"),
    ("move", re.compile(r"\bmove\b", re.IGNORECASE), "B5"),
    (".agents/", re.compile(r"\.agents/"), "B6"),
)
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github-pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("gitlab-pat", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("aws-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9]{24,}\b")),
)
STDLIB_NAMES = set(sys.stdlib_module_names)


def ascii_safe(text: str) -> str:
    return text.encode("ascii", "backslashreplace").decode("ascii")


def install_version() -> str | None:
    if INSTALL_ROOT is None:
        return None
    version_file = INSTALL_ROOT / ".agents" / "VERSION"
    if not version_file.is_file():
        return None
    first = version_file.read_text(encoding="utf-8").splitlines()
    if not first:
        return None
    return first[0].split("(", 1)[0].strip()


def revision_hash(package: Path) -> str:
    if not (package / "SKILL.md").is_file():
        raise ValueError(f"Expected a package directory containing SKILL.md: {package}")
    files = []
    for path in package.rglob("*"):
        relative = path.relative_to(package)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.suffix.lower() not in {".pyc", ".pyo"} and path.is_file():
            files.append(relative)
    tree = hashlib.sha256()
    for relative in sorted(files, key=lambda p: tuple(part.casefold() for part in p.parts)):
        digest = hashlib.sha256((package / relative).read_bytes()).hexdigest()
        tree.update(f"{relative.as_posix()}\t{digest}\n".encode("utf-8"))
    return tree.hexdigest()


def draft_sort_key(path: Path) -> tuple[int, str]:
    match = re.match(r"^draft-(\d+)$", path.name)
    if match:
        return (int(match.group(1)), path.name)
    return (-1, path.name)


def resolve_target(target: Path) -> tuple[Path | None, Path, bool]:
    """Return (run_dir_or_none, package_dir, is_run_target) for a package or run folder."""
    resolved = target.resolve()
    if not resolved.exists():
        raise ValueError(f"Target path does not exist: {target}")
    if (resolved / "SKILL.md").is_file():
        run_dir = None
        if resolved.parent.parent.name == "revisions":
            run_dir = resolved.parent.parent.parent
        return run_dir, resolved, False
    revs_dir = resolved / "revisions"
    if revs_dir.is_dir():
        drafts = sorted((d for d in revs_dir.iterdir() if d.is_dir()), key=draft_sort_key)
        for draft in reversed(drafts):
            if (draft / "SKILL.md").is_file():
                return resolved, draft, True
            nested = [d for d in sorted(draft.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()]
            if nested:
                return resolved, nested[0], True
        raise ValueError(f"No revision containing SKILL.md found under: {revs_dir}")
    raise ValueError(f"Target is neither a package directory (with SKILL.md) nor a run folder: {target}")


def strip_fenced_blocks(lines: list[str], start_line: int = 1) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    for idx, line in enumerate(lines, start_line):
        stripped = line.lstrip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence_char = stripped[:3]
            continue
        if in_fence:
            if stripped.startswith(fence_char):
                in_fence = False
                fence_char = ""
            continue
        out.append((idx, line))
    return out


def parse_frontmatter(text: str) -> tuple[dict[str, str], dict[str, str], list[str], str, int] | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end == -1:
        return None
    raw_fm = text[4:end]
    body = text[end + 5:]
    body_start_line = text[:end + 5].count("\n") + 1
    top: dict[str, str] = {}
    meta: dict[str, str] = {}
    keys_order: list[str] = []
    in_meta = False
    for line in raw_fm.splitlines():
        if not line.strip():
            continue
        if in_meta and line.startswith("  "):
            if ":" in line:
                k, v = line.strip().split(":", 1)
                meta[k.strip()] = v.strip()
            continue
        in_meta = False
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip()
            keys_order.append(key)
            if key == "metadata" and val == "":
                in_meta = True
            else:
                top[key] = val
    return top, meta, keys_order, body, body_start_line


def check_encoding(path: Path, rel: str, findings: list[dict[str, Any]]) -> str | None:
    raw = path.read_bytes()
    if raw.startswith(codecs.BOM_UTF8):
        findings.append({"level": "FAIL", "rule": "S10", "file": rel, "message": "UTF-8 BOM detected; use UTF-8 without BOM"})
    if b"\r\n" in raw and path.suffix.lower() not in {".cmd", ".bat"}:
        findings.append({"level": "FAIL", "rule": "S10", "file": rel, "message": "CRLF line endings detected; use LF"})
    if raw and not raw.endswith(b"\n"):
        findings.append({"level": "WARN", "rule": "S10", "file": rel, "message": "Missing final newline"})
    try:
        return raw.decode("utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8")
    except UnicodeDecodeError as exc:
        findings.append({"level": "FAIL", "rule": "S10", "file": rel, "message": f"Invalid UTF-8 encoding: {exc}"})
        return None


def check_links(md_path: Path, base_root: Path, text: str, findings: list[dict[str, Any]],
                confined: bool = False) -> None:
    rel = md_path.relative_to(base_root).as_posix()
    for lineno, line in strip_fenced_blocks(text.splitlines()):
        clean_line = re.sub(r"`[^`]+`", "", line)
        targets = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", clean_line)
        reference = re.match(r"^ {0,3}\[[^\]]+\]:\s*(.+)", clean_line)
        if reference:
            targets.append(reference.group(1))
        for raw in targets:
            raw = raw.strip()
            if raw.startswith("<") and ">" in raw:
                raw = raw[1:raw.index(">")]
            else:
                raw = raw.split(maxsplit=1)[0] if raw else ""
            target = unquote(raw)
            if not target or target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            if confined and re.match(r"(?i)^(?:file:|[a-z]:|[/\\])", target.lstrip("<")):
                findings.append({"level": "FAIL", "rule": "V13", "file": f"{rel}:{lineno}",
                                 "message": f"Nonportable absolute file link: {target}"})
                continue
            if target.startswith("file://"):
                continue
            target_clean = target.split("#", 1)[0].split("?", 1)[0].strip()
            if not target_clean or "<" in target_clean or ">" in target_clean:
                continue
            resolved = (md_path.parent / target_clean.replace("\\", "/")).resolve()
            if confined and not resolved.is_relative_to(base_root.resolve()):
                findings.append({"level": "FAIL", "rule": "V13", "file": f"{rel}:{lineno}",
                                 "message": f"File link leaves package: {target}"})
                continue
            if not resolved.exists():
                findings.append({
                    "level": "FAIL",
                    "rule": "V10",
                    "file": f"{rel}:{lineno}",
                    "message": f"Broken relative link: {target}",
                })


EXTERNAL_PACKAGE_PATH = re.compile(
    r"""(?im)(?<![\w/:.])(?:[a-z]:[/\\](?=[a-z0-9_.-])|\\\\[a-z0-9_.-]+[\\/]|"""
    r"""/(?:home|users|opt|workspace|tmp|var|mnt|etc|srv|usr|root)/(?=[a-z0-9_.-]))"""
)
RELATIVE_ESCAPE = re.compile(r"""(?:['"`])((?:\.\.[/\\])+[^\s'"`<>]+)""")


def check_portability(path: Path, package: Path, text: str, findings: list[dict[str, Any]]) -> None:
    rel = path.relative_to(package).as_posix()
    for lineno, line in enumerate(text.splitlines(), 1):
        match = EXTERNAL_PACKAGE_PATH.search(line)
        escaped = next((ref for ref in RELATIVE_ESCAPE.findall(line)
                        if not (path.parent / ref.replace("\\", "/")).resolve().is_relative_to(package.resolve())),
                       None)
        if match or escaped:
            findings.append({"level": "FAIL", "rule": "V13", "file": f"{rel}:{lineno}",
                             "message": "Package refers to a fixed absolute or escaping relative path"})


def check_python_script(
    py_path: Path,
    rel: str,
    text: str,
    sibling_modules: set[str],
    self_mode: bool,
    allow_framework_author: bool,
    findings: list[dict[str, Any]],
    allowed_imports: frozenset[str] = frozenset(),
) -> dict[str, bool]:
    flags = {"uses_state": False}
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError as exc:
        findings.append({"level": "FAIL", "rule": "S9", "file": rel, "message": f"Python syntax error: {exc}"})
        return flags

    doc = ast.get_docstring(tree) or ""
    parsed = parse_frontmatter(doc + "\n") if doc else None
    if parsed is None:
        findings.append({"level": "FAIL", "rule": "S9", "file": rel, "message": "Missing S9 docstring passport"})
    else:
        top, _, keys_order, _, _ = parsed
        if tuple(keys_order) != S9_FIELDS:
            findings.append({
                "level": "FAIL",
                "rule": "S9",
                "file": rel,
                "message": f"S9 passport fields must match order {list(S9_FIELDS)}, got {keys_order}",
            })
        if top.get("type") != "script":
            findings.append({"level": "FAIL", "rule": "S9", "file": rel, "message": "S9 passport type must be script"})
        origin = top.get("origin", "")
        if not self_mode and not allow_framework_author and "dmitrii gradov" in origin.casefold():
            findings.append({
                "level": "FAIL",
                "rule": "SP25/V12",
                "file": rel,
                "message": "origin credits framework author on agent-built script; name the actual author",
            })

    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imports.add(node.module.split(".", 1)[0])
        elif isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    findings.append({
                        "level": "FAIL",
                        "rule": "S9",
                        "file": f"{rel}:{node.lineno}",
                        "message": "shell=True is forbidden by S9",
                    })
            if isinstance(node.func, ast.Name) and node.func.id == "print":
                has_file_kw = any(kw.arg == "file" for kw in node.keywords)
                if not has_file_kw:
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and not arg.value.isascii():
                            findings.append({
                                "level": "FAIL",
                                "rule": "S9",
                                "file": f"{rel}:{node.lineno}",
                                "message": "Non-ASCII literal in print() violates S9 English ASCII stdout rule",
                            })
                        elif isinstance(arg, ast.JoinedStr):
                            for val in arg.values:
                                if isinstance(val, ast.Constant) and isinstance(val.value, str) and not val.value.isascii():
                                    findings.append({
                                        "level": "FAIL",
                                        "rule": "S9",
                                        "file": f"{rel}:{node.lineno}",
                                        "message": "Non-ASCII text in f-string print() violates S9 English ASCII stdout rule",
                                    })
                                    break
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"dump", "connect"}:
                flags["uses_state"] = True

    non_stdlib = sorted(m for m in imports if m not in STDLIB_NAMES and m not in sibling_modules)
    non_stdlib = [m for m in non_stdlib if m.casefold() not in allowed_imports]
    if non_stdlib:
        findings.append({
            "level": "FAIL",
            "rule": "V9/S9",
            "file": rel,
            "message": (
                f"Undeclared non-stdlib import(s): {', '.join(non_stdlib)}. Declare each in the package requirements.txt "
                "pinned as name==version (add '# import: <name>' when the import name differs), with owner approval in brief.md Dependencies"
            ),
        })
    if "sqlite3" in imports:
        flags["uses_state"] = True
    return flags


def scan_boundaries(path: Path, rel: str, text: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        for kw, pattern, bid in BOUNDARY_RULES:
            if pattern.search(line):
                hits.append({
                    "file": f"{rel}:{lineno}",
                    "keyword": kw,
                    "boundary": bid,
                    "snippet": ascii_safe(line.strip()[:80]),
                })
    return hits


def scan_secrets(rel: str, text: str, findings: list[dict[str, Any]]) -> None:
    for lineno, line in enumerate(text.splitlines(), 1):
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append({
                    "level": "FAIL",
                    "rule": "B3",
                    "file": f"{rel}:{lineno}",
                    "message": f"Potential secret detected ({label}); never store secrets in a package",
                })


def find_test_dirs(run_dir: Path | None, package_dir: Path) -> list[Path]:
    candidates: list[Path] = []
    for base in [package_dir / "tests", (run_dir / "tests") if run_dir else None]:
        if base and base.is_dir() and any(base.glob("test_*.py")):
            candidates.append(base)
    return candidates


def check_target(
    target: Path,
    self_mode: bool = False,
    cumulative: bool = False,
    allow_framework_author: bool = False,
    allowed_imports: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    run_dir, package_dir, is_run_target = resolve_target(target)
    findings: list[dict[str, Any]] = []
    requirements = parse_requirements(package_dir, findings)
    allowed_imports = frozenset(allowed_imports) | frozenset(i for r in requirements for i in r["imports"])
    boundary_hits: list[dict[str, Any]] = []
    expected_fw = install_version()

    pkg_files = sorted(
        p for p in package_dir.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and not any(part.startswith(".") for part in p.relative_to(package_dir).parts)
    )
    sibling_modules = {p.stem for p in pkg_files if p.suffix == ".py"} | {p.parent.name for p in pkg_files if p.name == "__init__.py"}
    script_files = [p for p in pkg_files if p.suffix == ".py" and "scripts" in p.relative_to(package_dir).parts]
    uses_state = False

    # 1. Required files: README.md (V7/SP24) and agents/openai.yaml (SP23)
    readme_path = package_dir / "README.md"
    if not readme_path.is_file():
        findings.append({"level": "FAIL", "rule": "V7/SP24", "file": "README.md", "message": "Missing owner README.md in package"})
    openai_yaml = package_dir / "agents" / "openai.yaml"
    if not openai_yaml.is_file():
        findings.append({"level": "FAIL", "rule": "SP23", "file": "agents/openai.yaml", "message": "Missing agents/openai.yaml for Codex branding"})

    # 2. Check every package file
    skill_h1: str | None = None
    readme_h1: str | None = None
    for path in pkg_files:
        rel = path.relative_to(package_dir).as_posix()
        if path.is_symlink() and not path.resolve().is_relative_to(package_dir.resolve()):
            findings.append({"level": "FAIL", "rule": "V13", "file": rel,
                             "message": "Linked file resolves outside package"})
            continue
        if path.suffix.lower() in TEXT_SUFFIXES:
            text = check_encoding(path, rel, findings)
            if text is None:
                continue
        else:
            continue

        if not self_mode:
            check_portability(path, package_dir, text, findings)
        if path.suffix.lower() == ".md":
            check_links(path, package_dir, text, findings, confined=not self_mode)
        scan_secrets(rel, text, findings)
        boundary_hits.extend(scan_boundaries(path, rel, text))

        if not self_mode and path.suffix.lower() in {".md", ".py", ".json"}:
            cleaned = re.sub(r"https?://json-schema\.org/draft/[^\s\"']+", "", text)
            dev_hits = DEV_WORDS_RE.findall(cleaned)
            if dev_hits:
                findings.append({
                    "level": "FAIL",
                    "rule": "V6",
                    "file": rel,
                    "message": f"Development word(s) found in package: {', '.join(sorted(set(w.lower() for w in dev_hits)))} (count={len(dev_hits)})",
                })

        if path.name == "SKILL.md" and path.parent == package_dir:
            parsed = parse_frontmatter(text)
            if parsed is None:
                findings.append({"level": "FAIL", "rule": "S3", "file": rel, "message": "Missing S3 frontmatter passport"})
            else:
                top, meta, _, body, body_start_line = parsed
                name = top.get("name", "")
                if name != package_dir.name:
                    findings.append({"level": "FAIL", "rule": "SP21/S3", "file": rel, "message": f"SKILL.md name '{name}' != folder '{package_dir.name}'"})
                if not KEBAB_RE.match(name) or len(name) > 24:
                    findings.append({"level": "FAIL", "rule": "SP8/SP21", "file": rel, "message": f"Skill slug must be ASCII kebab-case <=24 chars: '{name}'"})
                desc = top.get("description", "")
                if not desc or not ("A" <= desc[0] <= "Z" or "a" <= desc[0] <= "z"):
                    findings.append({"level": "FAIL", "rule": "SP22", "file": rel, "message": "SKILL.md description must start with an ASCII letter"})
                if "[S-A]" not in desc:
                    findings.append({"level": "FAIL", "rule": "SP22", "file": rel, "message": "SKILL.md description must contain [S-A]"})
                if ": " in desc:
                    findings.append({"level": "FAIL", "rule": "SP22", "file": rel, "message": "SKILL.md description must not contain ': '"})
                for req_key in ("type", "audience", "load", "scope", "version", "origin"):
                    if req_key not in meta:
                        findings.append({"level": "FAIL", "rule": "S3", "file": rel, "message": f"Missing metadata.{req_key} in SKILL.md"})
                if meta.get("type") != "skill":
                    findings.append({"level": "FAIL", "rule": "S3", "file": rel, "message": "metadata.type must be skill"})
                if expected_fw and meta.get("version") and meta.get("version") != expected_fw:
                    findings.append({
                        "level": "WARN",
                        "rule": "SP19",
                        "file": rel,
                        "message": f"metadata.version is {meta.get('version')}, installation .agents/VERSION is {expected_fw}",
                    })
                origin = meta.get("origin", "")
                if not self_mode and not allow_framework_author and "dmitrii gradov" in origin.casefold():
                    findings.append({
                        "level": "FAIL",
                        "rule": "SP25/V12",
                        "file": rel,
                        "message": "metadata.origin credits framework author on agent-built skill; name the actual author",
                    })

                body_lines = body.splitlines()
                un_fenced = strip_fenced_blocks(body_lines, start_line=body_start_line)
                if len(text.splitlines()) > 500:
                    findings.append({"level": "WARN", "rule": "S12", "file": rel, "message": f"SKILL.md exceeds 500 lines ({len(text.splitlines())})"})
                h1s = [l for _, l in un_fenced if l.startswith("# ")]
                if not h1s or not h1s[0].startswith("# [S-A] "):
                    findings.append({"level": "FAIL", "rule": "SP24", "file": rel, "message": "SKILL.md H1 must start with '# [S-A] '"})
                else:
                    skill_h1 = h1s[0]

                h2s = [(ln, l[3:].strip()) for ln, l in un_fenced if l.startswith("## ")]
                h2_names = [h for _, h in h2s]
                for req_h in S4_SKILL_REQUIRED:
                    if req_h not in h2_names:
                        findings.append({"level": "FAIL", "rule": "S4/V3", "file": rel, "message": f"Missing required section '## {req_h}'"})
                order_idx = -1
                for ln, h in h2s:
                    if h not in S4_ORDER:
                        findings.append({"level": "WARN", "rule": "S4", "file": f"{rel}:{ln}", "message": f"Unexpected H2 section '## {h}'"})
                    else:
                        idx = S4_ORDER.index(h)
                        if idx < order_idx:
                            findings.append({"level": "FAIL", "rule": "S4", "file": f"{rel}:{ln}", "message": f"Section '## {h}' is out of S4 order"})
                        order_idx = idx

                # V5 word counts in MUST and STEPS + S6 REFERENCES fallback
                cur_sec: str | None = None
                for ln, l in un_fenced:
                    if l.startswith("## "):
                        cur_sec = l[3:].strip()
                        continue
                    if cur_sec in ("MUST", "STEPS") and re.match(r"^\s*(?:-\s|\d+\.\s)", l):
                        wc = len(re.findall(r"\S+", l))
                        if wc > 40:
                            findings.append({
                                "level": "FAIL",
                                "rule": "V5/S5.3",
                                "file": f"{rel}:{ln}",
                                "message": f"{cur_sec} item has {wc} words (hard cap 40)",
                            })
                        elif wc > 25:
                            findings.append({
                                "level": "WARN",
                                "rule": "V5/S5.3",
                                "file": f"{rel}:{ln}",
                                "message": f"{cur_sec} item has {wc} words (target <=25)",
                            })
                    elif cur_sec == "REFERENCES" and re.match(r"^\s*-\s", l):
                        if "if missing" not in l.casefold():
                            findings.append({
                                "level": "FAIL",
                                "rule": "V4/S6",
                                "file": f"{rel}:{ln}",
                                "message": "REFERENCES entry lacks 'If missing:' fallback",
                            })

                # V3 B9 example framework version guard
                if expected_fw:
                    for ln, l in enumerate(text.splitlines(), 1):
                        m_b9 = B9_VER_RE.search(l)
                        if m_b9:
                            found_v = m_b9.group(1).strip()
                            if found_v != expected_fw and "<" not in found_v:
                                findings.append({
                                    "level": "FAIL",
                                    "rule": "V3/B9",
                                    "file": f"{rel}:{ln}",
                                    "message": f"B9 example uses Framework [{found_v}] but .agents/VERSION is [{expected_fw}]",
                                })

        elif path.suffix.lower() == ".md":
            parsed = parse_frontmatter(text)
            if parsed is None:
                findings.append({"level": "FAIL", "rule": "S2/SP19", "file": rel, "message": "Missing S2 frontmatter passport"})
            else:
                top, _, keys_order, body, _ = parsed
                if tuple(keys_order) != S2_FIELDS:
                    findings.append({
                        "level": "FAIL",
                        "rule": "S2/SP19",
                        "file": rel,
                        "message": f"S2 passport fields must match order {list(S2_FIELDS)}, got {keys_order}",
                    })
                if top.get("scope") != "skill":
                    findings.append({"level": "FAIL", "rule": "SP19", "file": rel, "message": f"Auxiliary package .md must have scope: skill (got '{top.get('scope', '')}')"})
                origin = top.get("origin", "")
                if not self_mode and not allow_framework_author and "dmitrii gradov" in origin.casefold():
                    findings.append({
                        "level": "FAIL",
                        "rule": "SP25/V12",
                        "file": rel,
                        "message": "origin credits framework author on agent-built file; name the actual author",
                    })
                if path == readme_path:
                    h1s = [l for _, l in strip_fenced_blocks(body.splitlines()) if l.startswith("# ")]
                    if not h1s or not h1s[0].startswith("# [S-A] "):
                        findings.append({"level": "FAIL", "rule": "SP24", "file": rel, "message": "README.md H1 must start with '# [S-A] '"})
                    else:
                        readme_h1 = h1s[0]

        elif path == openai_yaml:
            for key in ("interface:", "display_name:", "short_description:", "default_prompt:"):
                if key not in text:
                    findings.append({"level": "FAIL", "rule": "SP23", "file": rel, "message": f"agents/openai.yaml missing required key '{key}'"})
            if "[S-A]" not in text:
                findings.append({"level": "FAIL", "rule": "SP23", "file": rel, "message": "agents/openai.yaml display_name must include [S-A]"})

        elif path.suffix.lower() == ".py":
            st = check_python_script(path, rel, text, sibling_modules, self_mode, allow_framework_author, findings, allowed_imports)
            if st["uses_state"]:
                uses_state = True

    if skill_h1 and readme_h1 and skill_h1 != readme_h1:
        findings.append({
            "level": "WARN",
            "rule": "SP24",
            "file": "README.md",
            "message": "README H1 differs from SKILL.md H1",
        })

    # V8 state-schema.md check
    if (cumulative or uses_state) and not (package_dir / "references" / "state-schema.md").is_file():
        findings.append({
            "level": "FAIL",
            "rule": "V8",
            "file": "references/state-schema.md",
            "message": "Stateful/cumulative skill must include references/state-schema.md",
        })

    # V9 unittest companion check for packages with scripts
    test_dirs = find_test_dirs(run_dir, package_dir)
    script_cases = []
    if run_dir is not None and (run_dir / "tests" / "cases").is_dir():
        for case_json in sorted((run_dir / "tests" / "cases").glob("*/case.json")):
            if case_json.parent.name.startswith(("_", ".")):
                continue
            try:
                if json.loads(case_json.read_text(encoding="utf-8-sig")).get("type") == "script":
                    script_cases.append(case_json)
            except (OSError, ValueError):
                continue
    if script_files and not test_dirs and not script_cases and self_mode:
        findings.append({
            "level": "WARN",
            "rule": "V9",
            "file": "scripts/",
            "message": "Skill Machine's own program is tested outside the package (system-projects/skill-machine/tests, tooling/tests in the source repository)",
        })
    elif script_files and not test_dirs and not script_cases:
        findings.append({
            "level": "FAIL",
            "rule": "V9",
            "file": "tests/",
            "message": "Package ships script(s) under scripts/ but the run has no script cases (tests/cases/*/case.json) and no unittest suite (tests/test_*.py)",
        })

    # Run-folder checks (only when run folder target is explicitly checked): SM7, V10, S10, SP8
    revision_hashes: dict[str, str] = {}
    if is_run_target and run_dir is not None:
        revs_dir = run_dir / "revisions"
        if revs_dir.is_dir():
            seen_hashes: dict[str, str] = {}
            for draft in sorted((d for d in revs_dir.iterdir() if d.is_dir()), key=draft_sort_key):
                pkg = draft if (draft / "SKILL.md").is_file() else next(
                    (d for d in sorted(draft.iterdir()) if d.is_dir() and (d / "SKILL.md").is_file()), None
                )
                if pkg is None:
                    continue
                digest = revision_hash(pkg)
                revision_hashes[draft.name] = digest
                if digest in seen_hashes:
                    findings.append({
                        "level": "FAIL",
                        "rule": "SM7/V12",
                        "file": f"revisions/{draft.name}",
                        "message": f"Revision {draft.name} is byte-identical to {seen_hashes[digest]} (possible in-place mutation)",
                    })
                else:
                    seen_hashes[digest] = draft.name

        for rpath in sorted(run_dir.rglob("*")):
            if not rpath.is_file() or "__pycache__" in rpath.parts:
                continue
            rrel = rpath.relative_to(run_dir).as_posix()
            if INSTALL_ROOT is not None and rpath.is_relative_to(INSTALL_ROOT):
                if len(rpath.relative_to(INSTALL_ROOT).as_posix()) > 200:
                    findings.append({"level": "WARN", "rule": "SP8", "file": rrel, "message": "Run-folder path exceeds 200 characters"})
            if rpath.parent == run_dir and rpath.suffix.lower() == ".md":
                rtext = check_encoding(rpath, rrel, findings)
                if rtext is not None:
                    check_links(rpath, run_dir, rtext, findings)
            elif rpath.suffix.lower() == ".json" and "originals" not in rpath.parts:
                check_encoding(rpath, rrel, findings)

    fail_count = sum(1 for f in findings if f["level"] == "FAIL")
    warn_count = sum(1 for f in findings if f["level"] == "WARN")
    status = "FAIL" if fail_count else "PASS"
    return {
        "command": "check",
        "status": status,
        "target": str(target.resolve()),
        "package": str(package_dir),
        "run_dir": str(run_dir) if run_dir else None,
        "package_sha256": revision_hash(package_dir),
        "revision_hashes": revision_hashes,
        "counts": {"FAIL": fail_count, "WARN": warn_count, "V11_HITS": len(boundary_hits)},
        "dependencies": [r["spec"] for r in requirements],
        "findings": findings,
        "v11_boundaries": boundary_hits,
    }


def verdict(statuses: list[str]) -> str:
    if not statuses or "ERROR" in statuses:
        return "ERROR"
    return "FAIL" if "FAIL" in statuses else "PASS"


def run_unittest_dir(test_dir: Path, package_dir: Path | None, work: Path) -> dict[str, Any]:
    work.mkdir(parents=True, exist_ok=True)
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH") if k in os.environ}
    env.update(TEMP=str(work), TMP=str(work), TMPDIR=str(work), PYTHONUTF8="1")
    extra_paths = [str(test_dir)]
    if package_dir is not None:
        extra_paths.append(str(package_dir))
        if (package_dir / "scripts").is_dir():
            extra_paths.append(str(package_dir / "scripts"))
    bootstrap = (
        "import sys, unittest; "
        f"sys.path[:0] = {extra_paths!r}; "
        f"suite = unittest.defaultTestLoader.discover(start_dir={str(test_dir)!r}, pattern='test_*.py'); "
        "res = unittest.TextTestRunner(verbosity=2).run(suite); "
        "sys.exit(0 if (res.wasSuccessful() and res.testsRun > 0) else 1)"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", bootstrap],
            cwd=work, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=120,
        )
        output = (proc.stdout + "\n" + proc.stderr).strip()
        match = re.search(r"Ran (\d+) test", output)
        tests_run = int(match.group(1)) if match else 0
        status = "PASS" if proc.returncode == 0 and tests_run > 0 else "FAIL"
        return {
            "test_dir": str(test_dir),
            "status": status,
            "tests_run": tests_run,
            "returncode": proc.returncode,
            "output_tail": output[-1200:],
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"test_dir": str(test_dir), "status": "ERROR", "error": str(exc)}


def run_universal_test_suite(targets: list[Path]) -> int:
    scratch = core.work_root()
    scratch.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="sm-test-", dir=scratch))
    started = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []

    for idx, raw_target in enumerate(targets, 1):
        resolved = raw_target.resolve()
        item: dict[str, Any] = {"target": str(resolved), "suites": []}
        try:
            if resolved.is_dir() and any(resolved.glob("test_*.py")) and not (resolved / "SKILL.md").is_file():
                suite_res = run_unittest_dir(resolved, None, root / str(idx))
                item["suites"].append(suite_res)
                item["status"] = suite_res["status"]
            else:
                run_dir, package_dir, _ = resolve_target(resolved)
                digest_before = revision_hash(package_dir)
                item["package"] = str(package_dir)
                item["package_sha256"] = digest_before
                test_dirs = find_test_dirs(run_dir, package_dir)
                if not test_dirs:
                    item["status"] = "FAIL"
                    item["error"] = "No unittest suite (tests/test_*.py) found for target"
                else:
                    for s_idx, tdir in enumerate(test_dirs, 1):
                        item["suites"].append(run_unittest_dir(tdir, package_dir, root / f"{idx}-{s_idx}"))
                    if revision_hash(package_dir) != digest_before:
                        raise ValueError("Package changed during unittest run")
                    item["status"] = verdict([s["status"] for s in item["suites"]])
        except (OSError, ValueError) as exc:
            item["status"] = "ERROR"
            item["error"] = str(exc)
        results.append(item)

    overall = verdict([r["status"] for r in results])
    summary = {
        "test": "unittest",
        "started_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "status": overall,
        "targets": results,
    }
    target_file = root / "test-summary.json"
    tmp_file = target_file.with_suffix(".tmp")
    tmp_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp_file.replace(target_file)

    for item in results:
        print(f"{item['status']}  {ascii_safe(item['target'])}")
        if "error" in item:
            print(f"  {ascii_safe(item['error'])}")
        for suite in item["suites"]:
            tests_run = suite.get("tests_run", 0)
            print(f"  {suite['status']:<5} {ascii_safe(suite['test_dir'])} (tests_run={tests_run})")
            if suite["status"] != "PASS" and suite.get("output_tail"):
                for line in suite["output_tail"].splitlines()[-10:]:
                    print(f"    {ascii_safe(line)}")
    print(f"{overall}  |  {ascii_safe(str(target_file))}")
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[overall]


def previous_draft_package(package: Path) -> Path | None:
    """Package of draft-(N-1) next to a draft-N package (revisions/draft-N/<slug>/ or revisions/draft-N/), if it exists."""
    nested = re.match(r"^draft-(\d+)$", package.parent.name)
    flat = re.match(r"^draft-(\d+)$", package.name)
    if nested:
        cand = package.parent.parent / f"draft-{int(nested.group(1)) - 1}" / package.name
    elif flat:
        cand = package.parent / f"draft-{int(flat.group(1)) - 1}"
    else:
        return None
    return cand if (cand / "SKILL.md").is_file() else None


def v11_key(hit: dict[str, Any]) -> tuple[str, str, str]:
    """Identity of a V11 hit without its line number, so moved lines are not reported as new."""
    return (hit["file"].rsplit(":", 1)[0], hit["keyword"], hit["snippet"])


REQ_LINE_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[A-Za-z0-9,._-]+\])?==([A-Za-z0-9._+!-]+)$")


def norm_dist(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).casefold()


def parse_requirements(package_dir: Path, findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read <package>/requirements.txt. Every line must be pinned 'name==version'. A trailing '# import: a, b'
    names the import(s) when they differ from the distribution name. Returns [{name, spec, imports}]."""
    path = package_dir / "requirements.txt"
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        body, _, comment = raw.partition("#")
        body = body.strip()
        if not body:
            continue
        m = REQ_LINE_RE.match(body)
        if not m:
            findings.append({"level": "FAIL", "rule": "S9-deps", "file": f"requirements.txt:{lineno}",
                             "message": f"Dependency is not pinned to one version: {ascii_safe(body)} (use name==version)"})
            continue
        imports = {norm_dist(m.group(1))}
        cm = re.match(r"^\s*import:\s*(.+)$", comment.strip())
        if cm:
            imports = {norm_dist(x.strip()) for x in cm.group(1).split(",") if x.strip()}
        out.append({"name": norm_dist(m.group(1)), "spec": body, "imports": imports})
    return out


def approved_dependencies(run_dir: Path | None) -> frozenset[str]:
    """Distribution names the owner approved in brief.md, section '## Dependencies' (bullets; 'none' means none)."""
    if run_dir is None or not (run_dir / "brief.md").is_file():
        return frozenset()
    from smlib import core
    body = core.md_sections(core.read_text(run_dir / "brief.md")).get("Dependencies", "")
    names = set()
    for item in core.md_bullets(body):
        m = re.match(r"^`?([A-Za-z_][A-Za-z0-9_.-]*)", item.strip())
        if m and m.group(1).casefold() not in {"none", "no", "todo"}:
            names.add(norm_dist(m.group(1).split("==")[0]))
    return frozenset(names)


def check_for_gate(package: Path) -> dict[str, Any]:
    """Checker wired into the build gate: the package check plus 'every pinned dependency is approved by the owner in the brief'."""
    run_dir, package_dir, _ = resolve_target(package)
    report = check_target(package)
    approved = approved_dependencies(run_dir)
    for req in parse_requirements(package_dir, []):
        if req["name"] not in approved:
            report["findings"].append({"level": "FAIL", "rule": "S9-deps", "file": "requirements.txt",
                                       "message": f"Dependency {ascii_safe(req['spec'])} is not approved by the owner in brief.md Dependencies"})
    report["counts"]["FAIL"] = sum(1 for f in report["findings"] if f["level"] == "FAIL")
    report["status"] = "FAIL" if report["counts"]["FAIL"] else "PASS"
    return report


def cmd_check(args: argparse.Namespace) -> int:
    try:
        report = check_target(
            args.target,
            self_mode=args.self_mode,
            cumulative=args.cumulative,
            allow_framework_author=args.allow_framework_author,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR: {ascii_safe(str(exc))}", file=sys.stderr)
        return 2

    if args.as_json:
        print(ascii_safe(json.dumps(report, ensure_ascii=False, indent=2)))
    else:
        print(f"CHECK {report['status']}  {ascii_safe(report['package'])}")
        print(f"  sha256: {report['package_sha256']}")
        if report.get("dependencies"):
            print(f"  dependencies: {ascii_safe(', '.join(report['dependencies']))}")
        print(
            f"  counts: FAIL={report['counts']['FAIL']} "
            f"WARN={report['counts']['WARN']} V11_HITS={report['counts']['V11_HITS']}"
        )
        for f in report["findings"]:
            print(f"  [{f['level']}] {f['rule']} {ascii_safe(f['file'])}: {ascii_safe(f['message'])}")
        hits = report["v11_boundaries"]
        prev = previous_draft_package(Path(report["package"]))
        if hits and prev is not None:
            try:
                prev_report = check_target(prev, self_mode=args.self_mode, allow_framework_author=args.allow_framework_author)
                seen = {v11_key(h) for h in prev_report["v11_boundaries"]}
            except (OSError, ValueError):
                seen = set()
            new_hits = [h for h in hits if v11_key(h) not in seen]
            label = prev.parent.name if prev.parent.name.startswith("draft-") else prev.name
            print(f"  V11 boundary hits: {len(hits)} ({len(hits) - len(new_hits)} unchanged since {label}, {len(new_hits)} new)")
            hits = new_hits
        elif hits:
            print(f"  V11 boundary hits: {len(hits)} (no previous draft to compare)")
        else:
            print("  V11 boundary hits: none")
        for hit in hits:
            print(f"    - {ascii_safe(hit['file'])} | {hit['keyword']} | {hit['boundary']} | {hit['snippet']}")
    return 0 if report["status"] == "PASS" else 1


def main() -> int:
    # other smlib modules are imported per command, so check works even if one of them is broken

    parser = argparse.ArgumentParser(
        description="Soyuz-Apollo Skill Machine: drive a skill run stage by stage (new, next, done), probe links, test, promote, manual test, check packages."
    )
    parser.add_argument("--version", action="version", version=f"sm.py {core.RUNTIME}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="Start a run from templates, or adopt an existing run folder for a service cycle.")
    p_new.add_argument("slug")
    p_new.add_argument("--kind", choices=list(core.KINDS), default="new")
    p_new.add_argument("--target", help="trial, library, project:<name> or system")
    p_new.add_argument("--research", action="store_true", default=None, help="Service run: include the research stage")
    p_new.add_argument("--brainstorm", action="store_true", help="Discuss the skill before starting the brief")

    p_next = sub.add_parser("next", help="Print what to do now in a run.")
    p_next.add_argument("slug")

    p_done = sub.add_parser("done", help="Check the gate of the current stage and move on if it passes.")
    p_done.add_argument("slug")
    p_done.add_argument("--owner", help="The owner's exact words at a stop")
    p_done.add_argument("--result", choices=["pass", "fail"], help="Owner's manual test result")

    sub.add_parser("status", help="List all runs and their stages.")

    p_probe = sub.add_parser("probe", help="Fetch real facts for candidate links and record receipts.")
    p_probe.add_argument("slug")
    p_probe.add_argument("urls", nargs="+")
    p_probe.add_argument("--json", dest="as_json", action="store_true")

    p_promote = sub.add_parser("promote", help="Show the install plan; with --apply, install the verified draft.")
    p_promote.add_argument("slug")
    p_promote.add_argument("--to", help="library, project:<name> or system (default: the brief target)")
    p_promote.add_argument("--apply", action="store_true")
    p_promote.add_argument("--plan", dest="plan_hash")
    p_promote.add_argument("--owner", help="The owner's words naming the install")

    p_retire = sub.add_parser("retire", help="Plan retirement of a library skill; apply needs its plan and owner words.")
    p_retire.add_argument("slug")
    p_retire.add_argument("--apply", action="store_true")
    p_retire.add_argument("--plan", dest="plan_hash")
    p_retire.add_argument("--owner")

    p_manual = sub.add_parser("manual-test", help="Write the owner's manual test instruction for the current draft.")
    p_manual.add_argument("slug")
    p_manual.add_argument("--lang", choices=["ru", "en"], default="ru")
    p_manual.add_argument("--force", action="store_true")

    p_check = sub.add_parser("check", help="Run automated S2/S3/S4/S6/S9/S10/SP/V3-V12/SM7 checks on a package or run folder.")
    p_check.add_argument("target", type=Path, help="Package directory (with SKILL.md) or run folder (runs/<slug>)")
    p_check.add_argument("--self", dest="self_mode", action="store_true", help="Check Skill Machine itself (skips V6 and allows framework author)")
    p_check.add_argument("--cumulative", action="store_true", help="Require references/state-schema.md (V8)")
    p_check.add_argument("--allow-framework-author", action="store_true", help="Allow framework author in origin field")
    p_check.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")

    p_test = sub.add_parser("test", help="Run the test block of a run (slug), or unittest suites of package/run paths.")
    p_test.add_argument("targets", nargs="+", metavar="SLUG_OR_PATH", help="A run slug, or package dirs / run folders / tests dirs")
    p_test.add_argument("--draft", type=int, help="Draft number (slug mode; default: current)")
    p_test.add_argument("--resume", help="Slug mode, after STOP: the owner's words on how to continue")


    args = parser.parse_args()
    try:
        if args.command == "new":
            from smlib import run
            return run.cmd_new(args.slug, kind=args.kind, target=args.target, research=args.research,
                               brainstorm=args.brainstorm)
        if args.command == "next":
            from smlib import run
            return run.cmd_next(args.slug)
        if args.command == "done":
            from smlib import run
            return run.cmd_done(args.slug, owner=args.owner, result=args.result, checker=check_for_gate)
        if args.command == "status":
            from smlib import run
            return run.cmd_status()
        if args.command == "probe":
            from smlib import probe
            return probe.cmd_probe(args.slug, args.urls, as_json=args.as_json)
        if args.command == "promote":
            from smlib import promote
            return promote.cmd_promote(args.slug, to=args.to, apply=args.apply, plan_hash=args.plan_hash, owner=args.owner)
        if args.command == "retire":
            from smlib import promote
            return promote.cmd_retire(args.slug, apply=args.apply, plan_hash=args.plan_hash, owner=args.owner)
        if args.command == "manual-test":
            from smlib import manual
            return manual.cmd_manual_test(args.slug, lang=args.lang, force=args.force)
        if args.command == "check":
            return cmd_check(args)
        if args.command == "test":
            first = args.targets[0]
            if len(args.targets) == 1 and core.SLUG_RE.match(first) and not Path(first).exists():
                from smlib import testkit
                kwargs = {"draft": args.draft}
                if args.resume:
                    kwargs["resume"] = args.resume
                return testkit.cmd_test_slug(first, **kwargs)
            paths = [Path(t) for t in args.targets]
            return run_universal_test_suite(paths)
    except core.SmError as exc:
        print(f"REFUSED: {ascii_safe(str(exc))}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"ERROR: {ascii_safe(type(exc).__name__ + ': ' + str(exc))[:300]}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:
        print(f"ERROR: {ascii_safe(str(exc))}", file=sys.stderr)
        sys.exit(2)
