"""
---
name: skill-machine-testkit
description: Data-driven test block for Skill Machine runs - script and scenario cases, unittest suites on a copy of the package, compact verdicts, test receipts and the STOP rule with owner resume.
type: script
inputs: runs/<slug>/tests/cases/<case>/case.json (+ input/, expected/), the draft package, optional package/tests and run tests/ test_*.py; optional owner resume words after STOP; env SM_RUNS_ROOT, SM_WORK_ROOT, SM_INSTALL_ROOT
outputs: compact ASCII lines per case and a final TEST line; exit 0 PASS, 1 FAIL, 2 ERROR or refusal (STOP without resume words)
side_effects: writes tmp/<slug>/test-runs/<timestamp>/ with a copy of the package (keeps the last 3, older ones are removed) and tmp/<slug>/last-test.log; appends test and resume receipts; updates state.json fail_streak, history and receipts
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
from typing import Any

from . import core

EXIT_CODES = {"PASS": 0, "FAIL": 1, "ERROR": 2}
MAX_DETAILS = 15
CLIP = 120
MAX_TIMEOUT = 600
UNITTEST_TIMEOUT = 120
KEEP_TEST_RUNS = 3
LOG_STREAM_CHARS = 8000
MAX_FILE_DIFFS = 3
PYTHON_NAMES = frozenset({"python", "python3"})
SCRIPT_KEYS = frozenset({"type", "why", "cmd", "timeout", "expect", "note"})
EXPECT_KEYS = frozenset({"exit", "stdout_contains", "stdout_not_contains", "files"})
PLACEHOLDERS = ("pkg", "work", "case")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_]+)\}")
STAMP_RE = re.compile(r"^\d{8}-\d{6}-\d{6,}$")
RAN_RE = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
UNIT_NOISE_RE = re.compile(r"^(?:[=\-]{10,}|.* \.\.\. ok)\s*$")  # separators and passing tests: kept in the log only
SCENARIO_SKIP = "scenario (checked in trial and manual test)"
PROSE_NOTE = "note: no executable checks (prose skill)"
NO_CASES_NOTE = "note: no cases in runs/{slug}/tests/cases/ (folders starting with _ are examples)"
STOP_MSG = 'STOP: {streak} failed test runs on draft-{draft}. Show the owner the failing cases; rerun only with --resume "<owner words>"'
SHOW_WIDTH = 100  # chars of one differing line shown on the console
DEAD_PROXY = "http://127.0.0.1:9"  # discard port: network calls through a proxy fail fast
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
ENV_ALLOW = ("SystemRoot", "WINDIR", "PATH")
PACKAGE_COPY = "_package"  # folder of the package copy inside a test-run folder ('_' never clashes with a case name)

# Runs inside the child interpreter. argv: start_dir, top_only ("1"/"0"), extra sys.path entries.
UNIT_BOOTSTRAP = """\
import sys, unittest
from pathlib import Path
start, top_only, extra = sys.argv[1], sys.argv[2] == "1", sys.argv[3:]
sys.path[:0] = [start] + extra
loader = unittest.defaultTestLoader
if top_only:
    suite = unittest.TestSuite(loader.loadTestsFromName(p.stem) for p in sorted(Path(start).glob("test_*.py")))
else:
    suite = loader.discover(start_dir=start, pattern="test_*.py", top_level_dir=start)
