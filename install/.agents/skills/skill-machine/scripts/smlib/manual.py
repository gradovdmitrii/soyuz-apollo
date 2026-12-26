"""
---
name: skill-machine-manual
description: Builds the owner's manual test instruction runs/<slug>/manual-test.md and fresh copies of case inputs at the manual-test stage of a Skill Machine run.
type: script
inputs: slug of a run at stage manual-test (state.json checked by core.validated_state); brief.md sections Outcome, Invocation, Sample input, Target, Class, Data location; tests/cases/*/case.json and input/; lang ru|en; force flag
outputs: runs/<slug>/manual-test.md; copies <work>/<slug>/manual/<case>/input/; ASCII summary on stdout; exit code 0, or core.SmError (CLI exit 2) on refusal
side_effects: writes manual-test.md; deletes and recreates <work>/<slug>/manual/ (scratch copies only); appends a manual-test receipt and updates state.receipts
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
import stat
import sys
from typing import Any

from smlib import core

LANGS: tuple[str, ...] = ("ru", "en")
MAX_SCRIPT_CASES = 3
MINUTES_PER_SCENARIO = 3
MINUTES_PER_SCRIPT = 2
MINUTES_MIN = 5
MAX_LISTED_FILES = 10
PLACEHOLDER_RE = re.compile(r"\{\{([a-z_]+)\}\}")
SM_CMD = "python -B .agents/skills/skill-machine/scripts/sm.py"

# Phrases for the generated parts. The frame of the file lives in templates/manual-test-<lang>.template.md.
LABELS: dict[str, dict[str, str]] = {
    "ru": {
        "scenario": "сценарий",
        "setup": "- Навык использует библиотеки. Один раз подготовьте окружение (это загрузка пакетов, агент делает её только с вашего согласия): `{cmds}`",
        "script": "скрипт",
        "why": "Зачем: {}",
        "say": "Что сделать: скажите агенту:",
        "scenario_files": "Файлы для этого случая (копии): `{}`. Если просьба называет другую папку, укажите агенту эту.",
        "script_run": "Что сделать: вызовите навык (см. «Как вызвать») на копиях файлов из `{}`: {}.",
        "script_run_noinput": "Что сделать: вызовите навык (см. «Как вызвать»); входных файлов у этого случая нет.",
        "cmd_ref": "Команда автоматической проверки (для справки):",
        "cmd_cwd": "Папка запуска (cwd): `{}`. Выходные файлы навыка появляются в этой папке.",
        "expected": "Ожидаемо:",
        "exit_ok": "навык завершается без ошибки (код выхода 0)",
        "exit_err": "навык сообщает об ошибке (код выхода {})",
        "contains": "в выводе есть: {}",
        "not_contains": "в выводе нет: {}",
        "files": "в `{}` появляются файлы как в эталоне `{}`: {}",
        "more": "и ещё {}",
        "verdict": "- [ ] ок   - [ ] не ок: ____",
        "installed": "Установлен в `{}` (draft-{}).",
        "not_installed": "не установлен — сначала этап install",
        "target": "Назначение по брифу: {}",
        "skipped": " Скриптовых случаев, проверенных только автоматически (sm.py test): {}.",
        "owner_words": "<ваш ответ>",
        "delivery_heading": "Чек-лист сдачи накопительного навыка",
        "delivery_destination": "Место данных: {}.",
        "delivery_open": "требуется согласовать с владельцем",
        "delivery_project": "Убедитесь, что место данных согласовано и доступно. Для создания сферы нужна команда владельца и штатный `python sa.py init`.",
        "delivery_write": "В учебном проекте явно попросите навык сохранить одну пробную запись. Убедитесь, что она появилась в нужном месте.",
        "delivery_read": "В новом чате откройте память того же проекта. Убедитесь, что навык нашёл пробную запись.",
        "delivery_journal": "Запишите результат в журнал прогона. Невыполненные пункты оставьте открытыми. Итог ручных случаев сообщите отдельно.",
    },
    "en": {
        "scenario": "scenario",
        "setup": "- The skill uses libraries. Prepare its environment once (this downloads packages; the agent does it only with your consent): `{cmds}`",
        "script": "script",
        "why": "Why: {}",
        "say": "What to do: tell the agent:",
        "scenario_files": "Files for this case (copies): `{}`. If the request names another folder, point the agent to this one.",
        "script_run": "What to do: invoke the skill (see \"How to invoke\") on the file copies in `{}`: {}.",
        "script_run_noinput": "What to do: invoke the skill (see \"How to invoke\"); this case has no input files.",
        "cmd_ref": "Automated check command (for reference):",
        "cmd_cwd": "Run from (cwd): `{}`. The skill's output files appear in this folder.",
        "expected": "Expected:",
        "exit_ok": "the skill finishes without error (exit code 0)",
        "exit_err": "the skill reports an error (exit code {})",
        "contains": "the output contains: {}",
        "not_contains": "the output does not contain: {}",
        "files": "files appear in `{}` as in the reference `{}`: {}",
        "more": "and {} more",
        "verdict": "- [ ] ok   - [ ] not ok: ____",
        "installed": "Installed at `{}` (draft-{}).",
        "not_installed": "not installed — run the install stage first",
        "target": "Target from the brief: {}",
        "skipped": " Script cases checked only automatically (sm.py test): {}.",
        "owner_words": "<your answer>",
        "delivery_heading": "Delivery checklist for a cumulative skill",
        "delivery_destination": "Data destination: {}.",
        "delivery_open": "pending owner agreement",
        "delivery_project": "Confirm that the data destination is agreed and available. Create a project with the usual `python sa.py init` on the owner's instruction.",
        "delivery_write": "In a test project, explicitly ask the skill to save one sample record. Check that it appears in the intended place.",
        "delivery_read": "In a fresh chat, open memory for the same project. Check that the skill finds the sample record.",
        "delivery_journal": "Record the outcome in the run journal. Leave unfinished items open. Report the verdict on the manual cases separately.",
    },
}

# Agent-facing gaps. Each starts a line with "TODO:" so the manual-test gate refuses until the agent fills it.
TODO: dict[str, str] = {
    "brief": "TODO: brief.md has no '{}' section: write it here in the owner's words.",
    "prompt": "TODO: case.json has no 'prompt': write the exact phrase the owner says.",
    "check": "TODO: case.json has no 'check' items: list what the owner must see.",
    "run": "TODO: case.json has no 'cmd' and the case has no input files: describe how the owner runs this case.",
    "expect": "TODO: case.json 'expect' is not an object: fix the case (sm.py test rejects it too).",
    "exit": "TODO: case.json 'expect.exit' is not an integer: fix the case (sm.py test rejects it too).",
    "files": "TODO: expect.files is true but expected/ is empty: name the files that must appear.",
    "no_cases": "TODO: no cases in tests/cases: write the owner's steps here.",
    "draft": "TODO: installed draft-{} is not draft-{}: finish the install stage, then rerun sm.py manual-test {} --force",
    "not_installed": "TODO: skill is not installed: finish the install stage, then rerun sm.py manual-test {} --force",
}
# Gaps are counted with _todo_hits (the same rule as the manual-test gate in run.py):
# the bare word TODO in owner text (a skill about TODO comments) is not a gap.


# ---------- small helpers ----------

def _todo_hits(text: str) -> list[str]:
    """Gaps as the manual-test gate (run._todo_hits) counts them: 'TODO:' lines (core.todo_lines)
    plus table rows with a cell that starts with 'TODO:' (after spaces, backticks and * or _ marks)."""
    hits = core.todo_lines(text)
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip().strip("`*_ ").strip() for cell in stripped.strip("|").split("|")]
        if any(cell.startswith("TODO:") for cell in cells):
            hits.append(stripped)
    return hits


def _show(path: Path) -> str:
    """Path as the owner and agent see it: relative to the installation root when inside it, else absolute; posix slashes."""
    p = Path(path).resolve()
    try:
        return p.relative_to(core.install_root()).as_posix()
    except ValueError:
        return p.as_posix()


def _str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    return []


def _code(text: str) -> str:
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _file_list(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def _join_files(names: list[str], lab: dict[str, str]) -> str:
    shown = ", ".join(names[:MAX_LISTED_FILES])
    rest = len(names) - MAX_LISTED_FILES
    return f"{shown}, {lab['more'].format(rest)}" if rest > 0 else shown


def _quote_arg(arg: str) -> str:
    if arg == "":
        return '""'
    if any(ch.isspace() for ch in arg) or '"' in arg:
        return '"' + arg.replace('"', '\\"') + '"'
    return arg


def _brief_section(sections: dict[str, str], name: str) -> str:
    """Body of '## <name>'; falls back to the first heading that contains the name (any case). HTML comments are dropped."""
    body = sections.get(name)
    if body is None:
        wanted = name.casefold()
        for head, text in sections.items():
            if wanted in head.casefold():
                body = text
                break
    if body is None:
        return ""
    return re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL).strip()


def _force_remove(func: Any, path: str, _info: Any) -> None:
    """rmtree error hook for Windows read-only files: clear the flag and retry once."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _remove_tree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_force_remove)
    else:
        shutil.rmtree(path, onerror=_force_remove)


