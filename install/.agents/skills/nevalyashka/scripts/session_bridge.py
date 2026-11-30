"""
---
name: nevalyashka-session-bridge
description: Runs the bundled Academy parser on selected local session evidence
type: script
inputs: doctor, list by client and optional date range, or export by client and exact reference
outputs: local evidence or a JSON error, exit 0 complete 1 error 2 partial
side_effects: creates a temporary runtime and an explicitly selected output folder
destructive: false
requires_owner: false
version: 0.5.0
origin: Soyuz-Apollo Framework | by Codex | 2026-11
---
"""

import argparse
import hashlib
import importlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from project_sources import protected

ASSETS = Path(__file__).resolve().parents[1] / "assets"
HARNESSES = ("codex", "claude-code", "antigravity", "dsh")


def checked(path: Path) -> Path:
    if any(protected(part) for part in path.parts if part != path.anchor):
        raise ValueError("Protected path")
    resolved = path.resolve()
    if any(protected(part) for part in resolved.parts if part != resolved.anchor):
        raise ValueError("Protected path")
    return resolved


def unpack(root: Path) -> Path:
    resource = ASSETS / "session-bridge-1.1.0.zip"
    expected = (ASSETS / "runtime-sha256.txt").read_text(encoding="utf-8").strip()
    if hashlib.sha256(resource.read_bytes()).hexdigest() != expected:
        raise ValueError("Embedded bridge integrity check failed")
    with ZipFile(resource) as bundle:
        for info in bundle.infolist():
            member = PurePosixPath(info.filename)
            if member.is_absolute() or ".." in member.parts or any(
                ":" in part or "\\" in part for part in member.parts
            ) or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError("Invalid path in the embedded bridge")
        bundle.extractall(root)
    return root / "sys-session-forensics-universal" / "scripts"


def local_sessions(bridge, harness: str, since: date | None, until: date | None) -> int:
    if since and until and since > until:
        raise ValueError("Start date follows end date")
    results = []
    for source_path in bridge.candidates(harness):
        try:
            path = checked(source_path)
            timestamp = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
        except (OSError, ValueError):
            continue
        if (since and timestamp.date() < since) or (until and timestamp.date() > until):
            continue
        results.append({
            "session_id": bridge.identifier(harness, path),
            "path": str(path), "file_modified_at": timestamp.isoformat(),
        })
    results.sort(key=lambda row: row["file_modified_at"], reverse=True)
    print(json.dumps({"harness": harness, "date_basis": "file modified time (approximate)",
                      "sessions": results}, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Nevalyashka local session bridge")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    listing = commands.add_parser("list")
    listing.add_argument("harness", choices=HARNESSES)
    listing.add_argument("--since", type=date.fromisoformat)
    listing.add_argument("--until", type=date.fromisoformat)
    export = commands.add_parser("export")
    export.add_argument("harness", choices=HARNESSES)
    export.add_argument("reference")
    export.add_argument("--mode", choices=("fast", "full"), default="fast")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--schema", type=Path)
    export.add_argument("--binary", type=Path)
    args = parser.parse_args()

    try:
        with tempfile.TemporaryDirectory(prefix="nev-") as work:
            stage = Path(work)
            scripts = unpack(stage)
            command = [sys.executable, "-B", str(scripts / "run.py"), args.command]
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            environment.pop("PYTHONSTARTUP", None)
            environment["PYTHONNOUSERSITE"] = "1"
            if args.command == "doctor":
                return subprocess.run(command, env=environment, check=False).returncode
            sys.path.insert(0, str(scripts))
            bridge = importlib.import_module("bridge")
            if args.command == "list":
                return local_sessions(bridge, args.harness, args.since, args.until)

            checked(Path(args.reference))
            source = checked(bridge.resolve(
                args.harness, args.reference, allow_brain=args.mode == "full"
            ))
            output = checked(args.output)
            if output.exists():
                raise ValueError("Use a new output directory")
            if output.is_relative_to(Path(__file__).resolve().parents[1]):
                raise ValueError("Exports must stay outside the installed package")
            command += [args.harness, str(source), "--mode", args.mode, "--output", str(output)]
            for option in ("schema", "binary"):
                value = getattr(args, option)
                if value:
                    command += ["--" + option, str(checked(value))]
            return subprocess.run(command, env=environment, check=False).returncode
    except (OSError, ValueError, ImportError, RuntimeError, BadZipFile) as error:
        print(json.dumps({"error": str(error)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