result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
sys.exit(0 if result.wasSuccessful() and result.testsRun > 0 else 1)
"""


# ---------- small text helpers ----------

def _clip(text: str, limit: int = CLIP) -> str:
    text = core.ascii_safe(text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _clip_mid(text: str, limit: int = CLIP) -> str:
    """Keep both ends of a long line: error messages put the cause at the end, paths at the start."""
    text = core.ascii_safe(text)
    if len(text) <= limit:
        return text
    head = limit // 3
    return text[:head] + "..." + text[-(limit - head - 3):]


def _cap(lines: list[str], limit: int = MAX_DETAILS) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"... {len(lines) - limit + 1} more lines in the log"]


def _tail(text: str, count: int) -> list[str]:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    return lines[-count:] if count > 0 else []


def _log_stream(text: str) -> str:
    if len(text) <= LOG_STREAM_CHARS:
        return text
    return f"[... first {len(text) - LOG_STREAM_CHARS} chars cut ...]\n" + text[-LOG_STREAM_CHARS:]


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(core.install_root()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


# ---------- child processes ----------

def child_env(work: Path) -> dict[str, str]:
    """Minimal environment built from an allowlist: no tokens (GITHUB_TOKEN, GITEE_TOKEN, ...) or user settings
    leak into skill scripts; temp and home point into work; proxies point at a dead local port (best-effort no network)."""
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    w = str(work)
    env.update(TEMP=w, TMP=w, TMPDIR=w, HOME=w, USERPROFILE=w, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    for key in PROXY_KEYS:
        env[key] = DEAD_PROXY
    env["NO_PROXY"] = ""
    if os.name != "nt":  # POSIX tools read the lower-case names; on Windows names are case-insensitive
        for key in PROXY_KEYS:
            env[key.lower()] = DEAD_PROXY
        env["no_proxy"] = ""
    return env


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if os.name == "nt":
        exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run(
                [str(exe) if exe.is_file() else "taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_process(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> dict[str, Any]:
    """Run a list command without a shell. Never waits much past timeout. Raises OSError if it cannot start."""
    started = time.perf_counter()
    proc = subprocess.Popen(
        cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
    )
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = "", ""
    return {
        "rc": None if timed_out else proc.returncode,
        "out": (out or "").replace("\r\n", "\n"),
        "err": (err or "").replace("\r\n", "\n"),
        "timed_out": timed_out,
        "duration_s": round(time.perf_counter() - started, 2),
    }


# ---------- case.json ----------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(s, str) and s for s in value)


def _files_under(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.rglob("*") if p.is_file()), key=lambda p: p.relative_to(folder).as_posix())


def case_errors(data: Any, case_dir: Path | None = None) -> list[str]:
    """Problems that make a case unusable (each a short fix hint). Empty list = valid case."""
    if not isinstance(data, dict):
        return ["case.json must be a JSON object"]
    kind = data.get("type")
    if kind not in ("script", "scenario"):
        return [f'type must be "script" or "scenario", got {kind!r}']
    errors: list[str] = []
    if not (isinstance(data.get("why"), str) and data["why"].strip()):
        errors.append("why is empty: say which failure this case protects against")
    if kind == "scenario":
        if not (isinstance(data.get("prompt"), str) and data["prompt"].strip()):
            errors.append("prompt is empty: write the owner's request as they would type it")
        if not (_str_list(data.get("check")) and data["check"]):
            errors.append("check must be a non-empty list of strings")
        return errors
    unknown = sorted(set(data) - SCRIPT_KEYS)
    if unknown:
        errors.append(f"unknown keys {unknown}; allowed: {sorted(SCRIPT_KEYS)}")
    cmd = data.get("cmd")
    if not (_str_list(cmd) and cmd):
        errors.append('cmd must be a non-empty list of strings, e.g. ["python", "{pkg}/scripts/x.py", "{work}/input/a.csv"]')
    else:
        bad = sorted({m for arg in cmd for m in PLACEHOLDER_RE.findall(arg) if m not in PLACEHOLDERS})
        if bad:
            errors.append(f"unknown placeholders {bad}; use {{pkg}}, {{work}}, {{case}}")
    if "timeout" in data and not (_is_int(data["timeout"]) and 1 <= data["timeout"] <= MAX_TIMEOUT):
        errors.append(f"timeout must be an integer 1..{MAX_TIMEOUT} (seconds)")
    expect = data.get("expect", {})
    if not isinstance(expect, dict):
        errors.append("expect must be an object")
        expect = {}
    unknown = sorted(set(expect) - EXPECT_KEYS)
    if unknown:
        errors.append(f"unknown expect keys {unknown}; allowed: {sorted(EXPECT_KEYS)}")
    if "exit" in expect and not _is_int(expect["exit"]):
        errors.append("expect.exit must be an integer")
    for key in ("stdout_contains", "stdout_not_contains"):
        if key in expect and not _str_list(expect[key]):
            errors.append(f"expect.{key} must be a list of non-empty strings")
    if "files" in expect and not isinstance(expect["files"], bool):
        errors.append("expect.files must be true or false")
    if case_dir is not None:
        has_expected = bool(_files_under(case_dir / "expected"))
        if expect.get("files") is True and not has_expected:
            errors.append("expect.files is true but expected/ has no files")
        if expect.get("files") is not True and has_expected:
            errors.append('expected/ has files but expect.files is not true: set "files": true or remove expected/')
    return errors


def load_case(case_dir: Path) -> tuple[dict[str, Any] | None, list[str]]:
    """Read and validate case.json. Returns (data, errors); data is None when the file cannot be parsed."""
    path = case_dir / "case.json"
    if not path.is_file():
        return None, ["file is missing"]
    try:
        data = json.loads(core.read_text(path))
    except UnicodeDecodeError:
        return None, ["file is not UTF-8"]
    except json.JSONDecodeError as exc:
        return None, [f"not valid JSON: line {exc.lineno} col {exc.colno}: {exc.msg}"]
    except OSError as exc:
        return None, [f"cannot be read: {exc}"]
    return data, case_errors(data, case_dir)


_PYTHON = sys.executable  # set by cmd_test_slug for each run: the skill's test venv when it declares requirements.txt


def test_python(slug: str, package: Path) -> str:
    """sys.executable, or tmp/<slug>/.venv when the package has requirements.txt. Refuses if that venv is missing:
    sm.py never downloads anything itself."""
    req = package / "requirements.txt"
    if not req.is_file():
        return sys.executable
    venv = core.work_dir(slug) / ".venv"
    python = core.venv_python(venv)
    if python.is_file():
        return str(python)
    raise core.SmError(
        "this skill declares dependencies (requirements.txt) but its test environment is missing. Create it, then rerun: "
        f'python -m venv "{venv}" ; "{python}" -m pip install -r "{req}" '
        "(pip downloads packages: run it only if your client and the owner allow downloads)")


def build_cmd(cmd: list[str], package: Path, work: Path, case_dir: Path) -> list[str]:
    values = {"{pkg}": str(package.resolve()), "{work}": str(work.resolve()), "{case}": str(case_dir.resolve())}
    out = []
    for arg in cmd:
        for key, value in values.items():
            arg = arg.replace(key, value)
        out.append(arg)
    if out and out[0] in PYTHON_NAMES:
        out[0] = _PYTHON
    return out


# ---------- file comparison ----------

def _norm_text(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").rstrip()


def _escape_line(line: bytes) -> str:
    """One line as unambiguous ASCII: escapes for non-ASCII and control chars; invalid UTF-8 shown as bytes."""
    try:
        return line.decode("utf-8").encode("unicode_escape").decode("ascii")
    except UnicodeDecodeError:
        return "<bytes> " + repr(line)[2:-1]


def _show_window(text: str | None, start: int) -> str:
    if text is None:
        return "<end of file>"
    part = text[start:start + SHOW_WIDTH]
    return ("..." if start else "") + "'" + part + "'" + ("..." if len(text) > start + SHOW_WIDTH else "")


def _show_pair(e: bytes | None, a: bytes | None) -> tuple[str, str]:
    """Expected and actual around their first difference. The window is cut from the escaped ASCII text,
    so two different lines never look identical after escaping and clipping."""
    e_txt = None if e is None else _escape_line(e)
    a_txt = None if a is None else _escape_line(a)
    start = 0
    if e_txt is not None and a_txt is not None:
        pos = next((j for j, (x, y) in enumerate(zip(e_txt, a_txt)) if x != y), min(len(e_txt), len(a_txt)))
        if pos > SHOW_WIDTH - 20:
            start = pos - 40
    return _show_window(e_txt, start), _show_window(a_txt, start)


def _text_diff(expected: bytes, actual: bytes, rel: str) -> list[str]:
    exp_lines, act_lines = expected.split(b"\n"), actual.split(b"\n")
    for i in range(max(len(exp_lines), len(act_lines))):
        e = exp_lines[i] if i < len(exp_lines) else None
        a = act_lines[i] if i < len(act_lines) else None
        if e == a:
            continue
        col = 0
        if e is not None and a is not None:
            e_txt, a_txt = e.decode("utf-8", "replace"), a.decode("utf-8", "replace")
            col = next((j for j, (x, y) in enumerate(zip(e_txt, a_txt)) if x != y), min(len(e_txt), len(a_txt)))
        shown_e, shown_a = _show_pair(e, a)
        return [
            f"file {_clip(rel)}: line {i + 1} differs" + (f" at col {col + 1}" if e is not None and a is not None else ""),
            f"  expected: {shown_e}",
            f"  actual:   {shown_a}",
        ]
    return [f"file {_clip(rel)}: differs"]


def compare_file(expected: Path, actual: Path, rel: str) -> list[str]:
    """Empty list if equal. Text suffixes ignore CRLF/LF and trailing whitespace at EOF; others byte-exact."""
    if not actual.is_file():
        return [f"missing file: {_clip(rel)}"]
    exp_b, act_b = expected.read_bytes(), actual.read_bytes()
    if expected.suffix.lower() in core.TEXT_SUFFIXES:
        exp_n, act_n = _norm_text(exp_b), _norm_text(act_b)
        return [] if exp_n == act_n else _text_diff(exp_n, act_n, rel)
    if exp_b == act_b:
        return []
    pos = next((i for i, (x, y) in enumerate(zip(exp_b, act_b)) if x != y), min(len(exp_b), len(act_b)))
    return [f"file {_clip(rel)}: binary differs at byte {pos} (expected {len(exp_b)} bytes, got {len(act_b)})"]


def compare_expected(expected_dir: Path, work: Path) -> list[str]:
    lines: list[str] = []
    bad = 0
    for path in _files_under(expected_dir):
        rel = path.relative_to(expected_dir).as_posix()
        diff = compare_file(path, work / rel, rel)
        if diff:
            bad += 1
            if bad <= MAX_FILE_DIFFS:
                lines.extend(diff)
    if bad > MAX_FILE_DIFFS:
        lines.append(f"... {bad - MAX_FILE_DIFFS} more files differ")
    return lines


# ---------- one case ----------

def run_case(case_dir: Path, package: Path, work: Path, default_timeout: int = 30) -> dict[str, Any]:
    """Run one case in a fresh work dir. Returns {name, type, status, why, duration_s, details, log}."""
    result: dict[str, Any] = {
        "name": case_dir.name, "type": "?", "status": "ERROR", "why": "",
        "duration_s": 0.0, "details": [], "log": [],
    }
    data, errors = load_case(case_dir)
    if isinstance(data, dict):
        if data.get("type") in ("script", "scenario"):
            result["type"] = data["type"]
        if isinstance(data.get("why"), str):
            result["why"] = data["why"].strip()
    if errors:
        result["details"] = _cap([f"case.json: {_clip(e)}" for e in errors])
        result["log"] = [f"case.json: {e}" for e in errors]
        return result
    assert data is not None
    if data["type"] == "scenario":
        result["status"] = "SKIP"
        result["log"] = [SCENARIO_SKIP]
        return result
    if work.exists() and any(work.iterdir()):
        result["details"] = [f"work dir is not empty: {_clip(str(work))}"]
        result["log"] = list(result["details"])
        return result
    return _run_script_case(case_dir, package, work, data, default_timeout, result)


def _run_script_case(case_dir: Path, package: Path, work: Path, data: dict[str, Any],
                     default_timeout: int, result: dict[str, Any]) -> dict[str, Any]:
    expect = data.get("expect", {})
    timeout = int(data.get("timeout", default_timeout))
    work.mkdir(parents=True, exist_ok=True)
    if (case_dir / "input").is_dir():
        shutil.copytree(case_dir / "input", work / "input", dirs_exist_ok=True)
    cmd = build_cmd(data["cmd"], package, work, case_dir)
    log = [f"cmd: {cmd}", f"cwd: {work}", f"timeout: {timeout}s"]
    try:
        proc = run_process(cmd, work, child_env(work), timeout)
    except OSError as exc:
        result["details"] = [f"cannot start {_clip(cmd[0], 60)}: {_clip(str(exc), 80)}"]
        result["log"] = log + result["details"]
        return result
    result["duration_s"] = proc["duration_s"]
    out, err = proc["out"], proc["err"]
    details: list[str] = []
    if proc["timed_out"]:
        details.append(f"timeout after {timeout}s: process killed")
        details.extend(f"  stderr| {_clip_mid(ln, CLIP - 10)}" for ln in _tail(err, 3))
        details.extend(f"  stdout| {_clip_mid(ln, CLIP - 10)}" for ln in _tail(out, 3))
    else:
        want = expect.get("exit", 0)
        exit_bad = proc["rc"] != want
        if exit_bad:
            details.append(f"exit: expected {want}, got {proc['rc']}")
            details.extend(f"  stderr| {_clip_mid(ln, CLIP - 10)}" for ln in _tail(err, 5))
        stdout_bad = False
        for text in expect.get("stdout_contains", []):
            if text.replace("\r\n", "\n") not in out:
                stdout_bad = True
                details.append(f"stdout missing: {_clip(ascii(text))}")
        for text in expect.get("stdout_not_contains", []):
            if text.replace("\r\n", "\n") in out:
                stdout_bad = True
                details.append(f"stdout has forbidden text: {_clip(ascii(text))}")
        if stdout_bad or (exit_bad and not err.strip()):
            tail = _tail(out, 5)
            details.extend(f"  stdout| {_clip_mid(ln, CLIP - 10)}" for ln in tail)
            if not tail:
                details.append("  stdout| <empty>")
        if expect.get("files"):
            details.extend(compare_expected(case_dir / "expected", work))
    result["status"] = "FAIL" if details else "PASS"
    result["details"] = _cap(details)
    log.append(f"exit: {'timeout' if proc['timed_out'] else proc['rc']}  duration: {proc['duration_s']:.2f}s")
    log.extend(details)
    log.append("--- stdout")
    log.append(_log_stream(out).rstrip())
    log.append("--- stderr")
    log.append(_log_stream(err).rstrip())
    result["log"] = log
    return result


# ---------- unittest suites ----------

def unittest_dirs(run_folder: Path, package: Path) -> list[tuple[str, Path, bool]]:
    """(label, dir, top_only). The run tests/ folder is loaded top-level only, so tests/cases/ never runs."""
    found: list[tuple[str, Path, bool]] = []
    pkg_tests = package / "tests"
    if pkg_tests.is_dir() and any(pkg_tests.glob("test_*.py")):
        found.append(("package/tests", pkg_tests, False))
    run_tests = run_folder / "tests"
    if run_tests.is_dir() and any(run_tests.glob("test_*.py")):
        found.append(("run/tests", run_tests, True))
    return found


def run_unittests(test_dir: Path, package: Path, work: Path, label: str | None = None,
                  top_only: bool = False) -> dict[str, Any]:
    """Run test_*.py in an isolated child python. Returns {dir, status, tests_run, tail, duration_s, output}."""
    result: dict[str, Any] = {
        "dir": label or test_dir.as_posix(), "status": "ERROR", "tests_run": 0,
        "tail": "", "duration_s": 0.0, "output": "",
    }
    work.mkdir(parents=True, exist_ok=True)
    extra = [str(package.resolve())]
    if (package / "scripts").is_dir():
        extra.append(str((package / "scripts").resolve()))
    cmd = [_PYTHON, "-I", "-B", "-X", "utf8", "-c", UNIT_BOOTSTRAP,
           str(test_dir.resolve()), "1" if top_only else "0", *extra]
    try:
        proc = run_process(cmd, work, child_env(work), UNITTEST_TIMEOUT)
    except OSError as exc:
        result["tail"] = _clip(f"cannot start python: {exc}")
        return result
    output = (proc["out"] + "\n" + proc["err"]).strip()
    runs = RAN_RE.findall(output)
    tests_run = int(runs[-1]) if runs else 0
    short = "\n".join(ln for ln in output.split("\n") if not UNIT_NOISE_RE.match(ln))
    if proc["timed_out"]:
        status = "FAIL"
        tail = [f"timeout after {UNITTEST_TIMEOUT}s: process killed"] + _tail(short, MAX_DETAILS - 1)
    else:
        status = "PASS" if proc["rc"] == 0 and tests_run > 0 else "FAIL"
        tail = _tail(short, MAX_DETAILS)
        if tests_run == 0:
            tail = ["0 tests ran: test_*.py files hold no runnable TestCase"] + _tail(short, MAX_DETAILS - 1)
    result.update(
        status=status, tests_run=tests_run, duration_s=proc["duration_s"],
        tail="\n".join(_clip_mid(ln) for ln in tail[-MAX_DETAILS:]), output=_log_stream(output),
    )
    return result


# ---------- test-run folders ----------

def _new_stamp_dir(base: Path) -> Path:
    now = datetime.now(timezone.utc)
    head, micro = now.strftime("%Y%m%d-%H%M%S"), now.microsecond
    while True:
        path = base / f"{head}-{micro:06d}"
        try:
            path.mkdir(parents=True, exist_ok=False)
            return path
        except FileExistsError:
            micro += 1


def _force_remove(func: Any, path: str, _exc: Any) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def prune_test_runs(base: Path, keep: int = KEEP_TEST_RUNS) -> list[str]:
    """Delete all but the newest `keep` timestamp folders directly under base. Returns problems (not raised)."""
    if not base.is_dir():
        return []
    stamps = sorted(d for d in base.iterdir() if d.is_dir() and STAMP_RE.match(d.name))
    problems: list[str] = []
    for old in stamps[: max(len(stamps) - keep, 0)]:
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(old, onexc=_force_remove)
            else:
                shutil.rmtree(old, onerror=_force_remove)
        except OSError as exc:
            problems.append(f"could not remove old test run {old.name}: {exc}")
    return problems


# ---------- runner errors never kill the run ----------

def _runner_error(exc: Exception) -> str:
    return f"runner error: {type(exc).__name__}: {exc}"


def _case_meta(case_dir: Path) -> tuple[str, str]:
    """(type, why) from case.json for an error result; ("?", "") when the file cannot tell."""
    try:
        data, _errors = load_case(case_dir)
    except Exception:  # noqa: BLE001 - only used to label an error result
        return "?", ""
    if not isinstance(data, dict):
        return "?", ""
    kind = data.get("type") if data.get("type") in ("script", "scenario") else "?"
    why = data["why"].strip() if isinstance(data.get("why"), str) else ""
    return kind, why


def safe_run_case(case_dir: Path, package: Path, work: Path) -> dict[str, Any]:
    """run_case, but an unexpected exception becomes an ERROR result instead of ending the whole test run."""
    try:
        return run_case(case_dir, package, work)
    except Exception as exc:  # noqa: BLE001 - one broken case must still get a verdict
        trace = traceback.format_exc().rstrip()
        kind, why = _case_meta(case_dir)
        return {
            "name": case_dir.name, "type": kind, "status": "ERROR", "why": why, "duration_s": 0.0,
            "details": [_clip(_runner_error(exc))],
            "log": [_runner_error(exc), trace],
        }


def safe_run_unittests(test_dir: Path, package: Path, work: Path, label: str, top_only: bool) -> dict[str, Any]:
    """run_unittests, but an unexpected exception becomes an ERROR result instead of ending the whole test run."""
    try:
        return run_unittests(test_dir, package, work, label=label, top_only=top_only)
    except Exception as exc:  # noqa: BLE001 - one broken suite must still get a verdict
        return {
            "dir": label, "status": "ERROR", "tests_run": 0, "duration_s": 0.0,
            "tail": _clip(_runner_error(exc)),
            "output": _runner_error(exc) + "\n" + traceback.format_exc().rstrip(),
        }


# ---------- package copy ----------

def copy_package(package: Path, dest: Path) -> Path:
    """Copy the draft package once per test run; cases and unittests use the copy, the draft stays untouched."""
    try:
        shutil.copytree(package, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    except (OSError, shutil.Error) as exc:
        raise core.SmError(f"cannot copy the package to the test folder {dest}: {exc}") from None
    return dest


def _hash_or_none(package: Path) -> str | None:
    try:
        return core.tree_hash(package)
    except core.SmError:
        return None


# ---------- STOP and resume ----------

def stop_message(streak: int, draft: int) -> str:
    return STOP_MSG.format(streak=streak, draft=draft)


def check_stop(state: dict[str, Any] | None, resume: str | None) -> int | None:
    """Refuse a test run after FAIL_STREAK_STOP failed runs unless the owner's words are given,
    and refuse --resume when there is no STOP. No side effects: nothing is written here.

    Returns the fail streak that the owner's words will clear, or None when no resume is due.
    """
    streak = int(state.get("fail_streak") or 0) if state is not None else 0
    if streak < core.FAIL_STREAK_STOP:
        if resume:
            raise core.SmError(f"--resume is only for a STOP: the run has {streak} failed test runs in a row "
                               f"(STOP at {core.FAIL_STREAK_STOP}); run the test without --resume")
        return None
    assert state is not None
    if not resume:
        raise core.SmError(stop_message(streak, state["draft"]))
    return streak


def record_resume(slug: str, state: dict[str, Any], resume: str, streak: int) -> str:
    """Append a resume receipt, add a history entry, reset fail_streak and save the state.
    Called only when the test run is ready to start, so a run that cannot start never spends the owner's words.
    Returns a line to print."""
    core.append_receipt(slug, "resume", {"draft": state["draft"], "owner": resume, "fail_streak_before": streak},
                        state=state)
    state["history"].append({"ts": core.now_iso(), "event": "resume", "owner": resume, "draft": state["draft"]})
    state["fail_streak"] = 0
    core.save_state(slug, state)
    return f"RESUME: owner words recorded; fail streak {streak} -> 0 on draft-{state['draft']}"


# ---------- the test command ----------

def _overall(cases: list[dict[str, Any]], units: list[dict[str, Any]], has_scripts: bool,
             changed: bool, notes: list[str], slug: str) -> str:
    statuses = [c["status"] for c in cases if c["status"] != "SKIP"] + [u["status"] for u in units]
    executed = sum(1 for c in cases if c["type"] == "script" and c["status"] in ("PASS", "FAIL")) + len(units)
    if changed:
        statuses.append("ERROR")
    if "ERROR" in statuses:
        return "ERROR"
    if "FAIL" in statuses:
        return "FAIL"
    if not cases and not units:
        notes.append(NO_CASES_NOTE.format(slug=slug))
        return "FAIL"
    if executed == 0 and has_scripts:
        notes.append("note: package has scripts/ but no script case or unittest ran: add script cases (3+)")
        return "FAIL"
    if executed == 0:
        notes.append(PROSE_NOTE)
    return "PASS"


def _case_lines(case: dict[str, Any]) -> list[str]:
    name = core.ascii_safe(case["name"])
    if case["status"] == "SKIP":
        return [f"SKIP  {name}  {SCENARIO_SKIP}"]
    lines = [f"{case['status']:<5} {name}  {case['duration_s']:.2f}s"]
    if case["status"] != "PASS":
        lines.append(f"      why: {_clip(case['why'] or '-')}")
        lines.extend(f"      {d}" for d in case["details"][:MAX_DETAILS])
    return lines


def _unit_lines(unit: dict[str, Any]) -> list[str]:
    lines = [f"{unit['status']:<5} unittest {unit['dir']}  {unit['tests_run']} tests  {unit['duration_s']:.2f}s"]
    if unit["status"] != "PASS" and unit["tail"]:
        lines.extend(f"      {ln}" for ln in unit["tail"].split("\n")[-MAX_DETAILS:])
    return lines


def _has_scripts(package: Path) -> bool:
    scripts = package / "scripts"
    return scripts.is_dir() and any(p.is_file() for p in scripts.rglob("*"))


def cmd_test_slug(slug: str, draft: int | None = None, resume: str | None = None) -> int:
    """Run every case and unittest suite of a draft on a copy of its package, print compact verdicts,
    write the log and a test receipt. After FAIL_STREAK_STOP failed runs it refuses unless the owner's
    resume words are given."""
    core.check_slug(slug)
    run_folder = core.run_dir(slug)
    if not run_folder.is_dir():
        raise core.SmError(f"no run folder for {slug!r}: start it with 'sm.py new {slug}'")
    state = core.validated_state(slug) if core.has_state(slug) else None
    resume = (resume or "").strip() or None
    latest = core.latest_draft(slug)
    n = draft if draft is not None else (state["draft"] if state else latest)
    if n is None:
        raise core.SmError(f"no draft in runs/{slug}/revisions/: build revisions/draft-1/{slug}/ first")
    package = core.draft_package(slug, n)
    if not (package / "SKILL.md").is_file():
        raise core.SmError(f"no package for draft-{n}: expected runs/{slug}/revisions/draft-{n}/{slug}/SKILL.md")
    # STOP is checked before anything is written; the resume itself is recorded only once the run can start.
    resume_streak = check_stop(state, resume)
    global _PYTHON
    _PYTHON = test_python(slug, package)
    first_lines: list[str] = []
    if draft is None and state is not None and latest is not None and latest > n:
        first_lines.append(f"note: draft-{latest} exists but the run is at draft-{n}; testing draft-{n}")
    for line in first_lines:
        print(core.ascii_safe(line))

    started = time.perf_counter()
    started_iso = core.now_iso()
    # Fingerprints of what this verdict is about, taken before any case runs.
    hash_before = core.tree_hash(package)
    cases_before = core.cases_hash(slug)
    runner = core.runner_hash()
    runs_base = core.work_dir(slug) / "test-runs"
    base = _new_stamp_dir(runs_base)
    pkg_copy = copy_package(package, base / PACKAGE_COPY / package.name)
    copy_before = _hash_or_none(pkg_copy)
    if copy_before != hash_before:
        raise core.SmError(f"the package copy in {base} differs from draft-{n}: was the package edited during the copy? Run the test again")
    if resume_streak is not None:
        assert state is not None and resume is not None
        resumed = record_resume(slug, state, resume, resume_streak)
        first_lines.append(resumed)
        print(core.ascii_safe(resumed))
    cases = [safe_run_case(c, pkg_copy, base / c.name) for c in core.list_cases(slug)]
    units = [
        safe_run_unittests(tdir, pkg_copy, base / f"_unittest-{label.split('/')[0]}", label, top_only)
        for label, tdir, top_only in unittest_dirs(run_folder, pkg_copy)
    ]
    hash_after = _hash_or_none(package)
    copy_after = _hash_or_none(pkg_copy)
    notes: list[str] = []
    if hash_after != hash_before:
        notes.append(f"ERROR: package changed during tests (draft-{n}): cases must write only under {{work}}; restore the package")
    if copy_after != copy_before:
        notes.append(f"ERROR: cases wrote into {{pkg}} (a copy; draft-{n} is untouched): skill scripts must write only "
                     "to paths they are given, never next to themselves")
    if core.cases_hash(slug) != cases_before:
        notes.append(f"ERROR: runs/{slug}/tests/cases/ changed during tests: cases must write only under {{work}}")
    changed = bool(notes)
    status = _overall(cases, units, _has_scripts(package), changed, notes, slug)
    duration = round(time.perf_counter() - started, 2)

    receipt = {
        "draft": n,
        "package_hash": hash_before,
        "cases_hash": cases_before,
        "runner_hash": runner,
        "status": status,
        "cases": {c["name"]: c["status"] for c in cases if c["status"] != "SKIP"},
        "skipped": [c["name"] for c in cases if c["status"] == "SKIP"],
        "unittest": [{"dir": u["dir"], "status": u["status"], "tests_run": u["tests_run"]} for u in units],
        "duration_s": duration,
    }
    core.append_receipt(slug, "test", receipt, state=state)
    streak: int | None = None
    if state is not None:
        if n == state.get("draft"):
            state["fail_streak"] = 0 if status == "PASS" else int(state.get("fail_streak") or 0) + 1
            streak = state["fail_streak"]
        core.save_state(slug, state)

    counts = {s: sum(1 for c in cases if c["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
    unit_pass = sum(1 for u in units if u["status"] == "PASS")
    log_path = core.work_dir(slug) / "last-test.log"
    final = (f"TEST {status} draft-{n}  cases {counts['PASS']}/{counts['FAIL']}/{counts['ERROR']}"
             f"  unittest {unit_pass}/{len(units) - unit_pass}  log: {_rel(log_path)}")
    problems = prune_test_runs(runs_base)
    stop = stop_message(streak, n) if streak is not None and streak >= core.FAIL_STREAK_STOP else None
    header = first_lines + [
        f"package: {package}",
        f"package copy: {pkg_copy}",
        f"work: {base}",
        f"hash before: {hash_before}",
        f"hash after:  {hash_after or '<package gone>'}",
        f"cases hash:  {cases_before}",
        f"runner hash: {runner}",
    ]
    _write_log(log_path, slug, n, started_iso, header, cases, units, notes + problems, final, stop)

    for case in cases:
        for line in _case_lines(case):
            print(line)
    for unit in units:
        for line in _unit_lines(unit):
            print(line)
    for note in notes:
        print(_clip(note, 200))
    print(core.ascii_safe(final))
    if stop:
        print(stop)
    return EXIT_CODES[status]


def _write_log(path: Path, slug: str, n: int, started_iso: str, header: list[str],
               cases: list[dict[str, Any]], units: list[dict[str, Any]], notes: list[str],
               final: str, stop: str | None) -> None:
    lines = [
        f"sm.py test {slug} draft-{n}",
        f"started: {started_iso}",
        f"python: {_PYTHON}",
        *header,
        "",
    ]
    for case in cases:
        lines.append(f"== case {case['name']} [{case['type']}] {case['status']} {case['duration_s']:.2f}s")
        lines.append(f"why: {case['why'] or '-'}")
        lines.extend(case["log"])
        lines.append("")
    for unit in units:
        lines.append(f"== unittest {unit['dir']} {unit['status']} tests_run={unit['tests_run']} {unit['duration_s']:.2f}s")
        lines.append(unit["output"])
        lines.append("")
    lines.extend(notes)
    lines.append(final)
    if stop:
        lines.append(stop)
    core.write_text_atomic(path, "\n".join(lines) + "\n")