# ---------- cases ----------

def _load_case(case_dir: Path) -> dict[str, Any]:
    name = core.ascii_safe(case_dir.name)
    path = case_dir / "case.json"
    if not path.is_file():
        raise core.SmError(f"case {name}: no case.json; add it or rename the folder to _{name}")
    try:
        data = json.loads(core.read_text(path))
    except ValueError as exc:
        raise core.SmError(f"case {name}: case.json is not valid UTF-8 JSON ({core.ascii_safe(exc)[:120]})") from None
    if not isinstance(data, dict) or data.get("type") not in ("script", "scenario"):
        raise core.SmError(f'case {name}: case.json needs "type": "script" or "scenario"')
    return data


def _select_cases(slug: str) -> tuple[list[tuple[Path, dict[str, Any]]], int]:
    """All scenario cases, then the first MAX_SCRIPT_CASES script cases (sorted by folder name). Returns (selected, skipped script count)."""
    scenarios: list[tuple[Path, dict[str, Any]]] = []
    scripts: list[tuple[Path, dict[str, Any]]] = []
    for case_dir in core.list_cases(slug):
        data = _load_case(case_dir)
        (scenarios if data["type"] == "scenario" else scripts).append((case_dir, data))
    return scenarios + scripts[:MAX_SCRIPT_CASES], max(0, len(scripts) - MAX_SCRIPT_CASES)


