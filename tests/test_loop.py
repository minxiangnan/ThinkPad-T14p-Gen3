"""End-to-end tests for hackctl's state machine (stdlib unittest, no extra deps)."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HACKCTL = REPO / "hackctl.py"
sys.path.insert(0, str(REPO / 'tools'))
import verify


class HackctlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t14p-loop-test-"))
        (self.tmp / "config").mkdir()
        shutil.copy2(REPO / "config" / "loop.json", self.tmp / "config" / "loop.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args, expect=0):
        proc = subprocess.run(
            [sys.executable, str(HACKCTL), "--root", str(self.tmp), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if expect is not None and proc.returncode != expect:
            self.fail(f"hackctl {' '.join(args)} rc={proc.returncode} (expected {expect})\n"
                      f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
        return proc

    def read_state(self):
        return json.loads((self.tmp / "state" / "state.json").read_text(encoding="utf-8"))

    def write_report(self, name, gate, verdict, checks=None):
        p = self.tmp / name
        if checks is None and verdict == 'PASS':
            checks = [{'id': s.id, 'required': True, 'status': 'pass'} for s in verify._gate_specs(gate) if s.required]
        p.write_text(json.dumps({
            'attempt': self.read_state()['active_attempt'], 'host': {'platform': 'Darwin'},
            "schema": 1, "gate": gate, "verdict": verdict, "generated_at": verify.now_iso(),
            "counts": {"pass": len(checks or []), "fail": 0, "skip": 0} if verdict == "PASS" else {"pass": 0, "fail": 1, "skip": 0},
            "blocking_failures": [] if verdict == "PASS" else ["fake.check"],
            "checks": checks or [],
        }), encoding="utf-8")
        return p

    def make_artifacts(self):
        cand = self.tmp / "dist"
        (cand / "EFI" / "OC" / "ACPI").mkdir(parents=True)
        cfg = cand / "EFI" / "OC" / "config.plist"
        cfg.write_text("original-config", encoding="utf-8")
        (cand / "EFI" / "OC" / "ACPI" / "APIC-T14P.aml").write_bytes(b"DSDT-test")
        (cand / "EFI" / "OC" / "OpenCore.efi").write_bytes(b"MZ-test")
        (self.tmp / "state" / "g0").mkdir(parents=True)
        (self.tmp / "state" / "g0" / "meta.json").write_text('{"ok": true}', encoding="utf-8")
        return cand, cfg

    def test_full_attempt_promote_and_rollback(self):
        self.run_cli("init")
        self.assertEqual(self.read_state()["current_gate"], "G0")

        self.run_cli("gate", "set", "G1", "in_progress", "--note", "start G1")
        self.run_cli("attempt", "new", "--gate", "G1", "--hypothesis", "baseline boots",
                     "--change", "EFI candidate g1-test", "--expect", "desktop", "--rollback", "restore EFI")
        state = self.read_state()
        self.assertEqual(state["active_attempt"], "A-0001")
        self.assertEqual(state["gates"]["G1"], "in_progress")
        pending = json.loads((self.tmp / "state" / "pending.json").read_text(encoding="utf-8"))
        self.assertEqual(pending["attempt"], "A-0001")
        self.assertEqual(pending["max_rollbacks"], 1)
        attempt = json.loads((self.tmp / "state" / "attempts" / "A-0001" / "attempt.json").read_text(encoding="utf-8"))
        self.assertEqual(attempt["status"], "awaiting_boot")
        self.assertEqual(attempt["expected"], ["desktop"])

        # only one active attempt at a time
        p = self.run_cli("attempt", "new", "--gate", "G1", "--hypothesis", "x", "--change", "y", expect=1)
        self.assertIn("still active", p.stderr)

        # verified PASS -> promote captures artifacts
        cand, cfg = self.make_artifacts()
        rep = self.write_report("pass.json", "G1", "PASS")
        self.run_cli("attempt", "verdict", "--report", str(rep))
        attempt = json.loads((self.tmp / "state" / "attempts" / "A-0001" / "attempt.json").read_text(encoding="utf-8"))
        self.assertEqual(attempt["status"], "verified")
        self.assertEqual(attempt["verdict"], "PASS")
        self.assertFalse((self.tmp / "state" / "pending.json").exists() is False)  # still pending until promoted

        self.run_cli("promote", "--attempt", "A-0001")
        state = self.read_state()
        self.assertEqual(state["gates"]["G1"], "passed")
        self.assertEqual(state["lkg"]["G1"]["attempt"], "A-0001")
        self.assertEqual(state["current_lkg"], "G1")
        self.assertIsNone(state["active_attempt"])
        self.assertFalse((self.tmp / "state" / "pending.json").exists())
        manifest = json.loads((self.tmp / "state" / "lkg" / "G1" / "manifest.json").read_text(encoding="utf-8"))
        rels = {f["path"] for f in manifest["files"]}
        self.assertIn("dist/EFI/OC/config.plist", rels)
        self.assertIn("dist/EFI/OC/ACPI/APIC-T14P.aml", rels)
        self.assertIn("dist/EFI/OC/OpenCore.efi", rels)
        self.assertIn("state/g0/meta.json", rels)
        self.assertEqual(len(rels), len(manifest["files"]), "overlapping globs must not duplicate files")
        self.assertTrue((self.tmp / "state" / "lkg" / "G1" / "A-0001" / "manifest.json").exists())

        # second attempt: FAIL -> rollback restores workspace files from LKG
        self.run_cli("attempt", "new", "--gate", "G1", "--hypothesis", "bad change", "--change", "break config")
        rep2 = self.write_report("fail.json", "G1", "FAIL")
        p = self.run_cli("attempt", "verdict", "--report", str(rep2), expect=2)
        self.assertIn("blocking", p.stdout)
        attempt = json.loads((self.tmp / "state" / "attempts" / "A-0002" / "attempt.json").read_text(encoding="utf-8"))
        self.assertEqual(attempt["status"], "failed")

        cfg.write_text("broken-config", encoding="utf-8")
        self.run_cli("rollback", "--attempt", "A-0002", "--restore-workspace", "--note", "bad change reverted")
        cfg_restored = cfg.read_text(encoding="utf-8")
        self.assertEqual(cfg_restored, "original-config")
        state = self.read_state()
        self.assertIsNone(state["active_attempt"])
        self.assertEqual(state["gates"]["G1"], "passed")
        self.assertFalse((self.tmp / "state" / "pending.json").exists())
        self.assertTrue((self.tmp / "state" / "rollback-request.json").exists())
        attempt = json.loads((self.tmp / "state" / "attempts" / "A-0002" / "attempt.json").read_text(encoding="utf-8"))
        self.assertEqual(attempt["status"], "rolled_back")

        # history has the whole chain
        hist = self.run_cli("history").stdout
        for token in ("init", "gate_set", "attempt_new", "verdict", "promote", "rollback"):
            self.assertIn(token, hist)

    def test_empty_stale_or_changed_pass_never_promotes(self):
        self.run_cli('init')
        self.run_cli('attempt', 'new', '--gate', 'G1', '--hypothesis', 'test', '--change', 'first')
        self.make_artifacts()
        empty = self.write_report('empty.json', 'G1', 'PASS', [])
        self.assertIn('inconsistent', self.run_cli('attempt', 'verdict', '--report', str(empty), expect=1).stderr)
        old = self.write_report('old.json', 'G1', 'PASS')
        self.run_cli('attempt', 'cancel')
        self.run_cli('attempt', 'new', '--gate', 'G1', '--hypothesis', 'test', '--change', 'second')
        self.assertIn('active attempt', self.run_cli('attempt', 'verdict', '--report', str(old), expect=1).stderr)
        good = self.write_report('current.json', 'G1', 'PASS')
        self.run_cli('attempt', 'verdict', '--report', str(good))
        (self.tmp / 'state/attempts/A-0002/accepted.json').write_text('{}')
        self.assertIn('changed', self.run_cli('promote', expect=1).stderr)
        self.assertFalse(self.read_state()['lkg'])

    def test_late_corruption_does_not_partially_restore(self):
        self.run_cli('init')
        self.run_cli('attempt', 'new', '--gate', 'G1', '--hypothesis', 'test', '--change', 'first')
        _, cfg = self.make_artifacts()
        report = self.write_report('good.json', 'G1', 'PASS')
        self.run_cli('attempt', 'verdict', '--report', str(report))
        self.run_cli('promote')
        self.run_cli('promote', '--attempt', 'A-0001', expect=1)
        self.run_cli('attempt', 'new', '--gate', 'G1', '--hypothesis', 'test', '--change', 'second')
        cfg.write_text('new content')
        last = self.read_state()['lkg']['G1']['files'][-1]['path']
        (self.tmp / 'state/lkg/G1/A-0001/files' / last).write_text('corrupt')
        self.assertIn('hash mismatch', self.run_cli('rollback', '--restore-workspace', expect=1).stderr)
        self.assertEqual(cfg.read_text(), 'new content')
        self.assertEqual(self.read_state()['active_attempt'], 'A-0002')
        self.assertFalse((self.tmp / 'state/rollback-request.json').exists())

    def test_wrong_gate_report_rejected(self):
        self.run_cli("init")
        self.run_cli("attempt", "new", "--gate", "G1", "--hypothesis", "h", "--change", "c")
        rep = self.write_report("wrong.json", "G2", "PASS")
        p = self.run_cli("attempt", "verdict", "--report", str(rep), expect=1)
        self.assertIn("does not match", p.stderr)

    def test_promote_requires_verified_and_artifact(self):
        self.run_cli("init")
        self.run_cli("attempt", "new", "--gate", "G1", "--hypothesis", "h", "--change", "c")
        # cannot promote before verdict
        p = self.run_cli("promote", "--attempt", "A-0001", expect=1)
        self.assertIn("not verified PASS", p.stderr)
        rep = self.write_report("pass.json", "G1", "PASS")
        self.run_cli("attempt", "verdict", "--report", str(rep))
        # no artifacts exist -> must fail without --allow-empty
        p = self.run_cli("promote", "--attempt", "A-0001", expect=1)
        self.assertIn("no artifacts matched", p.stderr)
        self.assertEqual(self.read_state()["active_attempt"], "A-0001")

    def test_cancel_and_manual_commands(self):
        self.run_cli("init")
        self.run_cli("attempt", "new", "--gate", "G2", "--hypothesis", "h", "--change", "c")
        self.run_cli("attempt", "cancel", "--note", "wrong idea")
        state = self.read_state()
        self.assertIsNone(state["active_attempt"])
        self.assertFalse((self.tmp / "state" / "pending.json").exists())
        self.assertEqual(state["gates"]["G2"], "in_progress")

        self.run_cli("manual", "set", "g2.audio_sound", "--status", "pass", "--note", "speakers audible")
        rec = json.loads((self.tmp / "state" / "manual" / "g2.audio_sound.json").read_text(encoding="utf-8"))
        self.assertEqual(rec["status"], "pass")
        self.assertEqual(rec["gate"], "G2")
        # non-manual checks may be explicitly overridden too
        self.run_cli("manual", "set", "g2.ethernet_driver", "--status", "pass", "--note", "USB tethering fallback")
        self.assertTrue((self.tmp / "state" / "manual" / "g2.ethernet_driver.json").exists())
        self.run_cli("manual", "clear", "g2.audio_sound")
        self.assertFalse((self.tmp / "state" / "manual" / "g2.audio_sound.json").exists())
        p = self.run_cli("manual", "set", "nope.check", "--status", "pass", expect=1)
        self.assertIn("unknown check", p.stderr)

    def test_status_json_and_doctor(self):
        self.run_cli("init")
        st = json.loads(self.run_cli("status", "--json").stdout)
        self.assertEqual(st["current_gate"], "G0")
        self.assertEqual(st["gates"]["G0"], "in_progress")
        self.run_cli("doctor")


if __name__ == "__main__":
    unittest.main()
