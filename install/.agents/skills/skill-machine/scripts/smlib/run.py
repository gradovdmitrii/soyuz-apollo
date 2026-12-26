"""
---
name: skill-machine-run
description: Run conductor of Skill Machine draft.8 for new, next, done and status.
type: script
inputs: run slug; kind, target, research and brainstorm flags for new; owner words and manual-test result for done; a checker callable for the build gate; trials/draft-N/trial.md (Label line and | Case | Verdict | Note | table) for the verify gate
outputs: ASCII console blocks; exit codes 0 ok, 1 gate failure or STOP, 2 refusal (SmError) or state mismatch
side_effects: creates runs/<slug>/ and production templates at the start of production; writes state.json, gate and check receipts; copies draft-(N-1) to draft-N when a new build starts
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
from typing import Any, Callable

from . import core, promote

SM = "python -B .agents/skills/skill-machine/scripts/sm.py"
OWNER_ARG = '--owner "<owner words>"'
RESUME_ARG = '--resume "<owner words>"'
TARGET_RE = re.compile(r"^(project:[a-z0-9]+(?:-[a-z0-9]+)*|system|library|trial)$")
TARGET_TODO = "TODO: trial, library, project:<kebab-name> or system"
CJK_RE = re.compile(r"[一-鿿]")
COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
SEPARATOR_CELL_RE = re.compile(r":?-{2,}:?")
LABEL_LINE_RE = re.compile(r"^[\s>*_-]*Label\s*:(.*)$", re.M | re.I)
TRIAL_LABELS = ("independent", "context-independent", "fixture")
VERDICTS = ("pass", "fail", "n/a")
# Note cells that do not give a reason for n/a.
PLACEHOLDER_NOTES = ("-", "--", "...", "?", "n/a", "na", "none", "no", "tbd", "todo", "skip", "skipped", "nothing", "no reason")
TRIAL_FORMAT = ("one line 'Label: independent|context-independent|fixture' and 'Session ID:' for separate trials, then one table | Case | Verdict | Note | "
                "with exactly one row per scenario case; Verdict is pass, fail or n/a (n/a needs the reason in Note); "
                "SKIP is not proof")
MISMATCH_MSG = "STATE MISMATCH: state.json or receipts.jsonl was edited by hand. Report to the owner."
BRIEF_REQUIRED: dict[str, tuple[str, ...]] = {
    "new": ("Outcome", "Sample input", "Class", "Capabilities", "Invocation", "Target"),
    "light": ("Outcome", "Sample input", "Class", "Capabilities", "Invocation", "Target"),
    "service": ("Outcome", "Target"),
}
SERVICE_OPTIONAL = ("Sample input", "Class", "Capabilities", "Invocation")
BRAINSTORM_TITLE = "## Brainstorm"
BRAINSTORM_PROMPTS = (
    ("Intent and constraints", "Describe the owner's goal and what the solution must avoid."),
    ("Alternatives", "Record the options discussed and what distinguishes them."),
    ("Decisions and open questions", "Record what the owner chose and what remains open."),
)
RESEARCH_SECTIONS = ("Queries", "Candidates", "Borrowed", "Battle scars", "Recommendation")
EXPECT_KEYS = ("exit", "stdout_contains", "stdout_not_contains", "files")
FROZEN_STAGES = ("install", "manual-test")
# run folder name -> template folder (core file names must be kebab-case; "_" marks an example in a run)
EXAMPLE_CASES = {"_example-script": "example-script", "_example-scenario": "example-scenario"}
MAX_GATE_ERRORS = 20
MAX_CHECK_ERRORS = 10
MIN_SCRIPT_CASES = 3

Checker = Callable[[Path], dict[str, Any]]


# ---------- small helpers ----------

def _say(text: str = "") -> None:
    print(core.ascii_safe(text))


def _rel(path: Path) -> str:
    """Path as the agent types it from the installation root (posix); absolute if outside it."""
    try:
        return path.resolve().relative_to(core.install_root()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _strip_comments(text: str) -> str:
    return COMMENT_RE.sub("", text)


def _read_md(path: Path) -> str | None:
    """File text without HTML comments, or None if the file is missing."""
    return _strip_comments(core.read_text(path)) if path.is_file() else None


def _first_value(body: str) -> str:
    """First non-empty line of a section, without a list marker or backticks."""
    for line in body.split("\n"):
        value = re.sub(r"^[-*]\s+", "", line.strip()).strip().strip("`").strip()
        if value:
            return value
    return ""


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _clean_cell(text: str) -> str:
    """Cell or value without surrounding spaces, backticks and markdown emphasis."""
    return text.strip().strip("`*_ ").strip()


def _todo_hits(text: str) -> list[str]:
    """Placeholder lines: 'TODO:' lines (core.todo_lines) plus table rows with a cell that starts with 'TODO:'."""
    hits = core.todo_lines(text)
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("|") and any(_clean_cell(c).startswith("TODO:") for c in stripped.strip("|").split("|")):
            hits.append(stripped)
    return hits


def _todo_error(name: str, text: str, what: str) -> str | None:
    hits = _todo_hits(text)
    if not hits:
        return None
    return f"{name} still has TODO lines: {what} ({len(hits)} left, first: {hits[0][:80]})"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _brief_sections(slug: str) -> dict[str, str]:
    text = _read_md(core.run_dir(slug) / "brief.md")
    return core.md_sections(text) if text is not None else {}


def _has_basis(slug: str) -> bool:
    return bool(_brief_sections(slug).get("Basis", "").strip())


def _research_applies(state: dict[str, Any]) -> bool:
    return state["kind"] != "service" or bool(state.get("research"))


def _min_cases(kind: str) -> int:
    return 3 if kind == "light" else 5


def _min_queries(kind: str) -> int:
    return 1 if kind == "light" else 2


def _min_scars(kind: str) -> int:
    return 3 if kind == "light" else 5


def _owner_pause_research(slug: str, state: dict[str, Any]) -> bool:
    return state["kind"] == "new" and not _has_basis(slug)


def _next_stage(state: dict[str, Any], stage: str) -> str:
    stages = core.run_stages(state)
    nxt = stages[stages.index(stage) + 1]
    if nxt == "research" and not _research_applies(state):
        nxt = "cases"
    if nxt == "install" and state.get("target") == "trial":
        nxt = "manual-test"
    return nxt


def _package_hash(slug: str, draft: int) -> str | None:
    pkg = core.draft_package(slug, draft)
    return core.tree_hash(pkg) if (pkg / "SKILL.md").is_file() else None


# ---------- state consistency ----------

def _receipt_lines(slug: str) -> list[str]:
    path = core.receipts_path(slug)
    return [ln for ln in core.read_text(path).splitlines() if ln.strip()] if path.is_file() else []


def _chain_records(slug: str) -> list[dict[str, Any]] | None:
    """Parsed receipts, or None if a line does not parse or does not store the hash of the line before it."""
    records: list[dict[str, Any]] = []
    prev: str | None = None
    for line in _receipt_lines(slug):
        try:
            record = json.loads(line)
        except ValueError:
            return None
        if not isinstance(record, dict) or record.get("prev") != prev:
            return None
        prev = core.sha256_bytes(line.encode("utf-8"))
        records.append(record)
    return records


def _chain_facts(records: list[dict[str, Any]], first_draft: int) -> dict[str, Any]:
    """What state.json must agree with, read from the receipts alone.

    move: the last gate receipt that moved the run (None if there is none).
    fail_streak: failed test runs on the current draft since its last PASS test, resume or draft change
    (the testkit rule: a test of another draft does not count).
    verified: (verified_hash, verified_cases_hash) of the last verify PASS on the current draft, (None, None)
    before it or after a draft change, or None if that gate receipt predates these fields (not checked).
    """
    gates = [r for r in records if r.get("kind") == "gate"]
    draft = gates[0].get("draft", first_draft) if gates else first_draft
    move: dict[str, Any] | None = None
    streak = 0
    verified: tuple[Any, Any] | None = (None, None)
    for record in records:
        kind = record.get("kind")
        if kind == "test" and record.get("draft") == draft:
            streak = 0 if record.get("status") == "PASS" else streak + 1
        elif kind == "resume":
            streak = 0
        elif kind == "gate":
            if record.get("stage") == "verify" and record.get("result") == "PASS":
                if "verified_hash" in record:
                    verified = (record.get("verified_hash"), record.get("verified_cases_hash"))
                else:
                    verified = None
            if record.get("to"):
                move = record
                to_draft = record.get("to_draft", draft)
                if to_draft != draft:
                    draft, streak, verified = to_draft, 0, (None, None)
    return {"move": move, "fail_streak": streak, "verified": verified}


def _state_consistent(slug: str, state: dict[str, Any]) -> bool:
    """True if state.receipts matches the file, every line stores the hash of the line before it,
    stage/draft match the last gate transition (or the recorded entry stage), and the
    state-only fields fail_streak, verified_hash and verified_cases_hash match what the receipts imply."""
    if not core.receipts_consistent(slug, state):
        return False
    records = _chain_records(slug)
    if records is None:
        return False
    brainstorm_started = False
    for receipt in records:
        if receipt.get("kind") == "brainstorm-start":
            brainstorm_started = True
        elif receipt.get("kind") == "gate" and receipt.get("result") == "SERVICE":
            brainstorm_started = receipt.get("to") == core.BRAINSTORM
    if brainstorm_started != (state.get(core.BRAINSTORM) is True):
        return False
    facts = _chain_facts(records, state["draft"])
    move = facts["move"]
    if move is None:
        if state["stage"] != core.run_stages(state)[0]:
            return False
    elif move.get("to") != state["stage"] or move.get("to_draft", state["draft"]) != state["draft"]:
        return False
    streak = state.get("fail_streak") or 0
    if not _is_int(streak) or streak != facts["fail_streak"]:
        return False
    verified = facts["verified"]
    if verified is not None and (state.get("verified_hash"), state.get("verified_cases_hash")) != verified:
        return False
    return True


def _load(slug: str) -> dict[str, Any]:
    """State checked by core.validated_state (the shared validator), then by the receipt chain, the last gate move
    and the state-only fields the receipts imply (fail_streak, verified hashes)."""
    state = core.validated_state(slug)
    if not _state_consistent(slug, state):
        raise core.SmError(MISMATCH_MSG)
    return state


def _runtime_warning(state: dict[str, Any]) -> str | None:
    started = state.get("runtime") or "unknown"
    if started == core.RUNTIME:
        return None
    return f"WARNING: runtime mismatch: run started with {started}, sm.py is {core.RUNTIME}"


# ---------- cases ----------

def _load_case(case_dir: Path) -> tuple[dict[str, Any] | None, str | None]:
    path = case_dir / "case.json"
    if not path.is_file():
        return None, "no case.json"
    try:
        data = json.loads(core.read_text(path))
    except ValueError as exc:
        return None, f"case.json is not valid JSON ({exc})"
    if not isinstance(data, dict):
        return None, "case.json must be a JSON object"
    return data, None


def _has_files(folder: Path) -> bool:
    return folder.is_dir() and any(p.is_file() for p in folder.rglob("*"))


def _case_errors(case_dir: Path) -> list[str]:
    name = case_dir.name
    data, err = _load_case(case_dir)
    if data is None:
        return [f"case {name}: {err}"]
    ctype = data.get("type")
    if ctype not in ("script", "scenario"):
        return [f"case {name}: type must be 'script' or 'scenario'"]
    errs: list[str] = []
    if not _nonempty_str(data.get("why")):
        errs.append(f"case {name}: 'why' is empty")
    if ctype == "scenario":
        if not _nonempty_str(data.get("prompt")):
            errs.append(f"case {name}: 'prompt' is empty")
        check = data.get("check")
        if not (isinstance(check, list) and check and all(_nonempty_str(c) for c in check)):
            errs.append(f"case {name}: 'check' must be a non-empty list of strings")
        return errs
    cmd = data.get("cmd")
    if not (isinstance(cmd, list) and cmd and all(_nonempty_str(c) for c in cmd)):
        errs.append(f"case {name}: 'cmd' must be a non-empty list of strings")
    timeout = data.get("timeout")
    if timeout is not None and not (_is_int(timeout) and timeout > 0):
        errs.append(f"case {name}: 'timeout' must be a positive integer (seconds)")
    expect = data.get("expect")
    if not isinstance(expect, dict) or not expect:
        errs.append(f"case {name}: 'expect' must be an object with {', '.join(EXPECT_KEYS)}")
        return errs
    unknown = sorted(set(expect) - set(EXPECT_KEYS))
    if unknown:
        errs.append(f"case {name}: unknown expect key(s) {', '.join(unknown)}; allowed: {', '.join(EXPECT_KEYS)}")
    if "exit" in expect and not _is_int(expect["exit"]):
        errs.append(f"case {name}: expect.exit must be an integer")
    for key in ("stdout_contains", "stdout_not_contains"):
        if key in expect and not (isinstance(expect[key], list) and all(isinstance(s, str) for s in expect[key])):
            errs.append(f"case {name}: expect.{key} must be a list of strings")
    if "files" in expect and not isinstance(expect["files"], bool):
        errs.append(f"case {name}: expect.files must be true or false")
    if expect.get("files") is True and not _has_files(case_dir / "expected"):
        errs.append(f"case {name}: expect.files is true but expected/ has no files")
    return errs


def _cases_by_type(slug: str, ctype: str) -> list[str]:
    names = []
    for case_dir in core.list_cases(slug):
        data, _ = _load_case(case_dir)
        if data is not None and data.get("type") == ctype:
            names.append(case_dir.name)
    return names


# ---------- gates ----------

def _gate_brainstorm(slug: str, owner: str | None) -> tuple[list[str], dict[str, Any]]:
    journal = _read_md(core.run_dir(slug) / "journal.md") or ""
    section = core.md_sections(journal).get(BRAINSTORM_TITLE.removeprefix("## "), "")
    notes = core.md_sections(re.sub(r"(?m)^### ", "## ", section))
    errors = [f"journal.md: Brainstorm needs '{heading}' (write 'none' if appropriate)"
              for heading, _ in BRAINSTORM_PROMPTS
              if not notes.get(heading) or core.has_todo(notes[heading])]
    if not owner:
        errors.append(f"the owner's instruction to start the brief is required: {SM} done {slug} {OWNER_ARG}")
    return errors, {}


def _gate_brief(slug: str, state: dict[str, Any], owner: str | None) -> tuple[list[str], dict[str, Any]]:
    text = _read_md(core.run_dir(slug) / "brief.md")
    if text is None:
        return [f"no brief.md in {_rel(core.run_dir(slug))}/"], {}
    errs: list[str] = []
    todo = _todo_error("brief.md", text, "fill or delete them")
    if todo:
        errs.append(todo)
    sections = core.md_sections(text)
    for name in BRIEF_REQUIRED[state["kind"]]:
        if name not in sections:
            errs.append(f"brief.md: missing section '## {name}'")
        elif not sections[name]:
            errs.append(f"brief.md: section '{name}' is empty")
    if state["kind"] != "service" and sections.get("Capabilities") and not core.md_bullets(sections["Capabilities"]):
        errs.append("brief.md: Capabilities needs at least one '- ' bullet")
    updates: dict[str, Any] = {}
    target = _first_value(sections.get("Target", ""))
    if target and not core.has_todo(target):
        if not TARGET_RE.match(target):
            errs.append(f"brief.md: Target must be trial, library, project:<kebab-name> or system, got '{target}'")
        elif state.get("target") and state["target"] != target:
            errs.append(f"brief.md: Target '{target}' differs from the run target '{state['target']}'")
        elif not state.get("target"):
            updates["target"] = target
    if not owner:
        errs.append(f"owner confirmation required: {SM} done {slug} {OWNER_ARG}")
    return errs, updates


def _table(body: str) -> tuple[list[str], list[list[str]]]:
    """Lower-cased header cells and data rows of the first markdown table in body."""
    for line in body.split("\n"):
        if line.strip().startswith("|"):
            header = [c.strip().lower() for c in line.strip().strip("|").split("|")]
            return header, core.md_table(body)
    return [], []


def _queries_errors(body: str, need: int) -> list[str]:
    header, rows = _table(body)
    if not header:
        return ["research.md: Queries has no table (| # | Lang | Platform | Query | Result |)"]
    try:
        li, qi, ri = header.index("lang"), header.index("query"), header.index("result")
    except ValueError:
        return ["research.md: Queries table must keep the columns # | Lang | Platform | Query | Result"]
    errs: list[str] = []
    counts = {"en": 0, "zh": 0}
    for n, row in enumerate(rows, 1):
        cells = row + [""] * (len(header) - len(row))
        if not any(cells):
            continue
        lang, query, result = cells[li].lower(), cells[qi], cells[ri]
        if not query:
            errs.append(f"research.md: Queries row {n} has an empty Query")
            continue
        if not result:
            errs.append(f"research.md: Queries row {n} has an empty Result (write what you found; 'nothing found' is valid)")
        if lang.startswith("zh"):
            if CJK_RE.search(query):
                counts["zh"] += 1
            else:
                errs.append(f"research.md: Queries row {n} is zh but the query has no Chinese characters")
        elif lang.startswith("en"):
            counts["en"] += 1
    if counts["en"] < need:
        errs.append(f"research.md: {counts['en']} en queries, need {need}")
    if counts["zh"] < need:
        errs.append(f"research.md: {counts['zh']} zh queries in Chinese characters, need {need}")
    return errs


def _candidate_errors(slug: str, body: str) -> list[str]:
    probed = {core.norm_url(str(r.get("url", ""))) for r in core.find_receipts(slug, "probe")}
    missing: list[str] = []
    for raw in core.URL_RE.findall(body):
        url = core.norm_url(raw.rstrip(".,;:"))
        if url not in probed and url not in missing:
            missing.append(url)
    if not missing:
        return []
    return [f"Candidates without a probe receipt ({len(missing)}): run {SM} probe {slug} {' '.join(missing)}"]


def _gate_research(slug: str, state: dict[str, Any], owner: str | None) -> tuple[list[str], dict[str, Any]]:
    text = _read_md(core.run_dir(slug) / "research.md")
    if text is None:
        return [f"no research.md in {_rel(core.run_dir(slug))}/"], {}
    kind = state["kind"]
    errs: list[str] = []
    todo = _todo_error("research.md", text, "fill or delete them")
    if todo:
        errs.append(todo)
    sections = core.md_sections(text)
    for name in RESEARCH_SECTIONS:
        if name not in sections:
            errs.append(f"research.md: missing section '## {name}'")
    if "Queries" in sections:
        errs += _queries_errors(sections["Queries"], _min_queries(kind))
    if "Candidates" in sections:
        errs += _candidate_errors(slug, sections["Candidates"])
    if "Borrowed" in sections and not sections["Borrowed"]:
        errs.append("research.md: Borrowed is empty: note what you take from the best candidates")
    if "Battle scars" in sections:
        found = len(core.md_bullets(sections["Battle scars"]))
        if found < _min_scars(kind):
            errs.append(f"research.md: Battle scars has {found} bullets, need {_min_scars(kind)}")
    if "Recommendation" in sections and not sections["Recommendation"]:
        errs.append("research.md: Recommendation is empty")
    if _owner_pause_research(slug, state) and not owner:
        errs.append(f"owner choice of approach required (or a Basis in brief.md): {SM} done {slug} {OWNER_ARG}")
    return errs, {}


def _gate_cases(slug: str, state: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    need = _min_cases(state["kind"])
    cases = core.list_cases(slug)
    errs: list[str] = []
    if len(cases) < need:
        errs.append(f"need {need} cases in {_rel(core.cases_dir(slug))}/, found {len(cases)} (folders starting with '_' are examples)")
    for case_dir in cases:
        errs += _case_errors(case_dir)
    return errs, {}


def _gate_build(slug: str, state: dict[str, Any], checker: Checker | None) -> tuple[list[str], dict[str, Any]]:
    n = state["draft"]
    pkg = core.draft_package(slug, n)
    if not (pkg / "SKILL.md").is_file():
        return [f"no SKILL.md in {_rel(pkg)}/: write the package there"], {}
    if checker is None:
        return ["no checker wired"], {}
    report = checker(pkg)
    fails = [f for f in report.get("findings") or [] if f.get("level") == "FAIL"]
    status = "PASS" if report.get("status") == "PASS" and not fails else "FAIL"
    counts = report.get("counts") or {}
    core.append_receipt(slug, "check", {
        "draft": n,
        "package_hash": core.tree_hash(pkg),
        "status": status,
        "fail": int(counts.get("FAIL", len(fails))),
        "warn": int(counts.get("WARN", 0)),
    }, state)
    errs = [f"{f.get('rule', '?')} {f.get('file', '?')}: {f.get('message', '')}" for f in fails[:MAX_CHECK_ERRORS]]
    if len(fails) > MAX_CHECK_ERRORS:
        errs.append(f"... and {len(fails) - MAX_CHECK_ERRORS} more FAIL findings: run {SM} check {_rel(pkg)}")
    if status == "FAIL" and not errs:
        errs.append(f"check status {report.get('status')}: run {SM} check {_rel(pkg)}")
    return errs, {}


def _test_errors(slug: str, n: int, current: str) -> tuple[list[str], dict[str, Any] | None]:
    """Errors of the latest test receipt of draft-N (missing, not PASS, or stale) and that receipt."""
    tests = core.find_receipts(slug, "test", draft=n)
    if not tests:
        return [f"no test receipt for draft-{n}: run {SM} test {slug}"], None
    last = tests[-1]
    if last.get("status") != "PASS":
        return [f"last test run on draft-{n} is {last.get('status')}: fix the package, then run {SM} test {slug}"], last
    changed: list[str] = []
    for key, label, now in (("package_hash", "package", current),
                            ("cases_hash", "cases/expected/input", core.cases_hash(slug)),
                            ("runner_hash", "runner (sm.py test code)", core.runner_hash())):
        if last.get(key) is None:
            changed.append(f"{label} (not recorded in the receipt)")
        elif last[key] != now:
            changed.append(label)
    if changed:
        return [f"last test PASS on draft-{n} is stale: {', '.join(changed)} changed after it; "
                f"rerun {SM} test {slug}"], last
    return [], last


def _row_cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _trial_tables(text: str) -> tuple[list[tuple[list[str], list[list[str]]]], list[list[str]]]:
    """Every results table of trial.md (lower-cased header with Case and Verdict columns, and its data rows)
    and the cells of every other '|' line outside those tables."""
    tables: list[tuple[list[str], list[list[str]]]] = []
    other: list[list[str]] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        i += 1
        if not stripped.startswith("|"):
            continue
        header = [_clean_cell(c).lower() for c in _row_cells(stripped)]
        if "case" not in header or "verdict" not in header:
            other.append(_row_cells(stripped))
            continue
        rows: list[list[str]] = []
        while i < len(lines) and lines[i].strip().startswith("|"):
            cells = _row_cells(lines[i])
            i += 1
            if all(SEPARATOR_CELL_RE.fullmatch(c) for c in cells if c):
                continue  # separator row or empty row
            rows.append(cells)
        tables.append((header, rows))
    return tables, other


def _is_reason(note: str) -> bool:
    """True if a Note cell gives a reason: it has a letter or digit and is not a placeholder such as '-' or 'TBD'."""
    text = _clean_cell(note).lower().rstrip(".")
    return bool(re.search(r"[^\W_]", text)) and text not in PLACEHOLDER_NOTES


def _stray_verdict_errors(other: list[list[str]], known: set[str]) -> list[str]:
    """A '|' row outside the results table that names a case and a verdict: the gate would not read it."""
    errs: list[str] = []
    for cells in other:
        values = [_clean_cell(c) for c in cells]
        names = [v for v in values if v in known]
        if names and any(v.lower() in VERDICTS for v in values):
            errs.append(f"trial.md: a row outside the | Case | Verdict | Note | table gives case {names[0]} a verdict "
                        f"(| {' | '.join(cells)} |)"[:200] + ": keep every verdict in the one results table")
    return errs


def _trial_label_error(text: str) -> str | None:
    found = LABEL_LINE_RE.findall(text)
    if not found:
        return "trial.md: no 'Label:' line; write 'Label: independent|context-independent|fixture'"
    if len(found) > 1:
        return f"trial.md has {len(found)} 'Label:' lines: keep exactly one"
    value = _clean_cell(found[0])
    word = value.split()[0].lower() if value else ""
    if word not in TRIAL_LABELS:
        return f"trial.md: bad label '{value}': write exactly one of independent, context-independent, fixture"
    if word != "fixture":
        ids = re.findall(r"^[ \t]*Session ID:[ \t]*(.*)$", text, flags=re.I | re.M)
        ident = _clean_cell(ids[0]) if len(ids) == 1 else ""
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{2,127}", ident)
                or ident.lower() in {"todo", "none", "unknown", "placeholder", "fixture"}):
            return "trial.md: independent trial requires one real 'Session ID:' for the separate session or subagent"
    return None


def _trial_errors(slug: str, n: int) -> tuple[list[str], int]:
    """Errors of trials/draft-N/trial.md and the number of scenario cases with verdict pass."""
    path = core.run_dir(slug) / "trials" / f"draft-{n}" / "trial.md"
    text = _read_md(path)
    if text is None:
        return [f"no {_rel(path)}: run the blind trial and write it: {TRIAL_FORMAT}"], 0
    errs: list[str] = []
    todo = _todo_error("trial.md", text, "write the real results")
    if todo:
        errs.append(todo)
    label = _trial_label_error(text)
    if label:
        errs.append(label)
    scenarios = _cases_by_type(slug, "scenario")
    known = {d.name for d in core.list_cases(slug)}
    tables, other = _trial_tables(text)
    errs += _stray_verdict_errors(other, known)
    if not tables:
        if scenarios:
            errs.append(f"trial.md: no results table | Case | Verdict | Note | for scenario case(s): {', '.join(scenarios)}")
        return errs, 0
    if len(tables) > 1:
        errs.append(f"trial.md has {len(tables)} results tables (| Case | Verdict | Note |): keep exactly one table "
                    "with one row per scenario case; every row of every table is checked")
    if any("note" not in header for header, _ in tables):
        errs.append("trial.md: the results table needs the columns | Case | Verdict | Note |")
    seen: dict[str, int] = {}
    passed = 0
    for header, rows in tables:
        ci, vi = header.index("case"), header.index("verdict")
        ni = header.index("note") if "note" in header else None
        for row in rows:
            cells = row + [""] * (len(header) - len(row))
            name = _clean_cell(cells[ci])
            if not name:
                errs.append(f"trial.md: a row has an empty Case cell: | {' | '.join(row)} |"[:160])
                continue
            seen[name] = seen.get(name, 0) + 1
            if name not in known:
                if seen[name] == 1:
                    errs.append(f"trial.md: row '{name}' names no case in tests/cases/")
                continue
            raw = cells[vi].strip()
            verdict = _clean_cell(raw).lower()
            note = ""
            if ni is not None:
                # a '|' inside the last column (Note) splits it into extra cells: join them back
                note = " | ".join(cells[ni:]).strip() if ni == len(header) - 1 else cells[ni].strip()
            if verdict not in VERDICTS:
                errs.append(f"trial.md: case {name} has verdict '{raw}': use pass, fail or n/a (SKIP is not proof)")
            elif verdict == "fail":
                errs.append(f"trial.md: case {name} failed: {note or '(no note)'}")
            elif verdict == "n/a" and not _is_reason(note):
                errs.append(f"trial.md: case {name} is n/a without a reason in Note"
                            + (f" ('{note}' is not a reason)" if note else ""))
            elif verdict == "pass" and name in scenarios and seen[name] == 1:
                passed += 1
    dups = [name for name, count in seen.items() if count > 1]
    if dups:
        errs.append(f"trial.md: duplicate rows for case(s): {', '.join(dups)}: keep exactly one row per case")
    missing = [name for name in scenarios if name not in seen]
    if missing:
        errs.append(f"trial.md: no row for scenario case(s): {', '.join(missing)}")
    if scenarios and not passed and not missing:
        errs.append("trial.md: at least one scenario must pass (all n/a is not proof)")
    return errs, passed


def _gate_verify(slug: str, state: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    n = state["draft"]
    pkg = core.draft_package(slug, n)
    current = _package_hash(slug, n)
    if current is None:
        return [f"no SKILL.md in {_rel(pkg)}/"], {}
    test_errs, last = _test_errors(slug, n, current)
    errs = list(test_errs)
    script_cases = _cases_by_type(slug, "script")
    if (pkg / "scripts").is_dir() and any((pkg / "scripts").glob("*.py")):
        if len(script_cases) < MIN_SCRIPT_CASES:
            errs.append(f"package has scripts/*.py but only {len(script_cases)} script cases: need {MIN_SCRIPT_CASES}")
    trial_errs, scenario_pass = _trial_errors(slug, n)
    errs += trial_errs
    if not test_errs and last is not None:
        results = last.get("cases") if isinstance(last.get("cases"), dict) else {}
        script_pass = sum(1 for name in script_cases if results.get(name) == "PASS")
        if script_pass == 0 and scenario_pass == 0:
            errs.append("nothing passed: SKIP and n/a are not proof; need a script case PASS in the test receipt "
                        "or a scenario case with verdict pass in trial.md")
    return errs, {"verified_hash": current, "verified_cases_hash": core.cases_hash(slug)}


def _frozen_error(slug: str, state: dict[str, Any]) -> str | None:
    """Error text if the verified draft or its cases changed after the verify gate, else None."""
    verified = state.get("verified_hash")
    n = state["draft"]
    if not verified:
        return None
    changed: list[str] = []
    if _package_hash(slug, n) != verified:
        changed.append(f"package draft-{n}")
    if core.cases_hash(slug) != state.get("verified_cases_hash"):
        changed.append("cases (case.json, input/, expected/)")
    if not changed:
        return None
    return (f"draft-{n} or its cases changed after verify: {', '.join(changed)}. Copy the package to draft-{n + 1} "
            f"and run the cases/build/verify stages again "
            f"(once {_rel(core.draft_root(slug, n + 1))}/ exists, the next done moves the run back to cases)")


def _gate_install(slug: str, state: dict[str, Any], owner: str | None) -> tuple[list[str], dict[str, Any]]:
    n = state["draft"]
    verified = state.get("verified_hash")
    if not verified:
        return [f"draft-{n} has no verified hash: the verify gate did not pass"], {}
    errs: list[str] = []
    frozen = _frozen_error(slug, state)
    if frozen:
        errs.append(frozen)
    applied = core.find_receipts(slug, "promote-apply", draft=n, package_hash=verified)
    if not applied:
        errs.append(f"no promote-apply receipt for draft-{n}: run {SM} promote {slug}, show the plan, apply only on the owner's command")
    elif not (_nonempty_str(applied[-1].get("owner")) and _nonempty_str(applied[-1].get("plan_hash"))):
        errs.append(f"the promote-apply receipt for draft-{n} has no owner words or plan hash: "
                    f"apply again with {SM} promote {slug} --apply --plan <hash> {OWNER_ARG}")
    if not owner:
        errs.append(f"owner's answer to the install question required (exact words): {SM} done {slug} {OWNER_ARG}")
    updates: dict[str, Any] = {}
    if applied:
        last = applied[-1]
        updates["installed"] = {"dest": last.get("dest"), "draft": n, "plan_hash": last.get("plan_hash")}
    return errs, updates


def _real_evidence(value: str) -> bool:
    return bool(value.strip() and value.strip().lower() not in
                {"-", "yes", "ok", "pass", "none", "unknown", "n/a", "pending"} and not core.has_todo(value))


def _delivery_errors(slug: str, text: str, owner: str | None) -> list[str]:
    brief = _brief_sections(slug)
    if not re.search(r"(?<![\w-])cumulative(?![\w-])", brief.get("Class", ""), re.I):
        return []
    location = _first_value(brief.get("Data location", ""))
    if not _real_evidence(location):
        return ["cumulative skill: confirm Data location in brief.md before closing"]
    section = core.md_sections(text).get("Delivery evidence", "")
    evidence = dict(re.findall(r"(?m)^[ \t]*(Data location|Write evidence|Read evidence|Deferred by owner):[ \t]*(.+)$",
                               section))
    if owner and evidence.get("Deferred by owner", "").strip() == owner:
        return []
    if evidence.get("Data location", "").strip() != location:
        return ["cumulative skill: Delivery evidence must confirm the same Data location as brief.md"]
    if not all(_real_evidence(evidence.get(key, "")) for key in ("Write evidence", "Read evidence")):
        return ["cumulative skill: supply write and fresh-chat read evidence or exact owner deferral"]
    return []


def _installed_error(slug: str, state: dict[str, Any]) -> str | None:
    if state.get("target") == "trial":
        return None
    draft, verified = state["draft"], state.get("verified_hash")
    installed = state.get("installed") or {}
    if not verified or not isinstance(installed, dict) or installed.get("draft") != draft:
        return "cannot close: no installation of the verified draft"
    receipts = core.find_receipts(slug, "promote-apply", draft=draft, package_hash=verified)
    if not receipts:
        return "cannot close: no promotion receipt for the verified hash"
    dest_text = installed.get("dest")
    if not isinstance(dest_text, str) or receipts[-1].get("dest") != dest_text:
        return "cannot close: live destination does not match the promotion receipt"
    dest = core.install_root() / dest_text
    if not dest.resolve().is_relative_to(core.install_root().resolve()) or not (dest / "SKILL.md").is_file():
        return "cannot close: promoted package is missing or outside the installation"
    source = core.draft_package(slug, draft)
    expected = {q.relative_to(source): q for q in source.rglob("*")
                if q.is_file() and core.is_package_file(q.relative_to(source))}
    actual = {q.relative_to(dest): q for q in dest.rglob("*")
              if q.is_file() and core.is_package_file(q.relative_to(dest))}
    if expected.keys() != actual.keys() or any(actual[key].is_symlink() or
            core.sha256_file(expected[key]) != core.sha256_file(actual[key]) for key in expected):
        return "cannot close: live package differs from the verified draft"
    return None


def _gate_manual(slug: str, state: dict[str, Any], owner: str | None, result: str | None) -> tuple[list[str], dict[str, Any]]:
    n = state["draft"]
    errs: list[str] = []
    frozen = _frozen_error(slug, state)
    if frozen:
        errs.append(frozen)
    text = _read_md(core.run_dir(slug) / "manual-test.md")
    if text is None:
        errs.append(f"no manual-test.md: run {SM} manual-test {slug}")
    else:
        todo = _todo_error("manual-test.md", text, "complete the steps")
        if todo:
            errs.append(todo)
    if result == "pass":
        errs.extend(_delivery_errors(slug, text or "", owner))
        installed = _installed_error(slug, state)
        if installed:
            errs.append(installed)
    if not core.find_receipts(slug, "manual-test", draft=n):
        errs.append(f"no manual-test receipt for draft-{n}: run {SM} manual-test {slug}")
    if not owner:
        errs.append(f"owner's test answer required: {SM} done {slug} {OWNER_ARG} --result pass|fail")
    if result not in ("pass", "fail"):
        errs.append("--result pass|fail required: the owner's verdict")
    return errs, {}


def _gate(slug: str, state: dict[str, Any], owner: str | None, result: str | None,
          checker: Checker | None) -> tuple[list[str], dict[str, Any]]:
    stage = state["stage"]
    if stage == core.BRAINSTORM:
        errs, updates = _gate_brainstorm(slug, owner)
    elif stage == "brief":
        errs, updates = _gate_brief(slug, state, owner)
    elif stage == "research":
        errs, updates = _gate_research(slug, state, owner)
    elif stage == "cases":
        errs, updates = _gate_cases(slug, state)
    elif stage == "build":
        errs, updates = _gate_build(slug, state, checker)
    elif stage == "verify":
        errs, updates = _gate_verify(slug, state)
    elif stage == "install":
        errs, updates = _gate_install(slug, state, owner)
    elif stage == "manual-test":
        errs, updates = _gate_manual(slug, state, owner, result)
    else:
        return [f"run {slug} is closed: no gate"], {}
    if result and stage != "manual-test":
        errs.append("--result is only used at the manual-test stage")
    return errs, updates


def gate_errors(slug: str, state: dict[str, Any], owner: str | None, result: str | None,
                checker: Checker | None) -> list[str]:
    """Errors of the current stage gate ([] = pass).

    The build gate appends a "check" receipt and updates state["receipts"] in place: the caller must save state.
    """
    owner = (owner or "").strip() or None
    result = (result or "").strip().lower() or None
    return _gate(slug, state, owner, result, checker)[0]


# ---------- next actions ----------

def _stop_reason(slug: str, state: dict[str, Any]) -> str | None:
    if not _state_consistent(slug, state):
        return MISMATCH_MSG
    streak = int(state.get("fail_streak") or 0)
    if streak >= core.FAIL_STREAK_STOP:
        return (f"STOP: {streak} failed test runs on draft-{state['draft']}. Show the owner the failing cases and wait; "
                "sm.py test refuses to run until it is resumed with the owner's words.")
    return None


def _stage_plan(slug: str, state: dict[str, Any]) -> tuple[list[str], str, str, str]:
    """(todo, gate_cmd, owner_now, next_when) for the current stage."""
    stage, kind, n = state["stage"], state["kind"], state["draft"]
    run = _rel(core.run_dir(slug))
    work = _rel(core.work_dir(slug))
    pkg = _rel(core.draft_package(slug, n))
    done = f"{SM} done {slug}"
    no_stop = "Nothing. Do not stop; continue."
    if stage == core.BRAINSTORM:
        todo = [f"Discuss the goal, constraints and alternatives with the owner. Keep notes in {run}/journal.md.",
                "Distinguish proposed options from decisions. Carry unresolved points into the brief when relevant.",
                "Stay in discussion until the owner asks to start the brief."]
        return (todo, f"{done} {OWNER_ARG}", "Decide when to start the brief. Pass the owner's exact instruction.",
                "Brainstorm notes are present and the owner has asked to start the brief.")
    if stage == "brief":
        if kind == "service":
            prev = _rel(core.draft_package(slug, n - 1))
            todo = [f"Read the current package {prev}/ and {run}/journal.md.",
                    f"Fill {run}/brief.md: Outcome (what must change and why) and Target. Delete every TODO line.",
                    "Show the brief to the owner in their language; ask them to confirm or correct it."]
        else:
            todo = [f"Fill {run}/brief.md: Outcome, Sample input, Class, Capabilities (bullets), Invocation, "
                    "Target (trial, library, project:<kebab-name> or system). Delete every TODO line.",
                    "Optional: Basis (an approach the owner already chose), Data location, Dependencies.",
                    "Show the brief to the owner in their language; ask them to confirm or correct it."]
        return (todo, f"{done} {OWNER_ARG}", "Confirm the brief. Pass their exact words with --owner.",
                "brief.md is complete without TODO and the owner's words are given.")
    if stage == "research":
        q, s = _min_queries(kind), _min_scars(kind)
        pause = _owner_pause_research(slug, state)
        todo = [f"Search by mechanism, not product name. Log in {run}/research.md > Queries only queries you ran, "
                "with Lang en/zh/ru and a Result ('nothing found' is valid).",
                f"Need {q}+ en and {q}+ zh queries; zh queries in Chinese characters (GitHub, Gitee, CSDN, Zhihu, Juejin). "
                "Add ru for Russian-domain tasks.",
                f"List candidate URLs under Candidates and run {SM} probe {slug} <url>... "
                "License is info only, never a reason to drop a candidate.",
                "Borrowed: read the real code or docs of the 1-3 best candidates; note ideas, solved edge cases, misfits.",
                f"Battle scars: {s}+ bullets from issues and pitfalls; they become cases in the next stage.",
                "Recommendation: the approach you propose."
                + (" Show it to the owner and ask them to choose." if pause else "")]
        if pause:
            return (todo, f"{done} {OWNER_ARG}", "Choose the approach. Pass their exact words with --owner.",
                    "research.md is complete, every candidate URL is probed and the owner chose the approach.")
        return todo, done, no_stop, "research.md is complete and every candidate URL is probed."
    if stage == "cases":
        c = _min_cases(kind)
        todo = [f"Write cases before code: {run}/tests/cases/<case>/case.json (+ input/, expected/). "
                "Copy _example-script or _example-scenario; folders starting with '_' do not count.",
                f"Need {c}+ cases, each with 'why' and an expected result; turn battle scars into cases. "
                f"If the skill will have scripts/*.py: {MIN_SCRIPT_CASES}+ script cases.",
                "In cmd use \"python\", {pkg}, {work}, {case}; no shell."]
        if any(str(item).startswith(f"manual test failed on draft-{n - 1}:") for item in state.get("open", [])):
            todo.insert(0, "Add a case that reproduces the owner's manual-test failure; see the recorded owner decision and run journal.")
        todo.append(f"Helper scripts with any libraries go to {work}/ (not committed).")
        return todo, done, no_stop, f"{c}+ valid cases exist."
    if stage == "build":
        todo = [f"Write the package in {pkg}/ (SKILL.md first). Package scripts use the standard library only "
                "unless brief.md > Dependencies records the owner's consent.",
                f"Check it: {SM} check {pkg} and fix every FAIL.",
                f"Helper scripts with any libraries go to {work}/ (not committed)."]
        return todo, done, no_stop, f"sm.py check passes on draft-{n} (the gate runs it and writes a check receipt)."
    if stage == "verify":
        todo = [f"Run {SM} test {slug}; fix the package until PASS. After {core.FAIL_STREAK_STOP} failed runs "
                f"on draft-{n} sm.py test refuses to run until the owner decides.",
                "Blind trial: give a fresh subagent only the package and each scenario prompt. "
                f"Write {run}/trials/draft-{n}/trial.md: {TRIAL_FORMAT}.",
                "Do not touch the package or the cases after the PASS test run; any change makes the result stale "
                "and needs a new test run."]
        return (todo, done, no_stop,
                "the last test receipt is PASS and not stale (package, cases and runner unchanged), trial.md has one row "
                f"per scenario case and no fail, and at least one check passed. Then draft-{n} and its cases are frozen.")
    if stage == "install":
        todo = [f"Print the plan: {SM} promote {slug}. Show the owner the destination, files, plan hash "
                "and the commands it prints.",
                f"Ask one question that names the action, for example 'Install {slug} draft-{n} to <dest> with plan <hash>?'. "
                "A short 'yes' to that question is a valid answer.",
                f"Only after that answer: {SM} promote {slug} --apply --plan <hash> {OWNER_ARG}",
                "Then run the gate with the same words. A 'yes' to any other question does not authorize install or commit."]
        return (todo, f"{done} {OWNER_ARG}", "Answer the install question for this plan. Pass their exact words.",
                "a promote-apply receipt exists for the verified draft and the owner's answer is given.")
    if stage == "manual-test":
        todo = [f"Run {SM} manual-test {slug} [--lang ru|en]; it writes {run}/manual-test.md "
                f"and copies inputs to {work}/manual/.",
                "Complete the steps in manual-test.md; delete every TODO. Record open delivery items in journal.md.",
                "Give the owner the full instruction and wait for their test. Do not close the run yourself.",
                "Run the gate with the owner's exact answer and --result pass or --result fail."]
        return (todo, f"{done} {OWNER_ARG} --result pass|fail",
                "Run the manual test and answer in one line. Pass their words with --owner and --result pass|fail.",
                f"--result pass closes the run; --result fail returns it to cases as draft-{n + 1}.")
    return ["Nothing. The run is closed."], "none (run closed)", "Nothing.", "none"


def next_actions(slug: str, state: dict[str, Any]) -> dict[str, Any]:
    stage = state["stage"]
    stop = _stop_reason(slug, state)
    stages = core.run_stages(state)
    out: dict[str, Any] = {"stage": stage, "index": stages.index(stage) + 1, "total": len(stages), "stop": stop}
    if stop == MISMATCH_MSG:
        out.update(todo=["Do not edit state.json or receipts.jsonl and do not run gates.",
                         "Report the mismatch to the owner and wait for their decision."],
                   gate_cmd="none until the owner repairs the run",
                   owner_now="Decide how to repair the run (for example restore state.json and receipts.jsonl from git).",
                   next_when="state.json and receipts.jsonl agree again.")
    elif stop:
        out.update(todo=[f"Do not run more tests. Show the owner the failing cases ({_rel(core.work_dir(slug))}/last-test.log) "
                         "and ask how to continue.",
                         f"Only after the owner says how to continue: {SM} test {slug} {RESUME_ARG} "
                         "(it records their exact words, resets the fail streak and runs the tests)."],
                   gate_cmd=f"{SM} test {slug} {RESUME_ARG}",
                   owner_now="Decide how to continue after the failed test runs.",
                   next_when="the owner answers and the resume test run records their words.")
    else:
        todo, gate_cmd, owner_now, next_when = _stage_plan(slug, state)
        out.update(todo=todo, gate_cmd=gate_cmd, owner_now=owner_now, next_when=next_when)
    return out


def _next_lines(slug: str, state: dict[str, Any], acts: dict[str, Any]) -> list[str]:
    lines = [acts["stop"]] if acts["stop"] else []
    warning = _runtime_warning(state)
    if warning:
        lines.append(warning)
    lines.append(f"RUN {slug} | kind {state['kind']} | stage {acts['index']}/{acts['total']} {acts['stage']} | draft-{state['draft']}")
    lines.append("DO:")
    lines += [f"  {i}. {item}" for i, item in enumerate(acts["todo"], 1)]
    lines.append(f"GATE: {acts['gate_cmd']}")
    lines.append(f"OWNER NOW: {acts['owner_now']}")
    lines.append(f"NEXT STAGE WHEN: {acts['next_when']}")
    return lines


def cmd_next(slug: str) -> int:
    """Print the next-step block. A hand-edited state or receipt chain raises SmError (STATE MISMATCH, exit 2)."""
    state = _load(slug)
    acts = next_actions(slug, state)
    for line in _next_lines(slug, state, acts):
        _say(line)
    return 1 if acts["stop"] else 0


# ---------- new ----------

def _template(name: str, slug: str) -> str:
    return core.template_text(name.replace(".md", ".template.md")).replace("{{slug}}", slug)


def _brief_text(slug: str, kind: str, target: str | None) -> str:
    text = _template("brief.md", slug).replace("{{target}}", target or TARGET_TODO)
    if kind != "service":
        return text
    out: list[str] = []
    section = None
    for line in text.split("\n"):
        if line.startswith("## "):
            section = line[3:].strip()
        if section in SERVICE_OPTIONAL and core.has_todo(line):
            line = "<!-- Optional for service runs. -->"
        out.append(line)
    return "\n".join(out)


def _orphan_receipts_error(slug: str) -> str | None:
    """Refusal text if receipts.jsonl exists without state.json and is broken or records gates, else None.
    Such a folder is a run whose state.json was lost: new must not start a second run on top of it.
    Receipts without gates (for example probe receipts written before new) are adopted."""
    if not _receipt_lines(slug):
        return None
    path = _rel(core.receipts_path(slug))
    records = _chain_records(slug)
    if records is None:
        return (f"{path} is broken (a line was edited or removed) and there is no state.json: "
                "report to the owner; new does not start a run on top of it")
    if any(r.get("kind") in ("gate", "brainstorm-start") for r in records):
        return (f"{path} records a run but state.json is missing: restore state.json (for example from git) "
                "and report to the owner; new does not start a second run on top of it")
    return None


def _write_new(path: Path, text: str, created: list[str], kept: list[str]) -> None:
    if path.exists():
        kept.append(path.name)
        return
    core.write_text_atomic(path, text)
    created.append(path.name)


def _require_project() -> None:
    """The Skill Machine project is made by 'sa.py init --system skill-machine' on an owner command, never by sm.py.
    SM_RUNS_ROOT (tests, demos) points the runs elsewhere, so the project is not needed then."""
    if os.environ.get("SM_RUNS_ROOT"):
        return
    if not core.project_dir().is_dir():
        raise core.SmError("the Skill Machine project is missing: ask the owner to run python sa.py init --system skill-machine")


def _prepare_production(slug: str, kind: str, target: str | None, use_research: bool,
                        created: list[str], kept: list[str]) -> None:
    rd = core.run_dir(slug)
    _write_new(rd / "brief.md", _brief_text(slug, kind, target), created, kept)
    if use_research:
        _write_new(rd / "research.md", _template("research.md", slug), created, kept)
    for name, source in EXAMPLE_CASES.items():
        dest = core.cases_dir(slug) / name
        if dest.exists():
            kept.append(f"tests/cases/{name}")
        else:
            shutil.copytree(core.TEMPLATES / "cases" / source, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            created.append(f"tests/cases/{name}")
    core.work_dir(slug).mkdir(parents=True, exist_ok=True)



def _prepare_brainstorm_journal(slug: str, created: list[str], kept: list[str]) -> None:
    path = core.run_dir(slug) / "journal.md"
    existed = path.is_file()
    text = path.read_bytes().decode("utf-8") if existed else _template("journal.md", slug)
    if BRAINSTORM_TITLE not in text.splitlines():
        prompts = [f"### {heading}\n\nTODO: {hint}" for heading, hint in BRAINSTORM_PROMPTS]
        section = "\n\n".join([BRAINSTORM_TITLE, *prompts])
        core.write_text_atomic(path, f"{text}\n\n{section}\n", normalize_newlines=not existed)
    (kept if existed else created).append(path.name)


def cmd_new(slug: str, kind: str = "new", target: str | None = None, research: bool | None = None,
            *, brainstorm: bool = False) -> int:
    core.check_slug(slug)
    if kind not in core.KINDS:
        raise core.SmError(f"invalid kind {kind!r}: one of {', '.join(core.KINDS)}")
    if target is not None and not TARGET_RE.match(target):
        raise core.SmError(f"invalid target {target!r}: use trial, library, project:<kebab-name> or system")
    _require_project()
    rd = core.run_dir(slug)
    if core.has_state(slug):
        if kind == "service":
            state = _load(slug)
            if state["stage"] == "closed":
                return _reopen_service(slug, state, target, bool(research), brainstorm)
        raise core.SmError(f"run {slug} already has state.json: use '{SM} next {slug}'")
    orphan = _orphan_receipts_error(slug)
    if orphan:
        raise core.SmError(orphan)
    if kind == "service":
        latest = core.latest_draft(slug)
        if latest is None:
            raise core.SmError(f"service needs an existing run with {_rel(rd)}/revisions/draft-N/: "
                               f"copy the live package to {_rel(core.draft_root(slug, 1))}/{slug}/ first")
        draft = latest + 1
    else:
        if rd.is_dir() and any(rd.iterdir()):
            raise core.SmError(f"{_rel(rd)}/ exists without state.json: adopt it with --kind service, or choose another slug")
        draft = 1
    use_research = True if kind != "service" else bool(research)
    created: list[str] = []
    kept: list[str] = []
    rd.mkdir(parents=True, exist_ok=True)
    if brainstorm:
        _prepare_brainstorm_journal(slug, created, kept)
    else:
        _prepare_production(slug, kind, target, use_research, created, kept)
        _write_new(rd / "journal.md", _template("journal.md", slug), created, kept)
    state = core.new_state(slug, kind, draft, target, use_research, brainstorm=brainstorm)
    lines = _receipt_lines(slug)
    if lines:
        state["receipts"] = {"count": len(lines), "last": core.sha256_bytes(lines[-1].encode("utf-8"))}
    if brainstorm:
        core.append_receipt(slug, "brainstorm-start", {"draft": draft}, state)
    state["history"].append({"ts": core.now_iso(), "from": None, "to": state["stage"], "gate": "NEW", "draft": draft})
    core.save_state(slug, state)
    created.append("state.json")
    _say(f"NEW run {slug} | kind {kind} | draft-{draft} | {_rel(rd)}/")
    _say(f"CREATED: {', '.join(created)}")
    if kept:
        _say(f"KEPT (existing, not overwritten): {', '.join(kept)}")
    if not brainstorm:
        _say(f"WORK DIR (helper scripts, any libraries, not committed): {_rel(core.work_dir(slug))}/")
    _say()
    cmd_next(slug)
    return 0


def _reopen_service(slug: str, state: dict[str, Any], target: str | None,
                    research: bool, brainstorm: bool) -> int:
    old = state["draft"]
    if core.latest_draft(slug) != old or not (core.draft_package(slug, old) / "SKILL.md").is_file():
        raise core.SmError("cannot reopen: the last closed draft is missing or a newer draft already exists")
    target = target or state.get("target")
    folder = core.run_dir(slug)
    prior = folder / "trials" / f"draft-{old}" / "service-record"
    for name in ("brief.md", "research.md", "manual-test.md"):
        path = folder / name
        if path.is_file():
            snapshot = prior / name
            if snapshot.exists() and snapshot.read_bytes() != path.read_bytes():
                raise core.SmError(f"cannot reopen: nonmatching snapshot for {name}")
            if not snapshot.exists():
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, snapshot)
    old_fields = _brief_sections(slug)
    brief = _brief_text(slug, "service", target)
    if re.search(r"(?<![\w-])cumulative(?![\w-])", old_fields.get("Class", ""), re.I):
        brief = re.sub(r"(?m)(^## Class\s*\n\s*)<!-- Optional for service runs. -->",
                       r"\1cumulative", brief)
        loc = _first_value(old_fields.get("Data location", ""))
        if loc:
            brief = re.sub(r"(?ms)^## Data location\s*\n.*?(?=^## |\Z)",
                           "", brief).rstrip() + f"\n\n## Data location\n\n{loc}\n"
    core.write_text_atomic(folder / "brief.md", brief)
    if research:
        core.write_text_atomic(folder / "research.md", _template("research.md", slug))
    if brainstorm:
        _prepare_brainstorm_journal(slug, [], [])
    state.update(kind="service", target=target, research=research)
    state.pop(core.BRAINSTORM, None)
    if brainstorm:
        state[core.BRAINSTORM] = True
    state.pop("installed", None)
    entry = core.BRAINSTORM if brainstorm else "brief"
    _move(state, entry, old + 1, "SERVICE")
    core.append_receipt(slug, "gate", {"stage": "closed", "result": "SERVICE", "draft": old,
                                      "to": entry, "to_draft": old + 1}, state)
    core.save_state(slug, state)
    _say(f"SERVICE {slug}: draft-{old} closed -> draft-{old + 1} {entry}; prior receipts preserved")
    return cmd_next(slug)


# ---------- done ----------

def _record_owner(state: dict[str, Any], stage: str, owner: str, note: str | None = None) -> None:
    entry: dict[str, Any] = {"stage": stage, "quote": owner, "ts": core.now_iso()}
    if note:
        entry["note"] = note
    state["owner"].append(entry)


def _move(state: dict[str, Any], to: str, to_draft: int, gate: str) -> None:
    state["history"].append({"ts": core.now_iso(), "from": state["stage"], "to": to, "gate": gate, "draft": to_draft})
    state["stage"] = to
    if to_draft != state["draft"]:
        state["draft"] = to_draft
        state["fail_streak"] = 0
        state["verified_hash"] = None
        state["verified_cases_hash"] = None


def _copy_prev_draft(slug: str, n: int) -> str | None:
    """Copy revisions/draft-(N-1)/ to draft-N/ if draft-N is missing. Returns a message or None."""
    dst, src = core.draft_root(slug, n), core.draft_root(slug, n - 1)
    if n < 2 or dst.exists() or not src.is_dir():
        return None
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    return f"COPIED {_rel(src)}/ -> {_rel(dst)}/ (edit the copy)"


def cmd_done(slug: str, owner: str | None = None, result: str | None = None, checker: Checker | None = None) -> int:
    state = _load(slug)
    stage, n = state["stage"], state["draft"]
    if stage == "closed":
        raise core.SmError(f"run {slug} is closed: nothing to gate")
    owner = (owner or "").strip() or None
    result = (result or "").strip().lower() or None
    if int(state.get("fail_streak") or 0) >= core.FAIL_STREAK_STOP:
        _say(f"GATE NOT RUN: the run is at STOP; done does not clear it. After the owner says how to continue: "
             f"{SM} test {slug} {RESUME_ARG}")
        _say()
        cmd_next(slug)
        return 1
    errs, updates = _gate(slug, state, owner, result, checker)
    notes: list[str] = []
    to: str | None = None
    if not errs:
        if stage == core.BRAINSTORM:
            created, kept = [], []
            _prepare_production(slug, state["kind"], state.get("target"), _research_applies(state), created, kept)
            if created:
                notes.append(f"CREATED: {', '.join(created)}")
        state.update(updates)
        if owner:
            _record_owner(state, stage, owner)
        if stage == "manual-test" and result == "fail":
            to = "cases"
            state["open"].append(f"manual test failed on draft-{n}: {owner}")
            _move(state, to, n + 1, "PASS")
            notes.append(f"GATE PASS manual-test -> cases (manual test failed on draft-{n}; continue as draft-{n + 1})")
        else:
            to = _next_stage(state, stage)
            _move(state, to, n, "PASS")
            notes.append(f"GATE PASS {stage} -> {to}")
            if (stage, to) in {("brainstorm", "brief"), ("research", "cases"),
                               ("verify", "install"), ("verify", "manual-test"), ("manual-test", "closed")}:
                if to == "closed":
                    notes.append(f"MILESTONE: run {slug} is complete; you can safely close this chat.")
                else:
                    notes.append(f"MILESTONE: stage {stage} closed on disk; "
                                 f"start a fresh chat with: {SM} next {slug}.")
        if to == "build":
            copied = _copy_prev_draft(slug, state["draft"])
            if copied:
                notes.append(copied)
    else:
        notes.append(f"GATE FAIL {stage}")
        notes += [f"  {i}. {e}" for i, e in enumerate(errs[:MAX_GATE_ERRORS], 1)]
        if len(errs) > MAX_GATE_ERRORS:
            notes.append(f"  ... and {len(errs) - MAX_GATE_ERRORS} more")
        if stage in FROZEN_STAGES and _frozen_error(slug, state) and core.draft_root(slug, n + 1).is_dir():
            to = "cases"
            if owner:
                _record_owner(state, stage, owner)
            state["open"].append(f"draft-{n} changed after verify; reworked as draft-{n + 1}")
            _move(state, to, n + 1, "REWORK")
            notes.append(f"REWORK: draft-{n} changed after verify; the run moves to cases as draft-{n + 1}")
    gate_receipt: dict[str, Any] = {
        "stage": stage,
        "result": "PASS" if not errs else "FAIL",
        "errors": errs[:MAX_GATE_ERRORS],
        "draft": n,
        "to": to,
        "to_draft": state["draft"],
    }
    if stage == "verify" and not errs:
        # the receipt chain vouches for the frozen hashes, so a hand-edited state.json is caught
        gate_receipt["verified_hash"] = state.get("verified_hash")
        gate_receipt["verified_cases_hash"] = state.get("verified_cases_hash")
    core.append_receipt(slug, "gate", gate_receipt, state)
    core.save_state(slug, state)
    if to == "closed":
        try:
            paths = promote.git_status([core.run_dir(slug)])
            if paths:
                notes.append(f'UNCOMMITTED RUN: python sa.py commit "{_rel(core.run_dir(slug))}" '
                             f'-m "Close {slug} draft-{n}" --agent <harness> --model <model>')
        except core.SmError as exc:
            notes.append(f"UNVERIFIED Git status for run: {exc}")
    for line in notes:
        _say(line)
    _say()
    cmd_next(slug)
    return 0 if not errs else 1


# ---------- status ----------

def _runs_rows() -> list[tuple[str, str, str, str, str]]:
    """(slug, kind, stage, draft, last ts) for each run folder; legacy folders have kind 'legacy'."""
    root = core.runs_root()
    if not root.is_dir():
        return []
    rows = []
    for d in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))):
        path = d / "state.json"
        if not path.is_file():
            rows.append((d.name, "legacy", "-", "-", "-"))
            continue
        try:
            st = json.loads(core.read_text(path))
        except ValueError:
            rows.append((d.name, "?", "bad state.json", "-", "-"))
            continue
        hist = st.get("history") or []
        ts = str(hist[-1].get("ts", "-")) if hist and isinstance(hist[-1], dict) else "-"
        rows.append((d.name, str(st.get("kind", "?")), str(st.get("stage", "?")), f"draft-{st.get('draft', '?')}", ts))
    return rows


def cmd_status() -> int:
    rows = _runs_rows()
    if not rows:
        _say(f"no runs in {_rel(core.runs_root())}/")
        return 0
    for slug, kind, stage, draft, ts in rows:
        if kind == "legacy":
            _say(f"{slug} | legacy (no state.json)")
        else:
            _say(f"{slug} | {kind} | {stage} | {draft} | {ts}")
    return 0
