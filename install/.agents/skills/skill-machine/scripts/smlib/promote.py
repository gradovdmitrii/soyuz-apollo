"""
---
name: skill-machine-promote
description: Plan and apply the install of a verified Skill Machine draft into a live skill folder (project or system), with SHA-256 checks and receipts.
type: script
inputs: cmd_promote(slug, to, apply, plan_hash, owner, git_status); reads runs/<slug>/state.json, revisions/draft-N/<slug>/ and the destination skill folder
outputs: ASCII plan or install report on stdout; exit 0 ok, 1 apply would be refused (stage, verify, needs or dirty); SmError (CLI exit 2) for a refusal or a failed install that was rolled back
side_effects: appends promote-plan / promote-apply / promote-rollback receipts; with apply, stages every file as <file>.sm-tmp, backs up overwritten files to system-projects/skill-machine/tmp/<slug>/promote-backup/<UTC stamp>/, then replaces files in <install>/projects/<name>/.agents/skills/<slug>/ or <install>/.agents/skills/<slug>/ and records state.installed; on any failure before the promote-apply receipt is written restores the backup and removes only the files and folders this apply created; re-checks each dest file right before replacing it, so a file another process wrote after the backup is left alone
destructive: false
requires_owner: true
version: 0.5.0
origin: Soyuz-Apollo Framework | by Claude Code (Opus 5.5) | 2026-11
---
"""
from __future__ import annotations

from datetime import datetime, timezone
import fnmatch
import json
import stat
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

from smlib import core

SM_CMD = "python -B .agents/skills/skill-machine/scripts/sm.py"
TMP_SUFFIX = ".sm-tmp"
BACKUP_DIR = "promote-backup"  # under core.work_dir(slug)
GIT_TIMEOUT_S = 30
UNLINK_RETRIES = 3  # rollback deletes: retries on PermissionError (Windows: antivirus or indexer lock)
UNLINK_WAIT_S = 0.1
# File names that may hold secrets (B3). Matched case-insensitively on every file of the package, shipped or not.
# No exceptions: .env.example and id_rsa.pub are refused too (a copied secret keeps its name); the owner renames
# or removes such a file. The "*.pem.*" group catches a key renamed with one more suffix (server.pem.bak).
SECRET_NAME_PATTERNS = ("*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", ".env", ".env.*", "*.env",
                        "*.pem.*", "*.key.*", "*.p12.*", "*.pfx.*", "*.env.*")

GitStatusFn = Callable[[list[Path]], list[str]]


# ---------- destination ----------

def dest_for(target: str, slug: str) -> Path:
    """Live skill folder for a target: 'project:<name>' or 'system'."""
    core.check_slug(slug)
    target = (target or "").strip()
    if target == "system":
        return core.install_root() / ".agents" / "skills" / slug
    if target == "library":
        return core.install_root() / "system-projects" / "skill-library" / "skills" / slug
    if target.startswith("project:"):
        name = target[len("project:"):]
        if not core.SLUG_RE.match(name):
            raise core.SmError(f"invalid project name {name!r} in target: use kebab-case ASCII")
        return core.install_root() / "projects" / name / ".agents" / "skills" / slug
    raise core.SmError(f"invalid target {target!r}: use library, project:<name> or system")


