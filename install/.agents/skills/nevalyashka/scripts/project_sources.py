"""
---
name: project-sources
description: Lists one project's files and finds its accumulated and local chronicles
type: script
inputs: installation directory, project route or slug, optional relative chronicle path
outputs: JSON of scoped file paths, exit 0 success or 1 invalid or inaccessible input
side_effects: none
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---
"""

import argparse
import json
import re
import stat
from pathlib import Path

PROJECT_ROOTS = ("projects", "system-projects")
ACCUMULATOR = Path("system-projects/nevalyashka")
ACCUMULATOR_MEMORY = ACCUMULATOR / "memory"
INSTALLATION = "_installation"
NOISE = {"tmp", "donor", "donors", ".cache", "dist", "build"}
VOLUME = re.compile(r"vol-[0-9]{3,}-[0-9]{4}-[0-9]{2}-[0-9]{2}-to-[0-9]{4}-[0-9]{2}-[0-9]{2}[.]md")
SKIP_NAMES = {".git", ".venv", ".env", "__pycache__", "node_modules", ".pytest_cache"}
LOCAL_CHRONICLES = (
    "chronicle.md",
    "docs/chronicle.md",
    "летопись.md",
    "docs/летопись.md",
    "chronicle/chats",
)


def protected(name: str) -> bool:
    lower = name.rstrip(" .").casefold()
    return (
        lower in SKIP_NAMES
        or lower.startswith(".env.")
        or lower.endswith((".key", ".pem"))
        or ":" in name
        or re.search(r"(?:^|[^\w]|_)(?:archives?|архив)(?:$|[^\w]|_)", lower) is not None
    )


def linked(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
    )


def scoped_path(root: Path, route: Path) -> Path:
    if route.anchor or not route.parts or ".." in route.parts:
        raise ValueError("Use a relative installation path")
    if any(protected(part) for part in route.parts):
        raise ValueError("Protected path")

    path = root
    for part in route.parts:
        path /= part
        try:
            if linked(path):
                raise ValueError("Links and junctions are outside the inventory scope")
        except FileNotFoundError:
            return root / route
    return path


def select_project(root: Path, requested: str) -> Path:
    if requested == INSTALLATION:
        if not all(scoped_path(root, Path(name)).is_file() for name in ("AGENTS.md", ".agents/VERSION")):
            raise ValueError("Installation scope requires root AGENTS.md and .agents/VERSION")
        return root
    route = Path(requested)
    if len(route.parts) == 1:
        queries = [Path(parent) / route for parent in PROJECT_ROOTS]
    elif len(route.parts) == 2 and route.parts[0] in PROJECT_ROOTS:
        queries = [route]
    else:
        raise ValueError("Use a project slug or projects/<name> or system-projects/<name>")

    matches = []
    for query in queries:
        path = scoped_path(root, query)
        if path.is_dir():
            matches.append(path)

    if len(matches) > 1:
        names = ", ".join(path.relative_to(root).as_posix() for path in matches)
        raise ValueError(f"Ambiguous project: {names}")
    if not matches:
        raise ValueError("Project directory not found")
    return matches[0]


def records_destination(root: Path, project: Path, explicit: str | None = None) -> tuple[Path, str]:
    if project == root:
        if explicit:
            raise ValueError("Installation scope uses its canonical records directory")
        return scoped_path(root, ACCUMULATOR_MEMORY / INSTALLATION), "installation"
    project_route = project.relative_to(root)
    canonical = ACCUMULATOR_MEMORY / project_route
    if explicit is None:
        accumulator = scoped_path(root, ACCUMULATOR)
        if not accumulator.exists():
            return project, "local-fallback"
        if not accumulator.is_dir():
            raise ValueError("The accumulator path is not a directory")
        destination = scoped_path(root, canonical)
        if destination.exists() and not destination.is_dir():
            raise ValueError("The project records path is not a directory")
        return destination, "accumulator"

    route = Path(explicit)
    if route.is_relative_to(ACCUMULATOR_MEMORY):
        authorized = route.is_relative_to(canonical)
    else:
        # Legacy shared locations reserve both parts of the project route.
        authorized = route.is_relative_to(project_route) or (
            len(route.parts) >= 4
            and route.parts[0] == "system-projects"
            and Path(*route.parts[2:4]) == project_route
        )
    if not authorized:
        raise ValueError("Use a project-specific file or folder")
    return scoped_path(root, route), "explicit"


def inventory(directory: Path, root: Path, excluded: Path | None = None, *, project_inventory: bool = False) -> tuple[list[str], list[str]]:
    pending = [directory]
    files = []
    unavailable = []
    while pending:
        folder = pending.pop()
        try:
            children = list(folder.iterdir())
        except OSError:
            unavailable.append(folder.relative_to(root).as_posix())
            continue
        for child in children:
            if child == excluded or protected(child.name) or (
                project_inventory and (child.name.casefold() in NOISE or
                                       re.search(r"(?:^|[^\w]|_)(?:donors?|донор)(?:$|[^\w]|_)", child.name.casefold()))
            ):
                continue
            try:
                if linked(child):
                    continue
                if child.is_dir():
                    pending.append(child)
                elif child.is_file():
                    files.append(child.relative_to(root).as_posix())
            except OSError:
                unavailable.append(child.relative_to(root).as_posix())
    return sorted(files), sorted(unavailable)


