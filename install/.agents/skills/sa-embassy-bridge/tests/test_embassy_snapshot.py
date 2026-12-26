"""
---
name: embassy-snapshot-tests
description: Verify snapshot CLI behavior with synthetic fixtures.
type: script
inputs: unittest discovery and local Git
outputs: test results
side_effects: temporary fixture files only
destructive: false
requires_owner: false
version: 0.6.0
origin: Soyuz-Apollo Framework | by Dot | 2026-12
---
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import embassy_snapshot as s

CLI = SCRIPTS / "embassy_bridge.py"


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.station = self.base / "station"
        self.staging = self.base / "staging"
        self.staging.mkdir()
        self.bundle = self.base / "out.zip"
        self.put(".agents/AGENTS.md", b"name: core-manual\norigin: Soyuz-Apollo Framework")
        self.put(".agents/VERSION", b"0.6.0\n")
        self.put(".agents/config/instance.toml", b"[embassy]\nallowed_spheres=[]\n")
        self.put(".agents/sa/__init__.py", b"")
        self.put("sa.py", b"")
        self.put("AGENTS.md", ("# Soyuz-Apollo installation\n" + "".join(f"- B{i}. test\n" for i in range(2,10))).encode())
        self.put("projects/demo/note", b"\x00\x01\r\n")
        self.put("projects/other/note", b"not in demo")
        self.put("system-projects/lab/note", b"system")
        self.put("port/inbox/ignored", b"port")
        (self.station / "projects/demo/empty").mkdir()

    def put(self, name, b):
        p = self.station / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)

    def run_cli(self, cmd, extra, expected=0, direction="local-to-cloud"):
        p = subprocess.run([sys.executable, str(CLI), "snapshot", cmd, "--direction", direction, *extra],
                           text=True, capture_output=True)
        self.assertEqual(p.returncode, expected, (p.stderr, p.stdout))
        return json.loads(p.stdout)

    def plan_pack(self, scope, direction="local-to-cloud"):
        base = ["--station", str(self.station), *scope]
        plan = self.run_cli("plan", base, direction=direction)
        self.assertFalse(self.bundle.exists())
        pack = self.run_cli("pack", [*base, "--out", str(self.bundle), "--plan-sha256", plan["plan_sha256"]], direction=direction)
        return pack["sha256"]

    def restore(self, sha, expected=0, direction="local-to-cloud"):
        return self.run_cli("restore", ["--bundle", str(self.bundle), "--sha256", sha,
                            "--staging", str(self.staging)], expected=expected, direction=direction)

    def test_single_sphere_with_history_to_cloud(self):
        repo = self.station / "projects/demo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "note"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "-qm", "test"], check=True)
        sha = self.plan_pack(["--include", "projects/demo"])
        ready = Path(self.restore(sha)["path"])
        self.assertEqual(s.scan(self.station, ("projects/demo",)), s.scan(ready, ("projects/demo",)))
        self.assertFalse((ready / "projects/other").exists())
        subprocess.run(["git", "-C", str(ready / "projects/demo"), "fsck", "--full"], check=True)
        self.assertNotEqual(self.restore(sha)["path"], str(ready))

    def test_partial_with_common_parent_to_local(self):
        self.put("projects/demo/документ.pdf", b"%PDF-test")
        sha = self.plan_pack(["--include", "projects/demo/note", "--include", "projects/demo/документ.pdf",
                              "--include", "system-projects/lab"], "cloud-to-local")
        ready = Path(self.restore(sha, direction="cloud-to-local")["path"])
        self.assertTrue((ready / "system-projects/lab/note").is_file())
        self.assertTrue((ready / "projects/demo/документ.pdf").is_file())
        self.assertFalse((ready / "projects/demo/empty").exists())

    def test_whole_omits_host_policy_and_port(self):
        sha = self.plan_pack(["--whole-station"], "cloud-to-local")
        ready = Path(self.restore(sha, direction="cloud-to-local")["path"])
        self.assertTrue(s.check_sa_fingerprint_files(ready)[0])
        self.assertEqual(s.scan(self.station, (".",)), s.scan(ready, (".",)))
        self.assertFalse((ready / "port/inbox").exists())
        self.assertFalse((ready / ".agents/config/instance.toml").exists())

    def test_stale_scope_plan(self):
        base = ["--station", str(self.station), "--include", "projects/demo"]
        plan = self.run_cli("plan", base)
        self.put("projects/demo/note", b"changed")
        self.assertEqual(self.run_cli("pack", [*base, "--out", str(self.bundle),
                             "--plan-sha256", plan["plan_sha256"]], expected=1)["status"], "plan_changed")
        self.assertFalse(self.bundle.exists())

    def test_hash_and_direction_fail_closed(self):
        sha = self.plan_pack(["--whole-station"])
        self.assertEqual(self.restore("f"*64, 1)["status"], "bundle_digest_mismatch")
        self.assertEqual(self.restore(sha, 1, "cloud-to-local")["status"], "format_direction_or_policy_mismatch")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_corrupt_file_matches_archive_hash_but_not_manifest(self):
        sha = self.plan_pack(["--include", "projects/demo"])
        with ZipFile(self.bundle) as z:
            manifest = z.read(s.HDR)
        with ZipFile(self.bundle, "w") as z:
            z.writestr(s.HDR, manifest)
            z.writestr("files/projects/demo/note", b"oops")
        sha = hashlib.sha256(self.bundle.read_bytes()).hexdigest()
        self.assertEqual(self.restore(sha, 1)["status"], "file_digest_mismatch")
        self.assertEqual(list(self.staging.iterdir()), [])

    def test_secret_named_file_fails_closed(self):
        self.put("projects/demo/.env", b"not a real secret")
        self.assertEqual(self.run_cli("plan", ["--station", str(self.station),
                             "--include", "projects/demo"], expected=1)["status"], "potential_secret_path")

    @unittest.skipIf(os.name == "nt", "Windows privileges and case-insensitivity vary")
    def test_links_and_name_collisions(self):
        d = self.station / "projects/demo"
        os.symlink(d / "note", d / "link")
        with self.assertRaisesRegex(s.Refusal, "unsupported_link"):
            s.scan(self.station, (".",))
        (d / "link").unlink()
        self.put("projects/demo/NOTE", b"ambiguous")
        with self.assertRaisesRegex(s.Refusal, "case_or_unicode_collision"):
            s.scan(self.station, (".",))

    def test_restore_cannot_target_live_station(self):
        sha = self.plan_pack(["--whole-station"])
        unsafe = self.station / "staging"
        unsafe.mkdir()
        r = self.run_cli("restore", ["--bundle", str(self.bundle), "--sha256", sha,
                         "--staging", str(unsafe)], expected=1)
        self.assertEqual(r["status"], "staging_must_be_outside_station")
        self.assertEqual(list(unsafe.iterdir()), [])

    @unittest.skipIf(os.name == "nt", "Windows symlink creation may require elevation")
    def test_dangling_symlink_is_not_an_output(self):
        target = self.base / "must-not-exist.zip"
        self.bundle.symlink_to(target)
        with self.assertRaisesRegex(s.Refusal, "unsupported_link"):
            s.pack(self.station, {}, self.bundle)
        self.assertFalse(target.exists())

    def test_path_filters(self):
        for name in ("../x", "a/C:stream", "a/NUL.txt", "a/x.", "a/x\\y"):
            with self.subTest(name=name), self.assertRaises(s.Refusal):
                s.portable(name)


if __name__ == "__main__":
    unittest.main()