def _rel(path: Path) -> str:
    """Path relative to the install root (posix); absolute posix if it lies outside."""
    try:
        return path.resolve().relative_to(core.install_root()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _linked(path: Path) -> bool:
    """Treat symlinks and Windows reparse points (including junctions) as links."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def guard_path(path: Path) -> None:
    root = core.install_root().resolve()
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise core.SmError("promotion or retirement path is outside the installation") from None
    current = root
    for part in relative.parts:
        current /= part
        if _linked(current):
            raise core.SmError(f"promotion or retirement path component is linked: {current.name}")
    if not path.resolve().is_relative_to(root):
        raise core.SmError("promotion or retirement path resolves outside the installation")


# ---------- git status (injectable) ----------

def _find_repo(path: Path) -> Path | None:
    """Nearest folder at or above path (or its nearest existing ancestor) that holds a .git entry.

    The search stops at the install root: a repository above the installation does not count.
    """
    root = core.install_root()
    start = path
    while not start.exists() and start != start.parent:
        start = start.parent
    start = start.resolve()
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            return folder
        if folder == root:
            break
    return None


def _parse_porcelain_z(out: str) -> list[str]:
    """Paths from 'git status --porcelain -z' output. Renames carry the old path as an extra entry."""
    paths: list[str] = []
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if status[0] in "RC":
            i += 1  # skip the original path of a rename or copy
    return paths


def git_status(paths: list[Path]) -> list[str]:
    """Uncommitted or untracked files under each path, relative to the install root.

    Returns [] for a path that does not exist or is not inside a Git repository under the install root
    (build_plan then refuses overwrites there via NEEDS).
    Raises SmError when git is not installed or fails: a silent [] could hide changes about to be overwritten.
    """
    found: list[str] = []
    for path in paths:
        if not path.exists():
            continue
        repo = _find_repo(path)
        if repo is None:
            continue
        spec = path.resolve().relative_to(repo).as_posix()
        cmd = ["git", "-C", str(repo), "status", "--porcelain", "-z", "--untracked-files=all", "--", spec]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=GIT_TIMEOUT_S)
        except FileNotFoundError as exc:
            raise core.SmError(f"git not found on PATH: cannot check {_rel(path)} for uncommitted changes; "
                               f"tell the owner") from exc
        except subprocess.TimeoutExpired as exc:
            raise core.SmError(f"git status timed out in {_rel(repo)}") from exc
        if proc.returncode != 0:
            first = (proc.stderr or "").strip().splitlines()[:1]
            raise core.SmError(f"git status failed in {_rel(repo)}: {first[0] if first else 'exit ' + str(proc.returncode)}")
        found.extend(_rel(repo / p) for p in _parse_porcelain_z(proc.stdout))
    return sorted(set(found))


_git_status_default = git_status


# ---------- plan ----------

def _looks_secret(name: str) -> bool:
    """True for a file name that may hold a secret (B3). Case-insensitive; only the name is checked, never the content."""
    low = name.casefold()
    return any(fnmatch.fnmatchcase(low, pattern) for pattern in SECRET_NAME_PATTERNS)


def _exclusion(rel: Path) -> tuple[str, str]:
    """Label and reason for a package file that does not ship (case-insensitive, like core.is_package_file).
    Folders are reported once."""
    parts = rel.parts
    for i, part in enumerate(parts[:-1]):
        label = "/".join(parts[: i + 1]) + "/"
        low = part.casefold()
        if part.startswith("."):
            return label, "hidden folder"
        if low == "__pycache__":
            return label, "python cache"
        if low in core.PACKAGE_EXCLUDE_DIRS:
            return label, "dev-only folder"
    name = rel.name
    if name.startswith("."):
        return rel.as_posix(), "hidden file"
    if name.casefold().endswith((".pyc", ".pyo")):
        return rel.as_posix(), "compiled python"
    if core.PACKAGE_EXCLUDE_FILE_RE.match(name):
        return rel.as_posix(), "test file"
    return rel.as_posix(), "excluded"


def _dest_action(dest: Path, rel: Path, sha: str) -> str:
    target = dest / rel
    for parent in reversed(rel.parents[:-1]):  # a, a/b for a/b/c.txt; '.' is dest itself
        if (dest / parent).exists() and not (dest / parent).is_dir():
            raise core.SmError(f"destination has a file where a folder is needed: {_rel(dest / parent)}")
    if target.is_dir():
        raise core.SmError(f"destination has a folder where a file goes: {_rel(target)}")
    if not target.exists():
        return "new"
    return "same" if core.sha256_file(target) == sha else "overwrite"


def _extra_in_dest(dest: Path, shipped: set[str]) -> list[str]:
    """Files already in dest that the package does not ship. Hidden, cache and compiled files are skipped as noise."""
    if not dest.is_dir():
        return []
    shipped_cf = {p.casefold() for p in shipped}
    extra = []
    for path in dest.rglob("*"):
        rel = path.relative_to(dest)
        if any(part.startswith(".") or part.casefold() == "__pycache__" for part in rel.parts):
            continue
        if path.suffix.lower() in {".pyc", ".pyo"} or path.name.endswith(TMP_SUFFIX):
            continue
        if path.is_file() and rel.as_posix().casefold() not in shipped_cf:
            extra.append(rel.as_posix())
    return sorted(extra)


def _plan_hash(dest: str, draft: int, package_hash: str, files: list[dict[str, str]]) -> str:
    canon = json.dumps({"dest": dest, "draft": draft, "package_hash": package_hash, "files": files},
                       sort_keys=True, separators=(",", ":"))
    return core.sha256_bytes(canon.encode("utf-8"))


def build_plan(slug: str, to: str | None = None, git_status: GitStatusFn | None = None,
               state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compute what promote would copy. Read-only."""
    status_fn = git_status if git_status is not None else _git_status_default
    if state is None:
        state = core.validated_state(slug)
    draft = state.get("draft")
    if not isinstance(draft, int) or draft < 1:
        raise core.SmError(f"state.json of {slug!r} has no valid draft number")
    target = to or state.get("target")
    if not target:
        raise core.SmError("no install target: choose library, project:<name> or system")
    if state.get("target") == "trial" or target == "trial":
        raise core.SmError("trial target never installs; run manual-test on the draft")
    dest = dest_for(target, slug)
    guard_path(dest)
    if dest.exists() and not dest.is_dir():
        raise core.SmError(f"destination exists and is not a folder: {_rel(dest)}")
    source = core.draft_package(slug, draft)
    package_hash = core.tree_hash(source)

    files: list[dict[str, str]] = []
    excluded: dict[str, list[Any]] = {}
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if _looks_secret(rel.name) and (path.is_file() or path.is_symlink()):
            raise core.SmError(f"possible secret in draft-{draft}: {rel.as_posix()}; "
                               f"do not install, stop and tell the owner (B3)")
        if path.is_symlink():
            excluded[rel.as_posix()] = ["symlink", 1]
            continue
        if not path.is_file():
            continue
        if core.is_package_file(rel):
            sha = core.sha256_file(path)
            files.append({"path": rel.as_posix(), "sha256": sha, "action": _dest_action(dest, rel, sha)})
        else:
            label, reason = _exclusion(rel)
            excluded.setdefault(label, [reason, 0])[1] += 1
    files.sort(key=lambda f: f["path"])
    if not files:
        raise core.SmError(f"nothing to install: draft-{draft} ships no files")

    dest_rel = _rel(dest)
    needs: list[str] = []
    if target.startswith("project:"):
        name = target[len("project:"):]
        if not (core.install_root() / "projects" / name / "AGENTS.md").is_file():
            needs.append(f"python sa.py init {name}")
    if target == "library":
        sphere = core.install_root() / "system-projects" / "skill-library"
        if not (sphere / "AGENTS.md").is_file():
            needs.append("python sa.py init --system skill-library")
        if not (core.install_root() / ".agents" / "sa" / "library.py").is_file():
            needs.append("a Station with the Skill Library catalog command")
        if not dest.resolve().is_relative_to(core.install_root().resolve()):
            raise core.SmError("library skill points outside the installation")
    overwrites = sum(1 for f in files if f["action"] == "overwrite")
    if overwrites and _find_repo(dest) is None:
        needs.append(f"put {dest_rel} under Git and commit it: dest is not in a Git repo, "
                     f"so overwriting {overwrites} file(s) could not be undone")
    after: list[str] = []
    commit = (f'python sa.py commit {dest_rel} -m "Install {slug} draft-{draft}" '
              f"--agent <harness> --model <model>")
    if target == "library":
        commit = commit.replace(f"{dest_rel} -m", f"{dest_rel} system-projects/skill-library/index.md -m")
    if target == "system":
        after.append("python sa.py sync")
        commit += " --core"
    venv = core.runtime_venv(target, slug)
    if (source / "requirements.txt").is_file() and venv is not None:
        venv_rel = _rel(venv)
        after.append(f'python -m venv "{venv_rel}"')
        after.append(f'"{_rel(core.venv_python(venv))}" -m pip install -r "{dest_rel}/requirements.txt"  '
                     "(downloads packages: only with the owner's consent)")
    after.append(commit)

    return {
        "slug": slug,
        "draft": draft,
        "package_hash": package_hash,
        "source": _rel(source),
        "dest": dest_rel,
        "target": target,
        "files": files,
        "excluded": [{"path": label, "reason": reason if n == 1 else f"{reason} ({n} files)"}
                     for label, (reason, n) in sorted(excluded.items())],
        "extra_in_dest": _extra_in_dest(dest, {f["path"] for f in files}),
        "needs": needs,
        "after": after,
        "dirty": sorted(status_fn([dest])),
        "plan_hash": _plan_hash(dest_rel, draft, package_hash, files),
    }


# ---------- output ----------

def _out(line: str = "") -> None:
    print(core.ascii_safe(line))


def _print_plan(plan: dict[str, Any], state_target: str | None) -> None:
    counts = {a: sum(1 for f in plan["files"] if f["action"] == a) for a in ("new", "overwrite", "same")}
    _out(f"PROMOTE PLAN {plan['slug']} draft-{plan['draft']} -> {plan['dest']}")
    note = "" if plan["target"] == state_target else f" (from --to; state target: {state_target or 'none'})"
    _out(f"target {plan['target']}{note}")
    _out(f"source {plan['source']}")
    _out(f"package_hash {plan['package_hash']}")
    _out(f"FILES {len(plan['files'])}: new {counts['new']}, overwrite {counts['overwrite']}, same {counts['same']}")
    for f in plan["files"]:
        _out(f"  {f['action']:<9} {f['path']}  {f['sha256']}")
    _out(f"EXCLUDED {len(plan['excluded'])} (not shipped)")
    for e in plan["excluded"]:
        _out(f"  {e['path']}  {e['reason']}")
    _out(f"EXTRA IN DEST {len(plan['extra_in_dest'])} (kept, never deleted)")
    for p in plan["extra_in_dest"]:
        _out(f"  {p}")
    if plan["target"] == "system":
        _out("NOTE system target changes the core (.agents/): apply only on a named owner command (one-time B6 exception)")
    if plan["needs"]:
        _out("NEEDS (the owner does these first; do not do them yourself)")
        for cmd in plan["needs"]:
            _out(f"  {cmd}")
    if plan["dirty"]:
        _out("DIRTY (uncommitted changes in dest; the owner commits or reverts them first)")
        for p in plan["dirty"]:
            _out(f"  {p}")
    _out("AFTER APPLY (offer to the owner; do not run them yourself)")
    for cmd in plan["after"]:
        _out(f"  {cmd}")
    _out(f"PLAN {plan['plan_hash']}")


def _check_owner_quote(owner: str | None) -> str:
    """The owner's exact answer must be given. Any non-empty answer counts (a short 'yes' is valid)
    because the agent's question, not the answer, names the install: destination and plan hash."""
    quote = (owner or "").strip()
    if not quote:
        raise core.SmError("owner words required: show the plan, ask the owner whether to install it "
                           "(name the destination and the plan hash), and pass the owner's exact answer with --owner")
    return quote


def _check_verified(state: dict[str, Any], plan: dict[str, Any]) -> None:
    n = plan["draft"]
    if state.get("stage") != "install":
        raise core.SmError(f"install only at stage install (now: {state.get('stage')}): run '{SM_CMD} next {plan['slug']}'")
    verified = state.get("verified_hash")
    if not verified:
        raise core.SmError(f"install only a verified draft: draft-{n} has no verified hash; pass the verify stage first")
    if verified != plan["package_hash"]:
        raise core.SmError(f"draft-{n} changed after verify: copy it to draft-{n + 1} "
                           f"and run the cases/build/verify stages again")


def _apply_blockers(state: dict[str, Any], plan: dict[str, Any]) -> list[str]:
    """Everything apply would refuse for, except the plan hash and the owner quote. Empty means ready."""
    blockers: list[str] = []
    try:
        _check_verified(state, plan)
    except core.SmError as exc:
        blockers.append(str(exc))
    if plan["needs"]:
        blockers.append("NEEDS is not empty: show it to the owner; the owner does those steps first")
    if plan["dirty"]:
        blockers.append("DIRTY is not empty: the owner commits or reverts those files first")
    return blockers


# ---------- apply ----------
#
# Whole-package install: either the new complete package or the previous one stays live.
# 1. stage: every new/overwrite file is written next to its target as <file>.sm-tmp and hash-checked;
# 2. back up: every live file that will be overwritten is byte-copied to work_dir/promote-backup/<stamp>/ and hash-checked;
# 3. swap: right before each move, dest is checked again ('new' path still free, overwritten file still holds
#    the backed-up bytes); then the staged file replaces its target (core.replace_with_retry) and is re-hashed;
# 4. record: the promote-apply receipt. It is the commit point: a failure before it is written is rolled back.
# Any failure up to step 4 undoes exactly what this apply did (see _roll_back) and raises SmError.

class _InstallError(Exception):
    """A check inside apply failed; the message is the reason shown to the owner."""


class _Journal:
    """What this apply has done so far, so a failure undoes exactly that and nothing else."""

    def __init__(self) -> None:
        self.current = "-"                          # plan path being handled (for error text)
        self.created_dirs: list[Path] = []          # folders this apply created, parents first
        self.staged: list[Path] = []                # <file>.sm-tmp files this apply wrote
        self.backups: dict[str, Path] = {}          # plan path -> backup copy of the live file
        self.old_sha: dict[str, str] = {}           # plan path -> sha256 of the live file before the install
        self.replaced: list[dict[str, str]] = []    # plan entries already swapped into dest, in order


def _tmp_for(path: Path) -> Path:
    return path.with_name(path.name + TMP_SUFFIX)


def _occupied(path: Path) -> bool:
    """True if anything lives at path, a dangling symlink included."""
    return path.exists() or path.is_symlink()


def _os_reason(exc: OSError) -> str:
    return f"{type(exc).__name__}: {exc.strerror or exc}"


def _backup_folder(slug: str) -> Path:
    """A fresh backup folder path: work_dir/promote-backup/<UTC stamp>[-N]. Not created here."""
    base = core.work_dir(slug) / BACKUP_DIR
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    folder = base / stamp
    n = 2
    while folder.exists():
        folder = base / f"{stamp}-{n}"
        n += 1
    return folder


def _make_parents(path: Path, journal: _Journal) -> None:
    """Create the missing folders above path and remember each one (a rollback removes them if empty)."""
    missing = []
    folder = path.parent
    while not folder.exists():
        missing.append(folder)
        folder = folder.parent
    for folder in reversed(missing):
        folder.mkdir()
        journal.created_dirs.append(folder)


def _stage(todo: list[dict[str, str]], source: Path, dest: Path, journal: _Journal) -> None:
    """Step 1: write every file as <target>.sm-tmp and check its sha256 against the plan. No live file changes."""
    for f in todo:
        rel = journal.current = f["path"]
        tmp = _tmp_for(dest / rel)
        if tmp.exists():
            raise _InstallError(f"{rel}: temp file {_rel(tmp)} is left from an earlier install; "
                                f"the owner removes it first")
        data = (source / rel).read_bytes()
        if core.sha256_bytes(data) != f["sha256"]:
            raise _InstallError(f"{rel}: source changed after the plan")
        _make_parents(tmp, journal)
        journal.staged.append(tmp)
        tmp.write_bytes(data)
        got = core.sha256_file(tmp)
        if got != f["sha256"]:
            raise _InstallError(f"{rel}: staged copy has sha256 {got}, plan says {f['sha256']}")


def _back_up(todo: list[dict[str, str]], dest: Path, folder: Path, journal: _Journal) -> None:
    """Step 2: byte copy of every live file that will be overwritten, hash-checked.
    Also checks that dest still matches the plan (no new file appeared, no overwritten file vanished)."""
    for f in todo:
        rel = journal.current = f["path"]
        dst = dest / rel
        if f["action"] == "new":
            if _occupied(dst):
                raise _InstallError(f"{rel}: appeared in dest after the plan")
            continue
        if not dst.is_file():
            raise _InstallError(f"{rel}: disappeared from dest after the plan")
        data = dst.read_bytes()
        copy = folder / rel
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
        old = core.sha256_bytes(data)
        if core.sha256_file(copy) != old:
            raise _InstallError(f"{rel}: backup copy {_rel(copy)} does not match the live file")
        journal.backups[rel] = copy
        journal.old_sha[rel] = old


def _swap(todo: list[dict[str, str]], dest: Path, journal: _Journal) -> None:
    """Step 3: move each staged file over its target, then re-hash the live file.
    Right before each move dest is checked again, so a file another process wrote since the backup is not
    replaced (and so not deleted by a rollback): a 'new' path must still be free, an overwritten file must
    still hold the bytes that were backed up. Only the moment between this check and the move stays open."""
    for f in todo:
        rel = journal.current = f["path"]
        dst = dest / rel
        if f["action"] == "new":
            if _occupied(dst):
                raise _InstallError(f"{rel}: appeared in dest after the plan")
        elif not dst.is_file() or core.sha256_file(dst) != journal.old_sha[rel]:
            raise _InstallError(f"{rel}: changed in dest after the backup")
        core.replace_with_retry(_tmp_for(dst), dst)
        journal.replaced.append(f)
        got = core.sha256_file(dst)
        if got != f["sha256"]:
            raise _InstallError(f"{rel}: sha256 after install is {got}, plan says {f['sha256']}")


def _unlink_retry(path: Path) -> None:
    """Path.unlink(missing_ok=True) with short retries on PermissionError (Windows locks)."""
    for attempt in range(UNLINK_RETRIES):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == UNLINK_RETRIES - 1:
                raise
            time.sleep(UNLINK_WAIT_S * (attempt + 1))


def _roll_back(dest: Path, journal: _Journal) -> list[str]:
    """Undo this apply: restore overwritten files from the backup, delete the files, temp files and empty
    folders it created. Never touches anything else. Returns the problems; empty means dest is as before."""
    problems: list[str] = []
    for f in reversed(journal.replaced):
        rel = f["path"]
        dst = dest / rel
        try:
            if f["action"] == "new":
                _unlink_retry(dst)
                continue
            tmp = _tmp_for(dst)
            tmp.write_bytes(journal.backups[rel].read_bytes())
            core.replace_with_retry(tmp, dst)
            if core.sha256_file(dst) != journal.old_sha[rel]:
                problems.append(f"{rel}: restored file does not match its backup")
        except OSError as exc:
            problems.append(f"{rel}: not restored: {_os_reason(exc)}")
    for tmp in journal.staged:
        try:
            _unlink_retry(tmp)
        except OSError as exc:
            problems.append(f"temp file left: {_rel(tmp)} ({_os_reason(exc)})")
    for folder in reversed(journal.created_dirs):
        try:
            folder.rmdir()
        except OSError:
            pass  # not empty: something else lives there now; leave it
    return problems


def _sync_library() -> None:
    root = core.install_root()
    result = subprocess.run([sys.executable, "-B", str(root / "sa.py"), "library", "sync"],
                            cwd=root, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=30, check=False)
    if result.returncode:
        msg = (result.stderr or result.stdout).strip().splitlines()
        raise core.SmError("library index sync failed: " + (msg[-1] if msg else str(result.returncode)))


def cmd_retire(slug: str, apply: bool = False, plan_hash: str | None = None,
               owner: str | None = None) -> int:
    """Retire a clean library skill by moving it to a recoverable directory in the same library."""
    dest = dest_for("library", slug)
    sphere = dest.parent.parent
    retired = sphere / "retired" / slug
    guard_path(dest)
    guard_path(retired)
    if not dest.is_dir() or not (dest / "SKILL.md").is_file():
        raise core.SmError(f"no library skill {slug!r}")
    if any(_linked(p) for p in dest.rglob("*")):
        raise core.SmError("retirement requires a self-contained package without links")
    if retired.exists() or retired.is_symlink():
        raise core.SmError(f"retired package {_rel(retired)} already exists; never overwrite")
    if _find_repo(dest) is None:
        raise core.SmError("retirement requires the library repository; commit the live package first")
    if git_status([dest]):
        raise core.SmError("retirement requires a clean library package; review or commit changes first")
    current = _plan_hash(_rel(dest), 0, core.tree_hash(dest), [{"retired": _rel(retired)}])
    _out(f"RETIRE PLAN {_rel(dest)} -> {_rel(retired)} | {current}")
    if not apply:
        return 0
    _check_owner_quote(owner)
    if current != plan_hash:
        raise core.SmError("retire plan changed; show the new plan to the owner")
    guard_path(dest)
    guard_path(retired)
    retired.parent.mkdir(exist_ok=True)
    dest.rename(retired)
    try:
        _sync_library()
    except (OSError, subprocess.SubprocessError, core.SmError) as exc:
        retired.rename(dest)
        try:
            _sync_library()
        except (OSError, subprocess.SubprocessError, core.SmError) as rollback:
            raise core.SmError(f"retire failed: package restored but library index needs recovery ({rollback})") from exc
        raise core.SmError("retire failed and the package was restored") from exc
    _out(f"RETIRED {slug}; recoverable at {_rel(retired)}")
    return 0


def _apply(slug: str, plan: dict[str, Any], state: dict[str, Any], owner: str) -> int:
    source = core.draft_package(slug, plan["draft"])
    dest = dest_for(plan["target"], slug)
    todo = [f for f in plan["files"] if f["action"] != "same"]
    for item in plan["files"]:
        guard_path(dest / item["path"])
    folder = _backup_folder(slug)
    journal = _Journal()
    backup: str | None = None
    try:
        _stage(todo, source, dest, journal)
        _back_up(todo, dest, folder, journal)
        _swap(todo, dest, journal)
        # The receipt is the commit point: if it cannot be written, the install is rolled back like any other failure.
        if plan["target"] == "library":
            journal.current = "library index sync"
            _sync_library()
        journal.current = "promote-apply receipt"
        backup = _rel(folder) if journal.backups else None
        core.append_receipt(slug, "promote-apply", {
            "draft": plan["draft"],
            "package_hash": plan["package_hash"],
            "dest": plan["dest"],
            "plan_hash": plan["plan_hash"],
            "files": [{"path": f["path"], "sha256": f["sha256"], "action": f["action"]} for f in plan["files"]],
            "owner": owner,
            "backup": backup,
        }, state=state)
    except BaseException as exc:
        if isinstance(exc, _InstallError):
            reason = str(exc)
        elif isinstance(exc, OSError):
            reason = f"{journal.current}: {_os_reason(exc)}"
        else:
            reason = f"{journal.current}: {type(exc).__name__}: {exc}"
        problems = _roll_back(dest, journal)
        if plan["target"] == "library":
            try:
                _sync_library()
            except (OSError, subprocess.SubprocessError, core.SmError) as sync_exc:
                problems.append(f"library index restoration: {sync_exc}")
        backup = _rel(folder) if folder.exists() else None
        unrecorded = ""
        try:
            core.append_receipt(slug, "promote-rollback", {
                "draft": plan["draft"], "dest": plan["dest"], "plan_hash": plan["plan_hash"],
                "reason": reason, "complete": not problems, "problems": problems, "backup": backup,
            }, state=state)
            core.save_state(slug, state)
        except OSError as rec_exc:
            unrecorded = f"; the promote-rollback receipt or state.json was not written ({_os_reason(rec_exc)})"
        if not isinstance(exc, Exception):
            raise  # KeyboardInterrupt and the like: rolled back, then passed on
        if problems:
            raise core.SmError(f"install failed and the rollback is INCOMPLETE: {reason}; "
                               f"left: {'; '.join(problems)}; backup of the overwritten files: {backup or 'none'}"
                               f"{unrecorded}; stop and tell the owner") from exc
        if unrecorded:
            raise core.SmError(f"install failed and was rolled back: {reason}; live files are as before"
                               f"{unrecorded}; stop and tell the owner") from exc
        raise core.SmError(f"install failed and was rolled back: {reason}; live files are as before") from exc

    state["installed"] = {"dest": plan["dest"], "draft": plan["draft"], "plan_hash": plan["plan_hash"]}
    try:
        core.save_state(slug, state)
    except OSError as exc:
        raise core.SmError(f"installed {slug} draft-{plan['draft']} -> {plan['dest']} and wrote the promote-apply "
                           f"receipt, but state.json was not saved ({_os_reason(exc)}); the next command will "
                           f"report STATE MISMATCH; stop and tell the owner") from exc
    same = len(plan["files"]) - len(todo)
    _out(f"INSTALLED {slug} draft-{plan['draft']} -> {plan['dest']}")
    _out(f"copied {len(todo)} (sha256 verified), unchanged {same}, extra kept {len(plan['extra_in_dest'])}")
    if backup:
        _out(f"BACKUP {backup} (old bytes of {len(journal.backups)} overwritten file(s))")
    else:
        _out("BACKUP none (no live file was overwritten)")
    _out("AFTER APPLY (offer to the owner; do not run them yourself)")
    for cmd in plan["after"]:
        _out(f"  {cmd}")
    _out(f"NEXT {SM_CMD} next {slug}")
    return 0


def cmd_promote(slug: str, to: str | None = None, apply: bool = False, plan_hash: str | None = None,
                owner: str | None = None, git_status: GitStatusFn | None = None) -> int:
    """Dry run (default): print the plan and record a promote-plan receipt. apply=True: install after all checks."""
    core.check_slug(slug)
    state = core.validated_state(slug)
    if not apply:
        plan = build_plan(slug, to=to, git_status=git_status, state=state)
        _print_plan(plan, state.get("target"))
        core.append_receipt(slug, "promote-plan", {
            "draft": plan["draft"], "package_hash": plan["package_hash"],
            "dest": plan["dest"], "plan_hash": plan["plan_hash"],
        }, state=state)
        core.save_state(slug, state)
        blockers = _apply_blockers(state, plan)
        if blockers:
            _out("APPLY WILL BE REFUSED until these are fixed (do not ask the owner to approve this plan yet):")
            for line in blockers:
                _out(f"  {line}")
            return 1
        to_arg = f" --to {plan['target']}" if to else ""
        _out(f"TO APPLY show this plan to the owner, then: {SM_CMD} promote {slug}{to_arg} "
             f"--apply --plan {plan['plan_hash']} --owner \"<owner's exact words>\"")
        return 0

    wanted = (plan_hash or "").strip().lower()
    if not wanted:
        raise core.SmError("--plan <hash> is required: run promote without --apply and show the plan to the owner")
    quote = _check_owner_quote(owner)
    plan = build_plan(slug, to=to, git_status=git_status, state=state)
    _check_verified(state, plan)
    if wanted != plan["plan_hash"]:
        raise core.SmError("plan changed since it was shown: show the new plan to the owner")
    if plan["needs"]:
        raise core.SmError("apply refused: the owner must do first: " + "; ".join(plan["needs"]))
    if plan["dirty"]:
        shown = ", ".join(plan["dirty"][:5]) + (" ..." if len(plan["dirty"]) > 5 else "")
        raise core.SmError(f"apply refused: uncommitted changes in dest ({shown}); the owner commits or reverts them first")
    return _apply(slug, plan, state, quote)
