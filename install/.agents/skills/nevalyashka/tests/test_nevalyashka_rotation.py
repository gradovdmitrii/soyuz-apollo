"""
---
name: nevalyashka-rotation-tests
description: Exercise the packaged chronicle writer, rotation, and discovery in temporary synthetic workspaces.
type: script
inputs: unittest discovery; no external inputs
outputs: test results
side_effects: temporary fixture files only
destructive: false
requires_owner: false
version: 0.6.0-cloud.2
origin: Soyuz-Apollo Framework | by Dot | 2026-12
---
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


class NevalyashkaRotationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "projects/demo"
        self.project.mkdir(parents=True)
        self.memory = self.root / "system-projects/nevalyashka/memory"
        self.memory.mkdir(parents=True)
        (self.project / "AGENTS.md").write_text("# Fixture\n", encoding="utf-8")
        (self.root / ".agents").mkdir()
        (self.root / ".agents/VERSION").write_text("0.6.0\n", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("# Soyuz-Apollo installation\n", encoding="utf-8")

    def cli(self, script, *args, code=0):
        process = subprocess.run([sys.executable, "-X", "utf8", "-B", str(SCRIPTS / script),
                                  str(self.root), *map(str, args)], capture_output=True,
                                 encoding="utf-8", check=False)
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def writer(self, topics, *, scope="projects/demo", source="test.txt", owner=True, code=0):
        record = self.root / "input.json"
        record.write_text(json.dumps({"chat_id": "fixture", "scope": "fixture", "recorded_at": "2026-12-08",
                                      "events": [{"topic": t, "type": "observation", "author": "test",
                                                  "text": t, "source": source} for t in topics]}), encoding="utf-8")
        args = ["--owner-request", "Test-only request"] if owner else []
        return self.cli("record_memory.py", scope, "chronicle", record, "--max-events", 2, *args, code=code)

    def test_project_rotation_keeps_legacy_and_deduplicates(self):
        folder = self.memory / "projects/demo/chronicle"
        legacy = folder / "chats/earlier.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_bytes(b"# Existing chat preserved\n")
        result = self.writer(["One", "Two", "Three"])
        self.assertTrue(result["verified"])
        self.assertEqual(result["added"], 3)
        sealed = list((folder / "archive").glob("vol-001-*"))
        self.assertEqual(len(sealed), 1)
        old = sealed[0].read_bytes()
        self.assertIn(b"## E01", old)
        self.assertIn(b"## E02", old)
        self.assertIn(b"- Session: fixture", old)
        self.assertIn(b"## E03", (folder / "current.md").read_bytes())
        self.assertIn(b"2 events | One, Two", (folder / "index.md").read_bytes())
        self.assertEqual(self.writer(["One", "Two", "Three"])["added"], 0)
        self.assertEqual(legacy.read_bytes(), b"# Existing chat preserved\n")
        self.assertEqual(sealed[0].read_bytes(), old)
        default = self.cli("project_sources.py", "projects/demo")["chronicles"]
        self.assertEqual({Path(p).name for p in default}, {"current.md", "index.md"})
        full = self.cli("project_sources.py", "projects/demo", "--full")["chronicles"]
        self.assertIn(legacy.relative_to(self.root).as_posix(), full)
        self.assertIn(sealed[0].relative_to(self.root).as_posix(), full)

    def test_installation_rotation_has_independent_channel(self):
        result = self.writer(["Station A", "Station B"], scope="_installation")
        self.assertTrue(result["verified"])
        folder = self.memory / "_installation/chronicle"
        self.assertEqual(len(list((folder / "archive").glob("vol-001-*"))), 1)
        sources = self.cli("project_sources.py", "_installation", "--full")
        self.assertEqual(sources["records_mode"], "installation")
        self.assertIn(result["path"], sources["chronicles"])
        self.assertEqual(self.cli("project_sources.py", "projects/demo")["chronicles"], [])

    def test_inventory_collapses_and_excludes_noise_even_in_full(self):
        for name in ("Архив, старый", "tmp", "donor, old", ".cache", "dist", "build", "materials"):
            (self.project / name).mkdir()
            (self.project / name / "dummy.md").touch()
        for i in range(50):
            (self.project / "materials" / f"file-{i}.md").touch()
        compact = self.cli("project_sources.py", "projects/demo")
        self.assertEqual(compact["files"], ["projects/demo/AGENTS.md"])
        self.assertEqual(compact["collapsed"], ["projects/demo/materials/ (51 files, collapsed)"])
        full = self.cli("project_sources.py", "projects/demo", "--full")
        self.assertEqual(len(full["files"]), 52)
        self.assertTrue(all("materials" in p or p.endswith("/AGENTS.md") for p in full["files"]))

    def test_scope_refuses_missing_owner_and_malformed_windows_citation(self):
        self.assertIn("owner", self.writer(["A"], scope="_installation", owner=False, code=1)["error"])
        rejected = self.writer(["A"], source="/" + "C:" + "/test.txt", code=1)
        self.assertIn("citation", rejected["error"])
        self.assertFalse((self.memory / "_installation").exists())
        self.assertFalse((self.memory / "projects/demo").exists())

    def test_recovery_after_archive_sealed_but_active_not_reset(self):
        self.writer(["A"])
        folder = self.memory / "projects/demo/chronicle"
        stale = (folder / "current.md").read_bytes()
        self.writer(["A", "B"])
        (folder / "current.md").write_bytes(stale)
        self.assertEqual(self.writer(["A", "B", "C"])["added"], 1)
        self.assertIn(b"## E03", (folder / "current.md").read_bytes())
        self.assertEqual(len(list((folder / "archive").glob("vol-*"))), 1)