def _copy_inputs(slug: str, selected: list[tuple[Path, dict[str, Any]]]) -> Path:
    """Fresh copies: <work>/<slug>/manual/<case>/input/. The old manual/ folder (scratch) is removed first.

    A file held open by another program (Windows: a CSV open in Excel) becomes an SmError, not a traceback.
    """
    root = core.work_dir(slug) / "manual"
    try:
        if root.exists():
            _remove_tree(root)
        root.mkdir(parents=True)
        for case_dir, _data in selected:
            dest = root / case_dir.name
            dest.mkdir()
            src = case_dir / "input"
            if src.is_dir():
                shutil.copytree(src, dest / "input")
    except OSError as exc:
        culprit = _show(Path(exc.filename)) if isinstance(exc.filename, str) and exc.filename else _show(root)
        raise core.SmError(f"cannot refresh {core.ascii_safe(_show(root))}: a file is open in another program "
                           f"(close it and rerun); file: {core.ascii_safe(culprit)}") from None
    return root


def _abs(path: Path) -> str:
    return Path(path).resolve().as_posix()


def _render_cmd(cmd: list[Any], pkg: Path, work: Path, case_dir: Path) -> str:
    """Absolute paths, as testkit substitutes them: the command works from the cwd line (the work folder)."""
    subs = {"{pkg}": _abs(pkg), "{work}": _abs(work), "{case}": _abs(case_dir)}
    parts = []
    for arg in cmd:
        text = str(arg)
        for key, value in subs.items():
            text = text.replace(key, value)
        parts.append(_quote_arg(text))
    return " ".join(parts)


def _script_expect(data: dict[str, Any], case_dir: Path, work: Path, lab: dict[str, str]) -> list[str]:
    """Same rules as testkit: a missing 'expect' or 'exit' means exit code 0. The exit line is always listed."""
    expect = data.get("expect", {})
    if not isinstance(expect, dict):
        return [TODO["expect"]]
    lines: list[str] = []
    code = expect.get("exit", 0)
    if isinstance(code, int) and not isinstance(code, bool):
        lines.append("- " + (lab["exit_ok"] if code == 0 else lab["exit_err"].format(code)))
    else:
        lines.append(TODO["exit"])
    for text in _str_list(expect.get("stdout_contains")):
        lines.append("- " + lab["contains"].format(_code(text)))
    for text in _str_list(expect.get("stdout_not_contains")):
        lines.append("- " + lab["not_contains"].format(_code(text)))
    if expect.get("files"):
        names = _file_list(case_dir / "expected")
        if names:
            lines.append("- " + lab["files"].format(_show(work), _show(case_dir / "expected"), _join_files(names, lab)))
        else:
            lines.append(TODO["files"])
    return lines