def numbered_volumes(folder: Path) -> list[Path]:
    archive = folder / "archive"
    if not archive.exists() and not archive.is_symlink():
        return []
    if linked(archive) or not archive.is_dir():
        raise ValueError("Chronicle archive is not a real directory")
    paths = []
    for item in archive.iterdir():
        if VOLUME.fullmatch(item.name):
            if linked(item) or not item.is_file():
                raise ValueError("Chronicle volume is not a real file")
            paths.append(item)
    paths.sort(key=lambda entry: int(entry.name.split("-")[1]))
    if [int(entry.name.split("-")[1]) for entry in paths] != list(range(1, len(paths) + 1)):
        raise ValueError("Chronicle archive volume sequence is invalid")
    return paths


def compact(project: Path, root: Path, paths: list[str]) -> tuple[list[str], list[str]]:
    prefix = project.relative_to(root)
    groups: dict[str, list[str]] = {}
    files = []
    for path in paths:
        rel = Path(path).relative_to(prefix)
        if len(rel.parts) == 1:
            files.append(path)
        else:
            groups.setdefault((prefix / rel.parts[0]).as_posix(), []).append(path)
    summary = []
    for folder, members in sorted(groups.items()):
        if len(members) > 50:
            summary.append(f"{folder}/ ({len(members)} files, collapsed)")
        else:
            files.extend(members)
    files.sort()
    limit = 100
    if len(files) + len(summary) > limit:
        total = len(files) + len(summary)
        files = files[:limit]
        summary = summary[:limit - len(files)] + [f"{total - limit} more entries; use --full"]
    return files, summary


def find_chronicles(
    root: Path, project: Path, files: list[str], destination: Path, explicit: str | None, *, full: bool = True
) -> tuple[list[str], list[str]]:
    project_route = project.relative_to(root)
    local = {(project_route / name).as_posix().casefold() for name in LOCAL_CHRONICLES[:-1]}
    prefix = (project_route / LOCAL_CHRONICLES[-1]).as_posix().casefold() + "/"
    matches = {name for name in files if name.casefold() in local or (
        name.casefold().startswith(prefix) and name.casefold().endswith(".md")
    )}
    unavailable: list[str] = []

    folder = scoped_path(root, destination.relative_to(root) / "chronicle")
    active = {path.relative_to(root).as_posix() for name in ("index.md", "current.md")
              if (path := scoped_path(root, folder.relative_to(root) / name)).is_file()}
    if active and not full and not explicit:
        return sorted(active), []
    matches.update(active)
    matches.update(path.relative_to(root).as_posix() for path in numbered_volumes(folder))

    if destination != project:
        route = destination.relative_to(root) / "chronicle/chats"
        accumulated = scoped_path(root, route)
        if accumulated.is_dir():
            entries, skipped = inventory(accumulated, root)
            matches.update(name for name in entries if name.casefold().endswith(".md"))
            unavailable.extend(skipped)
        elif accumulated.exists():
            unavailable.append(route.as_posix())

    if explicit:
        chronicle, _ = records_destination(root, project, explicit)
        if chronicle.is_file() and chronicle.suffix.casefold() == ".md":
            matches.add(chronicle.relative_to(root).as_posix())
        elif chronicle.is_dir() and chronicle != project:
            entries, skipped = inventory(chronicle, root, excluded=root / ACCUMULATOR_MEMORY)
            matches.update(name for name in entries if name.casefold().endswith(".md"))
            unavailable.extend(skipped)
        else:
            raise ValueError("Chronicle file or folder not found")
    return sorted(matches), unavailable


def main() -> int:
    parser = argparse.ArgumentParser(description="Inventory one S-A project's evidence paths")
    parser.add_argument("installation", type=Path)
    parser.add_argument("project")
    parser.add_argument("--chronicle")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()

    try:
        root = args.installation.resolve(strict=True)
        project = select_project(root, args.project)
        destination, mode = records_destination(root, project)
        files, unavailable = ([], []) if project == root else inventory(
            project, root, excluded=root / ACCUMULATOR_MEMORY, project_inventory=True
        )
        chronicles, unavailable_chronicles = find_chronicles(
            root, project, files, destination, args.chronicle, full=args.full
        )
        files, collapsed = (files, []) if args.full else compact(project, root, files)
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}))
        return 1

    print(json.dumps({
        "project": INSTALLATION if project == root else project.relative_to(root).as_posix(),
        "records_directory": destination.relative_to(root).as_posix(),
        "records_mode": mode,
        "files": files,
        "collapsed": collapsed,
        "chronicles": chronicles,
        "unavailable": sorted(set(unavailable + unavailable_chronicles)),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
