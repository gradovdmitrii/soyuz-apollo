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
from pathlib import Path

from project_sources import linked, protected, records_destination, scoped_path, select_project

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
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def event_data(raw: object) -> dict[str, str]:
    event = object_field(raw, "Event")
    result = {key: text_field(event, key) for key in ("topic", "type", "author", "text", "source")}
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


def chronicle(root: Path, dest: Path, project: Path, data: dict) -> dict:
    chat = text_field(data, "chat_id")
    if not CHAT_ID.fullmatch(chat):
        raise ValueError("Chat ID must be a safe filename")
    events = data.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("Provide at least one event")
    records = [event_data(event) for event in events]

    route = dest.relative_to(root) / "chronicle" / "chats" / f"{chat}.md"
    path = scoped_path(root, route)
    with record_lock(path):
        before = path.read_bytes() if path.exists() else None
        original = before.decode("utf-8") if before is not None else (
            f"# Летопись чата {chat}: реестр событий\n\n"
            f"- Проект: {project.relative_to(root).as_posix()}\n"
            f"- Источник: чат {chat}\n"
            f'- Охват: {one_line(text_field(data, "scope", "unknown"))}\n'
            f'- Время записи: {one_line(text_field(data, "recorded_at", "unknown"))}\n'
        )
        number = max((int(item) for item in EVENT_NUMBER.findall(original)), default=0)
        known = set(re.findall(r"<!-- nevalyashka-event ([0-9a-f]{64}) -->", original))
        added = []
        for event in records:
            key = event_key(event)
            if key in known:
                continue
            number += 1
            added.append(formatted_event(number, event, key))
            known.add(key)
        if added:
            prefix = original + ("\n" if original.endswith("\n") else "\n\n")
            write_record(path, before, prefix + "\n".join(added))
    return {"path": route.as_posix(), "added": len(added)}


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
    args = parser.parse_args()
    try:
        if not args.owner_request or not args.owner_request.strip():
            raise ValueError("Explicit owner request required")
        root = args.installation.resolve(strict=True)
        project = select_project(root, args.project)
        destination, mode = records_destination(root, project, args.records)
        if destination.exists() and not destination.is_dir():
            raise ValueError("The project records path is not a directory")
        data = read_input(args.record)
        result = (chronicle(root, destination, project, data) if args.kind == "chronicle"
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