def _case_section(num: int, case_dir: Path, data: dict[str, Any], manual_root: Path, pkg: Path, lab: dict[str, str]) -> str:
    kind = data["type"]
    work = manual_root / case_dir.name
    copy_dir = work / "input"
    inputs = _file_list(case_dir / "input")
    lines = [f"## {num}. {case_dir.name} ({lab[kind]})", ""]
    why = str(data.get("why") or "").strip()
    if why:
        lines += [lab["why"].format(why), ""]
    if kind == "scenario":
        prompt = str(data.get("prompt") or "").strip()
        if prompt:
            lines += [lab["say"], ""] + [f"> {ln}".rstrip() for ln in prompt.split("\n")] + [""]
        else:
            lines += [TODO["prompt"], ""]
        if inputs:
            lines += [lab["scenario_files"].format(_show(copy_dir)), ""]
        checks = _str_list(data.get("check"))
        expected = [f"- {c}" for c in checks] if checks else [TODO["check"]]
    else:
        cmd = data.get("cmd")
        has_cmd = isinstance(cmd, list) and len(cmd) > 0
        if inputs:
            lines += [lab["script_run"].format(_show(copy_dir), _join_files(inputs, lab)), ""]
        elif has_cmd:
            lines += [lab["script_run_noinput"], ""]
        else:
            lines += [TODO["run"], ""]
        if has_cmd:
            lines += [lab["cmd_ref"], "", "```text", _render_cmd(cmd, pkg, work, case_dir), "```", ""]
        # testkit runs the command with cwd = the case work folder; here that is the manual copy folder.
        lines += [lab["cmd_cwd"].format(_abs(work)), ""]
        expected = _script_expect(data, case_dir, work, lab)
    lines += [lab["expected"], ""] + expected + ["", lab["verdict"]]
    return "\n".join(lines)


# ---------- document ----------

def _setup_line(slug: str, state: dict[str, Any], lab: dict[str, str]) -> str:
    """A preparation bullet when the skill declares requirements.txt, else an empty line."""
    installed = state.get("installed") or {}
    dest = core.install_root() / installed["dest"] if installed.get("dest") else None
    package = dest if dest is not None and dest.is_dir() else core.draft_package(slug, state["draft"])
    venv = core.runtime_venv(state.get("target"), slug)
    if not (package / "requirements.txt").is_file() or venv is None:
        return ""
    cmds = (f'python -m venv "{_show(venv)}"; "{_show(core.venv_python(venv))}" -m pip install -r '
            f'"{_show(package / "requirements.txt")}"')
    return lab["setup"].format(cmds=cmds)


def _where(slug: str, state: dict[str, Any], brief_target: str, lab: dict[str, str]) -> tuple[str, Path]:
    """Text for 'Where the skill is' and the package path used for {pkg} in commands."""
    draft = state["draft"]
    if state.get("target") == "trial":
        path = core.draft_package(slug, draft)
        return f"Trial draft (not installed): {_code(_show(path))}", path
    installed = state.get("installed")
    if isinstance(installed, dict) and installed.get("dest"):
        dest = str(installed["dest"])
        text = lab["installed"].format(dest, installed.get("draft", "?"))
        if installed.get("draft") != draft:
            text += "\n\n" + TODO["draft"].format(installed.get("draft"), draft, slug)
        return text, core.install_root() / dest
    text = lab["not_installed"]
    target = brief_target or str(state.get("target") or "")
    if target:
        text += "\n\n" + lab["target"].format(target)
    text += "\n\n" + TODO["not_installed"].format(slug)
    return text, core.draft_package(slug, draft)


def _delivery_checklist(slug: str, target: str, brief: dict[str, str], lab: dict[str, str]) -> str:
    """A closing checklist for cumulative skills, separate from required manual cases."""
    if not re.search(r"(?<![\w-])cumulative(?![\w-])", _brief_section(brief, "Class"), re.IGNORECASE):
        return ""
    if target == "system":
        destination = _code(f"system-projects/{slug}/")
    else:
        destination = " ".join(_brief_section(brief, "Data location").split()) or lab["delivery_open"]
    return "\n".join((
        f"## {lab['delivery_heading']}",
        "",
        lab["delivery_destination"].format(destination),
        "",
        f"- [ ] {lab['delivery_project']}",
        f"- [ ] {lab['delivery_write']}",
        f"- [ ] {lab['delivery_read']}",
        "",
        lab["delivery_journal"],
        "",
        "## Delivery evidence",
        "",
        "Data location: " + (" ".join(_brief_section(brief, "Data location").split()) or "pending"),
        "Write evidence: pending",
        "Read evidence: pending",
        "<!-- To defer, add 'Deferred by owner:' with the owner's exact words. -->",
        "",
        "",
    ))


