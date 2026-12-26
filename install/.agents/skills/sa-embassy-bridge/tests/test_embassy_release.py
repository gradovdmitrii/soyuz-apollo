"""
---
name: embassy-release-tests
description: Check the packaged bridge route and default-deny behavior with synthetic fixtures.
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

import contextlib
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import Mock, patch

BRIDGE = Path(__file__).resolve().parents[1] / "scripts" / "embassy_bridge.py"


class EmbassyPackagedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="embassy-fixture-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".agents/sa").mkdir(parents=True)
        (self.root / ".agents/config").mkdir()
        (self.root / ".agents/VERSION").write_text("0.6.0\n", encoding="utf-8")
        (self.root / ".agents/AGENTS.md").write_text(
            "name: core-manual\norigin: Soyuz-Apollo Framework\n", encoding="utf-8"
        )
        (self.root / "AGENTS.md").write_text(
            "# Soyuz-Apollo installation\n" + "".join(f"- B{i}. Fixture rule\n" for i in range(2, 10)),
            encoding="utf-8",
        )
        (self.root / "sa.py").touch()
        (self.root / "projects/example-sphere").mkdir(parents=True)
        (self.root / "projects/example-sphere/AGENTS.md").write_text("# Fixture\n", encoding="utf-8")
        self.source = self.root / "example.md"
        self.source.write_bytes(b"# Synthetic note\n")
        self.target = "projects/example-sphere/artifacts/example.md"

    def call(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(BRIDGE), *map(str, args)],
            capture_output=True, text=True, check=False, timeout=10,
        )

    def binding(self, target=None):
        return ("--station-root", self.root, "--sphere", "example-sphere",
                "--source", self.source, "--target-rel", target or self.target)

    def allow(self):
        self.config.write_text('[embassy]\nallowed_spheres = ["example-sphere"]\n', encoding="utf-8")

    @property
    def config(self):
        return self.root / ".agents/config/instance.toml"

    @property
    def artifact(self):
        return self.root / self.target

    @property
    def staging(self):
        directory = self.root / "staging"
        directory.mkdir(exist_ok=True)
        return directory

    def expect(self, result, rc, text):
        observed = result.stdout + result.stderr
        self.assertEqual(result.returncode, rc, observed)
        self.assertIn(text, observed)
        self.assertNotIn("Traceback", observed)

    def prepare(self, *, ticket_name="ticket.json", **overrides):
        self.allow()
        ticket = self.staging / ticket_name
        self.expect(self.call("plan", *self.binding(), "--ticket-out", ticket), 0, "STATUS: rules_checked")
        checked = json.loads(ticket.read_text(encoding="utf-8"))
        grant = self.staging / "grant.json"
        approved = {
            "schema": 1, "access_mode": "write_granted", "owner_quote": "Synthetic fixture approval",
            "approved_sphere": checked["sphere"], "approved_target_rel": checked["target_rel"],
            "approved_source_sha256": checked["source_sha256"], "approved_rules_sha256": checked["rules_sha256"],
        }
        approved.update(overrides)
        grant.write_text(json.dumps(approved), encoding="utf-8")
        return ticket, grant

    def delivery(self, ticket, grant=None, journal=None):
        args = ["deliver", *self.binding(), "--plan-ticket", ticket]
        if grant is not None:
            args += ["--auth-grant", grant]
        if journal is not None:
            args += ["--journal", journal]
        return self.call(*args)

    def queue_stage(self, backend="simulation"):
        return self.call("queue-stage", "--backend", backend, "--queue-dir", self.staging / "queue",
                         "--session-id", "fixture-one", "--item-id", "test-note", "--sphere", "example-sphere",
                         "--source", self.source, "--target-rel", self.target)

    def queue_restore(self, dest):
        return self.call("queue-restore", "--queue-dir", self.staging / "queue",
                         "--item-id", "test-note", "--session-id", "fixture-two", "--out", dest)

    def policy(self, *args, agent="fixture-agent"):
        return self.call(args[0], "--station-root", self.root, "--agent-id", agent, *args[1:])

    def snapshot(self):
        return {path.relative_to(self.root).as_posix(): sha256(path.read_bytes()).hexdigest()
                for path in self.root.rglob("*") if path.is_file()}

    def plan(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(BRIDGE), "plan", "--station-root", str(self.root),
             "--source", str(self.source), "--target-rel", self.target, *args],
            capture_output=True, text=True, check=False,
        )

    def test_implicit_sphere_is_refused(self):
        result = self.plan()
        self.assertEqual(result.returncode, 2)
        self.assertIn("--sphere", result.stderr)
        self.assertFalse((self.root / self.target).exists())

    def test_empty_allowlist_and_explicit_scope(self):
        cfg = self.root / ".agents/config/instance.toml"
        for contents in (None, "[embassy]\nallowed_spheres = []\n"):
            if contents is not None:
                cfg.write_text(contents, encoding="utf-8")
            result = self.plan("--sphere", "example-sphere")
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("STATUS: sphere_not_allowed", result.stdout)
        cfg.write_text('[embassy]\nallowed_spheres = ["example-sphere"]\n', encoding="utf-8")
        result = self.plan("--sphere", "example-sphere")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("STATUS: rules_checked", result.stdout)
        self.assertFalse((self.root / self.target).exists())


    def test_plan_is_read_only_and_keeps_owners_existing_file(self):
        self.allow()
        self.artifact.parent.mkdir()
        self.artifact.write_bytes(b"Owner's older note.\n")
        before = self.snapshot()
        result = self.call("plan", *self.binding())
        self.expect(result, 0, "DISK_STATE: different_bytes")
        self.assertEqual(before, self.snapshot())

    def test_fingerprint_accepts_05_and_06_but_rejects_fake_framework(self):
        self.allow()
        stamp = self.root / ".agents/VERSION"
        root_rules = self.root / "AGENTS.md"
        rules = root_rules.read_text(encoding="utf-8")
        for version in ("0.5.0", "0.6.0"):
            stamp.write_text(version + "\n", encoding="utf-8")
            self.expect(self.call("plan", *self.binding()), 0, "STATUS: rules_checked")
        root_rules.write_text(rules.replace("- B7. Fixture rule\n", ""), encoding="utf-8")
        self.expect(self.call("plan", *self.binding()), 1, "STATUS: not_a_soyuz_apollo_station")

    def test_child_scope_escapes_and_secret_targets_are_refused(self):
        self.allow()
        for target in ("projects/other/artifacts/a.md", "projects/example-sphere/artifacts/../a.md",
                       "projects/example-sphere/artifacts/credential.pem", str(self.root / "absolute.md")):
            with self.subTest(target=target):
                self.expect(self.call("plan", *self.binding(target)), 1, "STATUS: path_violation")

    def test_payload_not_utf8_lf_is_refused_without_writing(self):
        self.allow()
        for payload in (b"# Test\r\n", b"\xef\xbb\xbf# BOM\n", b"\xff\n"):
            self.source.write_bytes(payload)
            self.expect(self.call("plan", *self.binding()), 1, "STATUS: encoding_violation")
            self.assertFalse(self.artifact.exists())

    @staticmethod
    def fixture_pdf(width=200):
        objects = (
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} 200] >>".encode(),
        )
        result = b"%PDF-1.4\r\n%\xe2\xe3\xcf\xd3\r\n"
        offsets = []
        for i, body in enumerate(objects, 1):
            offsets.append(len(result))
            result += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(result)
        result += b"xref\n0 4\n0000000000 65535 f \n"
        result += b"".join(f"{n:010d} 00000 n \n".encode() for n in offsets)
        return result + f"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()

    def set_pdf(self):
        self.source = self.root / "example.pdf"
        self.source.write_bytes(self.fixture_pdf())
        self.target = "projects/example-sphere/artifacts/example.pdf"

    def test_pdf_delivery_requires_grant_and_verifies_bytes_in_sphere(self):
        self.set_pdf()
        payload = self.source.read_bytes()
        ticket, grant = self.prepare()
        self.assertFalse(self.artifact.exists())
        self.expect(self.delivery(ticket), 1, "STATUS: awaiting_permission")
        self.assertFalse(self.artifact.exists())
        journal = self.staging / "pdf.jsonl"
        self.expect(self.delivery(ticket, grant, journal), 0, "STATUS: verified_on_disk")
        result = self.artifact.read_bytes()
        self.assertEqual(payload, result)
        self.assertEqual(sha256(payload).hexdigest(), sha256(result).hexdigest())
        self.expect(self.delivery(ticket, grant, journal), 0, "OUTCOME: idempotent_already_present")
        self.source.write_bytes(self.fixture_pdf(210))
        ticket, grant = self.prepare(ticket_name="replacement-ticket.json")
        self.expect(self.delivery(ticket, grant), 1, "STATUS: version_conflict")
        self.assertEqual(result, self.artifact.read_bytes())

    def test_deliver_default_journal_is_visible_to_audit(self):
        ticket, grant = self.prepare()
        result = self.delivery(ticket, grant)
        self.expect(result, 0, "JOURNAL_WRITTEN: true")
        check = self.call("audit", "--station-root", self.root, "--sphere", "example-sphere")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertTrue((self.artifact.parent / "embassy-journal.jsonl").is_file())

    def test_deliver_preserves_receipt_failure_status(self):
        ticket, grant = self.prepare()
        self.artifact.parent.mkdir()
        (self.artifact.parent / "embassy-journal.jsonl").mkdir()
        self.expect(self.delivery(ticket, grant), 1, "STATUS: verified_on_disk_audit_incomplete")
        self.assertEqual(self.source.read_bytes(), self.artifact.read_bytes())

    def test_pdf_bad_format_or_suffix_refused(self):
        self.set_pdf()
        self.allow()
        self.source.write_bytes(b"not pdf")
        self.expect(self.call("plan", *self.binding()), 1, "STATUS: invalid_pdf_format")
        self.source.write_bytes(self.fixture_pdf())
        self.expect(self.call("plan", *self.binding(self.target[:-4] + ".txt")), 1,
                    "STATUS: unsupported_payload_type")
        self.source = self.root / "example.zip"
        self.source.write_bytes(b"fixture")
        self.target = "projects/example-sphere/artifacts/example.zip"
        self.expect(self.call("plan", *self.binding()), 1, "STATUS: unsupported_payload_type")
        self.assertFalse(self.artifact.exists())

    def test_pdf_too_large(self):
        self.set_pdf()
        self.allow()
        with self.source.open("r+b") as stream:
            stream.truncate(20 * 1024 * 1024 + 1)
        self.expect(self.call("plan", *self.binding()), 1, "STATUS: pdf_too_large")
        self.assertFalse(self.artifact.exists())

    def test_missing_or_mismatched_grant_is_refused(self):
        ticket, grant = self.prepare(approved_target_rel="projects/example-sphere/artifacts/other.md")
        self.expect(self.delivery(ticket), 1, "STATUS: awaiting_permission")
        self.expect(self.delivery(ticket, grant), 1, "STATUS: awaiting_permission")
        self.assertFalse(self.artifact.exists())

    def test_rule_or_payload_change_after_plan_stops_delivery(self):
        ticket, grant = self.prepare()
        self.source.write_bytes(b"changed payload\n")
        self.expect(self.delivery(ticket, grant), 1, "STATUS: preflight_mismatch")
        self.source.write_bytes(b"# Synthetic note\n")
        (self.root / "projects/example-sphere/AGENTS.md").write_text("# Changed rule\n", encoding="utf-8")
        self.expect(self.delivery(ticket, grant), 1, "STATUS: rules_changed")
        self.assertFalse(self.artifact.exists())

    def test_read_only_permission_denial_reports_one_attempt(self):
        ticket, grant = self.prepare(access_mode="read_only")
        before = self.snapshot()
        result = self.delivery(ticket, grant)
        self.expect(result, 1, "STATUS: access_denied")
        self.assertIn("ATTEMPTS: 1", result.stdout)
        self.assertIn("WROTE_DISK: false", result.stdout)
        self.assertEqual(before, self.snapshot())

    def test_os_permission_error_does_not_retry_create_or_leave_artifact(self):
        ticket, grant = self.prepare()
        main = runpy.run_path(str(BRIDGE))["main"]
        args = ["deliver", *self.binding(), "--plan-ticket", ticket, "--auth-grant", grant]
        output = io.StringIO()
        mock_write = Mock(side_effect=PermissionError("synthetic OS denial"))
        with patch.dict(main.__globals__, {"_atomic_create_no_overwrite": mock_write}), contextlib.redirect_stdout(output):
            self.assertEqual(main(list(map(str, args))), 1)
        mock_write.assert_called_once()
        self.assertIn("ATTEMPTS: 1", output.getvalue())
        self.assertIn("STATUS: access_denied", output.getvalue())
        self.assertIn("WROTE_DISK: false", output.getvalue())
        self.assertFalse(self.artifact.exists())
        self.assertFalse(list(self.artifact.parent.glob(".embassy-*.tmp")))

    def test_cli_flags_never_create_authorization(self):
        for flag in ("--allow-write", "--allow-write=true", "--force", "--overwrite"):
            self.expect(self.call("deliver", *self.binding(), flag), 1, "STATUS: refused_cli_flag_cannot_grant_write")
        self.assertFalse(self.artifact.exists())

    def test_create_readback_idempotence_conflict_and_verify_log(self):
        ticket, grant = self.prepare()
        journal = self.staging / "journal.jsonl"
        result = self.delivery(ticket, grant, journal)
        self.expect(result, 0, "READBACK_VERIFIED: true")
        digest = sha256(self.source.read_bytes()).hexdigest()
        self.assertEqual(sha256(self.artifact.read_bytes()).hexdigest(), digest)
        owner_bytes = self.artifact.read_bytes()
        mtime = self.artifact.stat().st_mtime_ns
        self.expect(self.delivery(ticket, grant, journal), 0, "OUTCOME: idempotent_already_present")
        self.assertEqual(mtime, self.artifact.stat().st_mtime_ns)
        verify = self.call("verify-log", "--journal", journal)
        self.expect(verify, 0, "CHAIN_VALID: true")
        self.assertIn("NO_TZ_NO_GEO: true", verify.stdout)
        for line in journal.read_text(encoding="utf-8").splitlines():
            self.assertEqual(json.loads(line)["readback_sha256"], digest)
        self.assertNotIn(owner_bytes.decode().strip(), journal.read_text(encoding="utf-8"))
        self.artifact.write_bytes(b"Owner's separate edit\n")
        self.expect(self.delivery(ticket, grant), 1, "STATUS: version_conflict")
        self.assertEqual(self.artifact.read_bytes(), b"Owner's separate edit\n")

    def test_tampered_journal_is_not_accepted(self):
        ticket, grant = self.prepare()
        journal = self.staging / "journal.jsonl"
        self.expect(self.delivery(ticket, grant, journal), 0, "STATUS: verified_on_disk")
        record = json.loads(journal.read_text(encoding="utf-8"))
        record["source_size"] = record["source_size"] + 1
        journal.write_text(json.dumps(record) + "\n", encoding="utf-8")
        self.expect(self.call("verify-log", "--journal", journal), 1, "CHAIN_VALID: false")

    def test_audit_flags_direct_write_and_preserves_it(self):
        self.allow()
        self.artifact.parent.mkdir()
        self.artifact.write_bytes(b"unregistered note\n")
        before = self.snapshot()
        result = self.call("audit", "--station-root", self.root, "--sphere", "example-sphere")
        self.expect(result, 1, "STATUS: unregistered_writes_detected")
        self.assertIn("UNREGISTERED_COUNT: 1", result.stdout)
        self.assertEqual(before, self.snapshot())

    @unittest.skipUnless(shutil.which("git"), "git is unavailable")
    def test_audit_distinguishes_clean_tracked_file_from_modified_file(self):
        self.allow()
        self.artifact.parent.mkdir()
        self.artifact.write_bytes(b"tracked note\n")
        cwd = self.artifact.parent.parent
        for args in (("init", "-q"), ("add", "--", "artifacts/example.md"),
                     ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Fixture")):
            result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.call("audit", "--station-root", self.root, "--sphere", "example-sphere")
        self.expect(result, 0, "GIT_PREEXISTING_COUNT: 1")
        self.artifact.write_bytes(b"modified tracked note\n")
        result = self.call("audit", "--station-root", self.root, "--sphere", "example-sphere")
        self.expect(result, 1, "UNREGISTERED_COUNT: 1")

    def test_simulated_queue_never_claims_cloud_and_never_restores_to_sphere(self):
        result = self.queue_stage()
        self.expect(result, 0, "STATUS: queued_simulation")
        self.assertIn("SAVED_IN_CLOUD: false", result.stdout)
        self.expect(self.queue_restore(self.artifact), 1, "STATUS: restore_must_target_staging")
        restored = self.staging / "restored.md"
        self.expect(self.queue_restore(restored), 0, "STATUS: restored_from_simulation")
        self.assertEqual(restored.read_bytes(), self.source.read_bytes())
        self.expect(self.queue_stage(), 1, "STATUS: version_conflict")
        restored.write_bytes(b"changed staged copy\n")
        self.expect(self.queue_restore(restored), 1, "STATUS: version_conflict")
        self.assertEqual(restored.read_bytes(), b"changed staged copy\n")
        self.assertFalse(self.artifact.exists())

    def test_cloud_adapter_request_and_local_cloud_claim_fail_closed(self):
        refusal = self.queue_stage("cloud-adapter")
        self.expect(refusal, 1, "STATUS: cloud_adapter_unavailable")
        self.assertIn("CLOUD_VERIFIED: false", refusal.stdout)
        self.assertFalse((self.staging / "queue").exists())
        self.expect(self.queue_stage(), 0, "STATUS: queued_simulation")
        meta = self.staging / "queue/test-note.json"
        value = json.loads(meta.read_text(encoding="utf-8"))
        value["saved_in_cloud"] = True
        meta.write_text(json.dumps(value), encoding="utf-8")
        restored = self.staging / "restored.md"
        self.expect(self.queue_restore(restored), 1, "STATUS: cloud_adapter_unavailable")
        self.assertFalse(restored.exists())

    def test_policy_modes_require_quotes_and_remain_separate_from_writing(self):
        self.allow()
        self.expect(self.policy("policy-check"), 0, "MODE: ask")
        before = self.config.read_bytes()
        for mode in ("declined", "auto_embassy"):
            self.expect(self.policy("policy-set", "--mode", mode), 1, "STATUS: refused_missing_owner_quote")
            self.assertEqual(before, self.config.read_bytes())
            self.expect(self.policy("policy-set", "--mode", mode, "--owner-quote", "Fixture choice"), 0,
                        "STATUS: policy_updated")
            self.expect(self.policy("policy-check"), 0, f"MODE: {mode}")
            self.expect(self.policy("policy-check", agent="unconfigured"), 0, "MODE: ask")
            data = tomllib.loads(self.config.read_text(encoding="utf-8"))
            self.assertRegex(data["cloud_agents"]["fixture-agent"]["updated_at"],
                             r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
            self.assertEqual(data["embassy"]["allowed_spheres"], ["example-sphere"])
            before = self.config.read_bytes()
        ticket, _ = self.prepare()
        # Ensure auto_embassy is enabled when the missing grant is refused, rather than only checking the policy separately.
        self.expect(self.policy("policy-set", "--mode", "auto_embassy", "--owner-quote", "Fixture choice"), 0,
                    "STATUS: policy_updated")
        self.expect(self.delivery(ticket), 1, "STATUS: awaiting_permission")
        self.assertFalse(self.artifact.exists())

    def test_plugin_bundle_has_three_manifests_and_verified_single_source(self):
        out = self.staging / "plugin"
        result = self.call("pack-plugin", "--out", out)
        self.expect(result, 0, "STATUS: plugin_packed")
        self.assertIn("MCP_INCLUDED: false", result.stdout)
        self.expect(self.call("pack-plugin", "--out", out), 0, "STATUS: plugin_packed")
        manifest = (out / "plugin.json").read_bytes()
        for path in (".codex-plugin/plugin.json", ".claude-plugin/plugin.json"):
            self.assertEqual((out / path).read_bytes(), manifest)
        source = BRIDGE.parents[1]
        deployed = out / "skills/sa-embassy-bridge"
        files = ("SKILL.md", "README.md", "agents/openai.yaml", "references/state-schema.md",
                 "references/deploy-card.md", "scripts/embassy_bridge.py", "scripts/embassy_snapshot.py",
                 "tests/test_embassy_snapshot.py", "references/snapshot.md", "tests/test_embassy_release.py",
                 "references/cli.md",
                 "references/registry.md",
                 "scripts/family_registry.py",
                 "scripts/parcel_engine.py",
                 "scripts/sa_cloud_clone.py",
                 "scripts/station_contract.py",
                 "tests/test_clone.py",)
        self.assertEqual({str(f.relative_to(deployed).as_posix()) for f in deployed.rglob("*") if f.is_file()}, set(files))
        digest_lines = []
        for path in files:
            data = (source / path).read_bytes()
            self.assertEqual((deployed / path).read_bytes(), data)
            digest_lines.append(f"{path}\t{sha256(data).hexdigest()}")
        actual = sha256(("\n".join(digest_lines) + "\n").encode()).hexdigest()
        self.assertIn("PACKAGE_SHA256: " + actual, result.stdout)
