"""
---
name: nevalyashka-record-memory
description: Saves an explicitly requested chronicle episode or proposed hypothesis
type: script
inputs: installation, project, kind, prepared JSON, owner request, optional linked record directory
outputs: JSON with the saved path or an error
side_effects: creates project record folders and adds or extends one memory file
destructive: false
requires_owner: true
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---
"""

import argparse
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from project_sources import (
    INSTALLATION, find_chronicles, inventory, linked, numbered_volumes, protected,
    records_destination, scoped_path, select_project,
)

MAX_EVENTS = 20
OPENED = re.compile(r"^<!-- opened ([0-9-]+) -->$", re.MULTILINE)
KEY = re.compile(r"<!-- nevalyashka-event ([0-9a-f]{64}) -->")
DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9:/])/+[A-Za-z]:[/\\]")

CHAT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
HYPOTHESIS_ID = re.compile(r"H-[0-9]{8}-[a-z0-9]+(?:-[a-z0-9]+)*")
EVENT_NUMBER = re.compile(r"^## E([0-9]+)\s*·", re.MULTILINE)
EVENT_TYPES = {
    "owner thought", "owner decision", "agent proposal", "open question",
    "observation", "verified result", "correction",
}


def object_field(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def text_field(data: dict, key: str, fallback: str | None = None) -> str:
    value = data.get(key, fallback)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid {key}")
    return value


def one_line(value: str) -> str:
    return " ".join(value.splitlines())


def read_input(path: Path) -> dict:
    if any(protected(part) for part in path.parts if part != path.anchor):
        raise ValueError("Protected path")
    resolved = path.resolve()
    if any(protected(part) for part in resolved.parts if part != resolved.anchor):
        raise ValueError("Protected path")
    return object_field(json.loads(resolved.read_text(encoding="utf-8")), "Record")


@contextmanager
def record_lock(target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_name(f".{target.name}.nevalyashka-lock")
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise ValueError("Record is busy or has an unfinished writer") from error
    os.close(descriptor)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def write_record(path: Path, before: bytes | None, content: str) -> None:
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                         dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(content)
        if path.exists() and linked(path):
            raise ValueError("Record path is a link")
        current = path.read_bytes() if path.exists() else None
        if current != before:
            raise ValueError("Record changed during writing")
        temp.replace(path)
        if linked(path) or path.read_bytes() != content.encode("utf-8"):
            raise ValueError("Post-write byte verification failed")
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def event_data(raw: object) -> dict[str, str]:
    event = object_field(raw, "Event")
    result = {key: text_field(event, key) for key in ("topic", "type", "author", "text", "source")}
    if DRIVE_PATH.search(result["source"]):
        raise ValueError("Drive citations must not start with a slash before the drive letter")
    if result["type"] not in EVENT_TYPES:
        raise ValueError("Unknown event type")
    if result["type"] in {"owner decision", "owner thought"} and result["author"] != "owner":
        raise ValueError("An owner event needs owner authorship")
    for key in ("time", "meaning", "open", "event_id"):
        result[key] = text_field(event, key, "unknown")
    return result


def event_key(event: dict[str, str]) -> str:
    if event["event_id"] != "unknown":
        value = [event["source"], event["event_id"], event["type"], event["text"]]
    else:
        value = [event[key] for key in ("source", "time", "topic", "author", "type", "text")]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


def formatted_event(number: int, event: dict[str, str], key: str) -> str:
    quote = "\n".join("> " + line for line in event["text"].split("\n"))
    return (
        f'## E{number:02d} · {one_line(event["time"])} · {one_line(event["topic"])}\n\n'
        f'<!-- nevalyashka-event {key} -->\n'
        f'- Тип/статус: {one_line(event["type"])}\n'
        f'- Сказал/сделал: {one_line(event["author"])}\n'
        f'- Почему сохранено: {one_line(event["meaning"])}\n'
        f'- Условия/открыто: {one_line(event["open"])}\n'
        f'- Источник: {one_line(event["source"])}\n\n'
        f'Цитата или факт:\n\n{quote}\n'
    )


def read_bytes(path: Path) -> bytes | None:
    if path.is_symlink() or (path.exists() and linked(path)):
        raise ValueError("Record path is a link")
    return path.read_bytes() if path.exists() else None


def chronicle(root: Path, dest: Path, project: Path, data: dict, limit: int = MAX_EVENTS) -> dict:
    chat = text_field(data, "chat_id")
    if not CHAT_ID.fullmatch(chat):
        raise ValueError("Chat ID must be a safe filename")
    inputs = data.get("events")
    if not isinstance(inputs, list) or not inputs or limit < 1:
        raise ValueError("Provide events and a positive max-events limit")
    events = [event_data(event) for event in inputs]
    scope = INSTALLATION if project == root else project.relative_to(root).as_posix()
    today = date.today().isoformat()
    blank = f"# Chronicle: {scope}\n\n<!-- opened {today} -->\n"
    folder = scoped_path(root, dest.relative_to(root) / "chronicle")
    active = scoped_path(root, folder.relative_to(root) / "current.md")
    index = scoped_path(root, folder.relative_to(root) / "index.md")
    legacy = scoped_path(root, folder.relative_to(root) / "chats" / f"{chat}.md")
    with record_lock(active):
        before = read_bytes(active)
        body = before.decode("utf-8") if before is not None else blank
        volumes = [(p, p.read_text(encoding="utf-8")) for p in numbered_volumes(folder)]
        interrupted = bool(volumes and EVENT_NUMBER.search(body) and volumes[-1][1].startswith(body))
        if interrupted:
            body = blank
        seen = set(KEY.findall(body))
        archived_bodies = [text for _, text in volumes]
        for stored in archived_bodies:
            seen.update(KEY.findall(stored))
        old = read_bytes(legacy)
        if old:
            seen.update(KEY.findall(old.decode("utf-8")))
        number = max((int(n) for text in [*archived_bodies, body] for n in EVENT_NUMBER.findall(text)), default=0)
        added = 0
        changed = set()
        last = active
        for event in events:
            key = event_key(event)
            if key in seen:
                continue
            seen.add(key)
            number += 1
            added += 1
            block = formatted_event(number, event, key)
            metadata = (
                f"- Session: {chat}\n"
                f'- Coverage: {one_line(text_field(data, "scope", "unknown"))}\n'
                f'- Recorded: {one_line(text_field(data, "recorded_at", "unknown"))}\n'
            )
            body += "\n" + block.replace(f"<!-- nevalyashka-event {key} -->\n",
                                           f"<!-- nevalyashka-event {key} -->\n" + metadata, 1)
            last = active
            if len(EVENT_NUMBER.findall(body)) >= limit:
                opened = OPENED.search(body)
                start = date.fromisoformat(opened.group(1)).isoformat() if opened else today
                archive = folder / "archive"
                archive.mkdir(exist_ok=True)
                if linked(archive):
                    raise ValueError("Chronicle archive must not be a link")
                last = archive / f"vol-{len(volumes) + 1:03d}-{start}-to-{today}.md"
                write_record(last, None, body)
                changed.add(last)
                volumes.append((last, body))
                body = blank
                write_record(active, before, body)
                before = body.encode("utf-8")
        if (added or interrupted) and before != body.encode("utf-8"):
            write_record(active, before, body)
            changed.add(active)
        if added or interrupted or volumes:
            lines = ["# Chronicle index", "", "- [Current volume](current.md)",
                     "- Older chat files: run the inventory with --full.", ""]
            for volume, text in volumes:
                topics = [line.split(" · ", 2)[-1] for line in text.splitlines() if EVENT_NUMBER.match(line)]
                summary = ", ".join(dict.fromkeys(topics))[:180].replace("<", "&lt;").replace(">", "&gt;")
                lines.append(f"- [{volume.stem}](archive/{volume.name}) | {len(topics)} events | {summary}")
            synopsis = "\n".join(lines).rstrip() + "\n"
            previous = read_bytes(index)
            if previous != synopsis.encode("utf-8"):
                write_record(index, previous, synopsis)
                changed.add(index)
        if not added and not active.exists() and old:
            last = legacy
        changed.add(last)
        files, _ = ([], []) if project == root else inventory(project, root, excluded=root / "system-projects/nevalyashka/memory")
        known, _ = find_chronicles(root, project, files, dest, None, full=True)
        if any(path.relative_to(root).as_posix() not in known for path in changed):
            raise ValueError("Post-write discovery failed")
    return {"path": last.relative_to(root).as_posix(), "added": added, "verified": True}


def claim_rule(data: dict, key: str) -> dict[str, str]:
    value = object_field(data.get(key), key)
    source = text_field(value, "source")
    if source not in {"user", "agent_proposal", "unknown"}:
        raise ValueError(f"Invalid {key} source")
    return {"value": text_field(value, "value"), "source": source}


def hypothesis(root: Path, dest: Path, data: dict) -> dict:
    identifier = text_field(data, "id")
    if not HYPOTHESIS_ID.fullmatch(identifier) or len(identifier) > 44:
        raise ValueError("Use a hypothesis ID H-YYYYMMDD-suffix")
    provenance = object_field(data.get("provenance"), "Provenance")
    document = {
        "schema_version": "0.1", "id": identifier, "status": "proposed",
        "claim": text_field(data, "claim"), "quote_anchor": text_field(data, "quote_anchor", "unknown"),
        "interpretation": text_field(data, "interpretation", "unknown"),
        "next_test": claim_rule(data, "next_test"), "stop_rule": claim_rule(data, "stop_rule"),
        "provenance": {
            **{key: text_field(provenance, key, "unknown") for key in (
                "source_chat", "source_message", "recorded_at", "recorded_by", "exact_model"
            )},
            "reviewed_by_owner": False,
        },
    }
    route = dest.relative_to(root) / "hypotheses" / f"{identifier}.json"
    path = scoped_path(root, route)
    with record_lock(path):
        if path.exists():
            raise ValueError("Hypothesis ID already exists")
        write_record(path, None, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return {"path": route.as_posix(), "status": "proposed"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Record one explicitly requested project-memory item")
    parser.add_argument("installation", type=Path)
    parser.add_argument("project")
    parser.add_argument("kind", choices=("chronicle", "hypothesis"))
    parser.add_argument("record", type=Path)
    parser.add_argument("--owner-request")
    parser.add_argument("--records")
    parser.add_argument("--max-events", type=int, default=MAX_EVENTS)
    args = parser.parse_args()
    try:
        if not args.owner_request or not args.owner_request.strip():
            raise ValueError("Explicit owner request required")
        root = args.installation.resolve(strict=True)
        project = select_project(root, args.project)
        destination, mode = records_destination(root, project, args.records)
        if destination.exists() and not destination.is_dir():
            raise ValueError("The project records path is not a directory")
        if project == root and args.kind != "chronicle":
            raise ValueError("Installation scope supports chronicles only")
        data = read_input(args.record)
        result = (chronicle(root, destination, project, data, args.max_events) if args.kind == "chronicle"
                  else hypothesis(root, destination, data))
        print(json.dumps({
            **result,
            "records_directory": destination.relative_to(root).as_posix(),
            "records_mode": mode,
        }))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