def _render(template: str, values: dict[str, str]) -> str:
    """Single pass over {{placeholders}}: values are never re-scanned, so brief text cannot inject placeholders."""
    def sub(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise core.SmError(f"template placeholder {{{{{key}}}}} has no value: fix smlib/templates")
        return values[key]
    return PLACEHOLDER_RE.sub(sub, template)


def build_text(slug: str, state: dict[str, Any], lang: str, brief: dict[str, str],
               selected: list[tuple[Path, dict[str, Any]]], skipped: int, manual_root: Path, template: str) -> str:
    lab = LABELS[lang]
    draft = state["draft"]
    brief_target = _brief_section(brief, "Target")
    where, pkg = _where(slug, state, brief_target, lab)
    n_scen = sum(1 for _d, data in selected if data["type"] == "scenario")
    minutes = max(MINUTES_MIN, n_scen * MINUTES_PER_SCENARIO + (len(selected) - n_scen) * MINUTES_PER_SCRIPT)
    blocks = [_case_section(i, d, data, manual_root, pkg, lab) for i, (d, data) in enumerate(selected, start=1)]
    values = {
        "slug": slug,
        "draft": str(draft),
        "next_draft": str(draft + 1),
        "minutes": str(minutes),
        "count": str(len(selected)),
        "skipped_note": lab["skipped"].format(skipped) if skipped else "",
        "outcome": _brief_section(brief, "Outcome") or TODO["brief"].format("Outcome"),
        "where": where,
        "manual_dir": _show(manual_root),
        "setup": _setup_line(slug, state, lab),
        "sample_input": _brief_section(brief, "Sample input") or TODO["brief"].format("Sample input"),
        "invocation": _brief_section(brief, "Invocation") or TODO["brief"].format("Invocation"),
        "cases": "\n\n".join(blocks) if blocks else TODO["no_cases"],
        "delivery_checklist": _delivery_checklist(slug, state.get("target") or brief_target, brief, lab),
        "done_cmd": f'{SM_CMD} done {slug} --owner "{lab["owner_words"]}" --result pass|fail',
    }
    return _render(template, values).rstrip("\n") + "\n"


def _refuse_existing(slug: str, out: Path, draft: int) -> None:
    """manual-test.md exists and no --force: say whether it is stale (older draft) or possibly completed by the agent."""
    shown = core.ascii_safe(_show(out))
    receipts = core.find_receipts(slug, "manual-test")
    if receipts and receipts[-1].get("draft") != draft:
        old = core.ascii_safe(str(receipts[-1].get("draft")))
        raise core.SmError(f"{shown} is for draft-{old}, run is at draft-{draft}: rerun with --force")
    raise core.SmError(f"{shown} exists for draft-{draft} (the agent may have completed it); "
                       "rerun with --force to rebuild it from scratch")


def cmd_manual_test(slug: str, lang: str = "ru", force: bool = False) -> int:
    """Write runs/<slug>/manual-test.md for the owner and fresh input copies. 0 ok; refusals raise core.SmError."""
    state = core.validated_state(slug)
    if state["stage"] != "manual-test":
        stage = core.ascii_safe(str(state["stage"]))
        raise core.SmError(f"run {slug} is at stage {stage}, not manual-test: the owner's manual test is "
                           f"written only for a draft that passed verify and install (see 'sm.py next {slug}')")
    if lang not in LANGS:
        raise core.SmError(f"unknown lang {core.ascii_safe(lang)!r}: use ru or en")
    out = core.run_dir(slug) / "manual-test.md"
    if out.exists() and not force:
        _refuse_existing(slug, out, state["draft"])
    template_path = core.TEMPLATES / f"manual-test-{lang}.template.md"
    if not template_path.is_file():
        raise core.SmError(f"template missing: {core.ascii_safe(_show(template_path))}")
    template = core.template_text(template_path.name)
    brief_path = core.run_dir(slug) / "brief.md"
    brief = core.md_sections(core.read_text(brief_path)) if brief_path.is_file() else {}
    selected, skipped = _select_cases(slug)
    manual_root = _copy_inputs(slug, selected)
    text = build_text(slug, state, lang, brief, selected, skipped, manual_root, template)
    core.write_text_atomic(out, text)
    names = [d.name for d, _data in selected]
    core.append_receipt(slug, "manual-test", {"draft": state["draft"], "cases": names}, state)
    core.save_state(slug, state)
    todo = len(_todo_hits(text))
    print(core.ascii_safe(f"wrote {_show(out)}: {len(names)} cases, test copies in {_show(manual_root)}"))
    if todo:
        print(f"TODO left: {todo} line(s) in manual-test.md; complete them before 'sm.py done {slug}'")
    print(f'Give this file to the owner; the run closes only after his answer: sm.py done {slug} --owner "<his words>" --result pass|fail')
    return 0
