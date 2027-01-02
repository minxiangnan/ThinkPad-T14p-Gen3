"""Tests for the objective verifier: G0 dump validation, gate verdicts, fake-Darwin command checks."""
import json
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
import sys

sys.path.insert(0, str(REPO / "tools"))
import verify  # noqa: E402


def acpi_table(sig: bytes, body: bytes = b"", oem: bytes = b"LENOVO", tid: bytes = b"TP-TEST ") -> bytes:
    total = 36 + len(body)
    hdr = bytearray(36)
    hdr[0:4] = sig
    struct.pack_into("<I", hdr, 4, total)
    hdr[8] = 2
    hdr[10:16] = oem.ljust(6, b" ")[:6]
    hdr[16:24] = tid.ljust(8, b" ")[:8]
    struct.pack_into("<I", hdr, 24, 1)
    hdr[28:32] = b"INTL"
    struct.pack_into("<I", hdr, 32, 1)
    table = bytearray(hdr) + body
    table[9] = 0
    table[9] = (-sum(table)) & 0xFF
    return bytes(table)


def madt_table(entries: bytes) -> bytes:
    return acpi_table(b"APIC", b"\x00" * 8 + entries, tid=b"MADT-TEST")


class FakeRunner:
    def __init__(self, responses=None, files=(), sizes=None):
        self.responses = responses or []  # list of (needle, CmdResult | callable(cmd)->CmdResult)
        self.files = set(files)
        self.sizes = sizes or {}
        self.calls = []

    def run(self, cmd, timeout=30, cwd=None):
        joined = " ".join(str(c) for c in cmd)
        self.calls.append(joined)
        for needle, res in self.responses:
            if needle in joined:
                return res(joined) if callable(res) else res
        return verify.CmdResult(127, "", f"unmatched fake command: {joined}")

    def which(self, name):
        return None

    def exists(self, path):
        return path in self.files

    def file_size(self, path):
        return self.sizes.get(path, -1)


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t14p-verify-test-"))
        self.g0 = self.tmp / "state" / "g0"
        (self.g0 / "acpi").mkdir(parents=True)
        (self.g0 / "edid").mkdir(parents=True)
        self.write_g0_good()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_g0_good(self):
        g0 = self.g0
        (g0 / "meta.json").write_text(json.dumps({
            "collected_at": "2026-12-30T00:00:00Z", "product_name": "ThinkPad T14p Gen 3",
            "bios_version": "R2WET44W", "kernel": "6.12", "missing_tools": [],
        }), encoding="utf-8")
        lspci = "\n".join([
            "00:02.0 VGA compatible controller [0300]: Intel Corporation Arc 130T [8086:7d51] (rev 03)",
            "00:07.0 Audio device [0403]: Intel Corporation Device [8086:7728]",
            "00:15.0 Serial bus controller [0c80]: Intel Corporation Device [8086:7778]",
            "00:15.1 Serial bus controller [0c80]: Intel Corporation Device [8086:7779]",
            "00:14.0 USB controller [0c03]: Intel Corporation Device [8086:777d]",
            "00:14.3 Network controller [0280]: Intel Corporation Device [8086:7740]",
        ])
        (g0 / "lspci.txt").write_text(lspci, encoding="utf-8")
        (g0 / "lsusb.txt").write_text("Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub\n", encoding="utf-8")
        (g0 / "dmidecode.txt").write_text("System Information\n\tManufacturer: LENOVO\n\tProduct Name: ThinkPad T14p Gen 3\n", encoding="utf-8")
        (g0 / "lscpu.txt").write_text("CPU(s): 14\nModel name: Intel(R) Core(TM) Ultra 5 225H\n", encoding="utf-8")
        dsdt_body = b"PC00 PCHS XHCI I2C0 GPRW PS2K _OSI BAT1 PCHA PNP0C50"
        (g0 / "acpi" / "DSDT.aml").write_bytes(acpi_table(b"DSDT", dsdt_body, tid=b"CB-01   "))
        # two x2APIC (type 9) entries, 16 bytes each: type, len, reserved(2), apic id(4), flags(4), uid(4)
        e1 = bytes([9, 16, 0, 0]) + struct.pack("<III", 0, 1, 0)
        e2 = bytes([9, 16, 0, 0]) + struct.pack("<III", 2, 1, 1)
        (g0 / "acpi" / "APIC.aml").write_bytes(madt_table(e1 + e2))
        edid = bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00" + b"\x00" * 248)
        edid[126] = 1
        edid[127] = -sum(edid[:127]) % 256
        edid[128] = 0x70
        edid[255] = -sum(edid[128:255]) % 256
        (g0 / "edid" / "card0-eDP-1.bin").write_bytes(edid)

    # ------------------------------------------------------------------ G0
    def test_g0_passes_on_complete_dump(self):
        rep = verify.run_gate(root=self.tmp, gate="G0")
        self.assertEqual(rep["verdict"], "PASS", rep)
        self.assertEqual(rep["blocking_failures"], [])
        by_id = {c["id"]: c for c in rep["checks"]}
        self.assertTrue(by_id["g0.acpi_dsdt"]["status"] == "pass")
        self.assertEqual(by_id["g0.acpi_apic"]["evidence"]["x2apic_only"], True)
        self.assertEqual(by_id["g0.key_pci"]["evidence"]["optional"].get("BE201 Wi-Fi"), True)

    def test_inner_panel_requires_all_checksums_and_no_hdmi_fallback(self):
        panel = self.g0 / 'edid/card0-eDP-1.bin'
        data = panel.read_bytes()
        (panel.parent / 'card0-HDMI-A-1.bin').write_bytes(data)
        for bad in (data[:128], data[:-1] + b'?', b''):
            panel.write_bytes(bad)
            self.assertIn('g0.edid', verify.run_gate(root=self.tmp)['blocking_failures'])

    def test_wrong_machine_and_generated_acpi_cannot_pass_as_native(self):
        (self.g0 / 'dmidecode.txt').write_text('Product Name: ThinkPad E16')
        (self.g0 / 'acpi').rename(self.g0 / 'acpi-out')
        failures = verify.run_gate(root=self.tmp)['blocking_failures']
        for check in ('g0.dmidecode', 'g0.acpi_dsdt', 'g0.acpi_apic'):
            self.assertIn(check, failures)

    def test_madt_wrong_format_and_malformed_record(self):
        for entries in (bytes([0, 8]) + bytes(6), bytes([9, 16]) + bytes(14) + bytes([1, 0])):
            (self.g0 / 'acpi/APIC.aml').write_bytes(madt_table(entries))
            self.assertIn('g0.acpi_apic', verify.run_gate(root=self.tmp)['blocking_failures'])

    def test_g0_fails_when_dsdt_corrupt(self):
        (self.g0 / "acpi" / "DSDT.aml").write_bytes(b"NOPE" + b"\x00" * 60)
        rep = verify.run_gate(root=self.tmp, gate="G0")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("g0.acpi_dsdt", rep["blocking_failures"])
        self.assertNotIn("g0.acpi_apic", rep["blocking_failures"])

    def test_g0_fails_when_tool_missing_in_meta(self):
        meta = json.loads((self.g0 / "meta.json").read_text(encoding="utf-8"))
        meta["missing_tools"] = ["acpidump"]
        (self.g0 / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        rep = verify.run_gate(root=self.tmp, gate="G0")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("g0.meta", rep["blocking_failures"])

    # ------------------------------------------------------------------ platform gating
    def test_macos_gate_fails_cleanly_on_windows(self):
        rep = verify.run_gate(root=self.tmp, gate="G1", os_name="Windows")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertEqual(rep["blocking_failures"], ["g1.platform"])

    # ------------------------------------------------------------------ G1 fake macOS
    def g1_runner(self, model="MacBookPro16,2", bootargs="keepsyms=1 debug=0x100 -v", version="26.0", build="25A354"):
        return FakeRunner([
            ("sw_vers -productVersion", verify.CmdResult(0, version + "\n")),
            ("sw_vers -buildVersion", verify.CmdResult(0, build + "\n")),
            ("sysctl -n hw.model", verify.CmdResult(0, model + "\n")),
            ("sysctl -n kern.bootargs", verify.CmdResult(0, bootargs + "\n")),
            ("pgrep -x WindowServer", verify.CmdResult(0, "1234\n")),
            ("stat -f %Su /dev/console", verify.CmdResult(0, "t14p\n")),
            ("system_profiler SPDisplaysDataType", verify.CmdResult(0, "Displays:\n  Resolution: 3072 x 1920 Retina\n  Main Display: Yes\n")),
            ("find /Library/Logs/DiagnosticReports", verify.CmdResult(1, "", "find: /Library/Logs/DiagnosticReports: No such file or directory\n")),
            ("nvram 4D1FDA02", verify.CmdResult(0, "4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102:opencore-version\t0.0.0\n")),
        ])

    def test_g1_passes_with_fake_darwin(self):
        rep = verify.run_gate(root=self.tmp, gate="G1", runner=self.g1_runner(), os_name="Darwin")
        self.assertEqual(rep["verdict"], "PASS", json.dumps(rep, indent=1))
        self.assertEqual(rep["counts"]["fail"], 0)

    def test_g1_fails_on_old_macos_or_wrong_smbios(self):
        rep = verify.run_gate(root=self.tmp, gate="G1", runner=self.g1_runner(model="iMac20,1"), os_name="Darwin")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("g1.smbios", rep["blocking_failures"])
        rep = verify.run_gate(root=self.tmp, gate="G1", runner=self.g1_runner(version="15.7"), os_name="Darwin")
        self.assertIn("g1.macos_version", rep["blocking_failures"])

    def test_manual_pass_cannot_mask_required_failure(self):
        manual_dir = self.tmp / "state" / "manual"
        manual_dir.mkdir(parents=True)
        (manual_dir / "g1.smbios.json").write_text(json.dumps({
            "check": "g1.smbios", "gate": "G1", "status": "pass", "note": "override for test",
            "at": "2026-12-30T00:00:00Z",
        }), encoding="utf-8")
        rep = verify.run_gate(root=self.tmp, gate="G1", runner=self.g1_runner(model="iMac20,1"), os_name="Darwin")
        by_id = {c["id"]: c for c in rep["checks"]}
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertFalse(by_id["g1.smbios"]["manual"])
        self.assertEqual(by_id["g1.smbios"]["status"], "fail")

    # ------------------------------------------------------------------ G3 fake macOS
    def g3_runner(self, flips="123", metal=None, display=None):
        metal = metal if metal is not None else {
            "ok": True, "device_name": "Intel(R) Graphics", "metal3": True, "readback_ok": True,
            "bad_pixels": 0, "iterations": 1,
        }
        display = display if display is not None else {
            "ok": True, "displays": [{
                "id": 1, "is_main": True, "is_builtin": True,
                "current": {"width": 2048, "height": 1280, "pixel_width": 3072, "pixel_height": 1920, "scale_x": 1.5, "scale_y": 1.5, "hidpi": True, "refresh_hz": 120.0},
                "modes": [
                    {"width": 2048, "height": 1280, "pixel_width": 3072, "pixel_height": 1920, "scale_x": 1.5, "scale_y": 1.5, "hidpi": True, "refresh_hz": 120.0},
                    {"width": 2048, "height": 1280, "pixel_width": 3072, "pixel_height": 1920, "scale_x": 1.5, "scale_y": 1.5, "hidpi": True, "refresh_hz": 60.0},
                ],
            }],
        }
        counts = iter([int(flips) + i if int(flips) > 0 else 0 for i in range(3)])
        km = ("org.watchthelight.XeGfx (0.0.48)\norg.watchthelight.XeGfxAccel (1.0)\n")
        return FakeRunner(
            responses=[
                ("t14p-metalprobe", verify.CmdResult(0, json.dumps(metal))),
                ("t14p-displayprobe", verify.CmdResult(0, json.dumps(display))),
                ("kmutil showloaded", verify.CmdResult(0, km)),
                ("sysctl -n debug.xegfxaccel_boot", verify.CmdResult(0, "2\n")),
                ("sysctl -n debug.xegfxaccel_iop_xe_flips", lambda _: verify.CmdResult(0, str(next(counts)))),
                ("pgrep -x WindowServer", verify.CmdResult(0, "1234\n")),
                ("ioreg -l -w0", verify.CmdResult(0, "AppleBacklightDisplay\n")),
                ("screencapture", verify.CmdResult(1, "", "no permission")),
            ],
            files={"/usr/local/bin/t14p-metalprobe", "/usr/local/bin/t14p-displayprobe"},
        )

    def set_manual(self, check_id, gate, status="pass", note="ok"):
        d = self.tmp / "state" / "manual"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{check_id}.json").write_text(json.dumps({
            "check": check_id, "gate": gate, "status": status, "note": note, "at": "2026-12-30T00:00:00Z",
        }), encoding="utf-8")

    def test_g3_passes_with_fake_gpu_and_display(self):
        self.set_manual("g3.desktop_visual", "G3")
        rep = verify.run_gate(root=self.tmp, gate="G3", runner=self.g3_runner(), os_name="Darwin")
        self.assertEqual(rep["verdict"], "PASS", json.dumps(rep, indent=1))
        by_id = {c["id"]: c for c in rep["checks"]}
        self.assertEqual(by_id["g3.refresh_rate"]["status"], "pass")
        self.assertEqual(by_id["g3.display_mode"]["status"], "pass")
        self.assertEqual(by_id["g3.metal_probe"]["evidence"]["device_name"], "Intel(R) Graphics")
        self.assertEqual(by_id["g3.display_mode"]["evidence"]["width"], 2048)

    def test_g3_rejects_native_one_x_desktop(self):
        display = {
            "ok": True, "displays": [{
                "id": 1, "is_main": True, "is_builtin": True,
                "current": {"width": 3072, "height": 1920, "pixel_width": 3072, "pixel_height": 1920,
                            "scale_x": 1.0, "scale_y": 1.0, "hidpi": False, "refresh_hz": 120.0},
            }],
        }
        rep = verify.run_gate(root=self.tmp, gate="G3", runner=self.g3_runner(display=display), os_name="Darwin")
        self.assertIn("g3.display_mode", rep["blocking_failures"])

    def test_g3_fails_without_flips_or_120hz_or_manual(self):
        rep = verify.run_gate(root=self.tmp, gate="G3", runner=self.g3_runner(flips="0"), os_name="Darwin")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("g3.xegfx_flips", rep["blocking_failures"])
        self.assertIn("g3.desktop_visual", rep["blocking_failures"])  # manual not recorded

        display60 = {
            "ok": True, "displays": [{
                "id": 1, "is_main": True, "is_builtin": True,
                "current": {"width": 1536, "height": 960, "pixel_width": 3072, "pixel_height": 1920, "refresh_hz": 60.0},
                "modes": [{"width": 1536, "height": 960, "pixel_width": 3072, "pixel_height": 1920, "refresh_hz": 60.0}],
            }],
        }
        self.set_manual("g3.desktop_visual", "G3")
        rep = verify.run_gate(root=self.tmp, gate="G3", runner=self.g3_runner(display=display60), os_name="Darwin")
        self.assertEqual(rep["verdict"], "FAIL")
        self.assertIn("g3.refresh_rate", rep["blocking_failures"])

    # ------------------------------------------------------------------ non-required checks never block
    def test_non_required_fail_does_not_block(self):
        results = [
            verify.CheckResult("a", "G1", "required ok", True, "pass", "ok"),
            verify.CheckResult("b", "G1", "info fails", False, "fail", "meh"),
            verify.CheckResult("c", "G1", "info skip", False, "skip", "not applicable"),
        ]
        ctx = verify.CheckContext(self.tmp, os_name="Darwin")
        rep = verify.compute_report("G1", results, ctx)
        self.assertEqual(rep["verdict"], "PASS")
        self.assertEqual(rep["blocking_failures"], [])
        self.assertEqual(rep["counts"], {"pass": 1, "fail": 1, "skip": 1})

    def test_wired_requires_dedicated_bundle_and_actual_route(self):
        for name, rc, expected in [('com.insanelymac.IntelMausiEthernet', 0, ('pass', 'pass')),
                                   ('com.insanelymac.IntelMausiEthernet', 2, ('pass', 'fail')),
                                   ('com.insanelymac.IntelMausiEthernet.old', 0, ('fail', 'pass'))]:
            runner = FakeRunner([('kmutil showloaded', verify.CmdResult(0, name)),
                                 ('recovery_network.sh', verify.CmdResult(rc, 'mock'))])
            ctx = verify.CheckContext(self.tmp, runner=runner, os_name='Darwin')
            self.assertEqual((verify.c_g2_eth_driver(ctx)[0], verify.c_g2_ethernet(ctx)[0]), expected)

    def test_g3_frozen_counter_and_external_panel_do_not_count(self):
        display = {'ok': True, 'displays': [
            {'is_main': True, 'is_builtin': False, 'current': {'refresh_hz': 120}},
            {'is_main': False, 'is_builtin': True, 'current': {'refresh_hz': 100}}]}
        runner = self.g3_runner(display=display)
        runner.responses.insert(0, ('debug.xegfxaccel_iop_xe_flips', verify.CmdResult(0, '1200')))
        blocked = verify.run_gate(root=self.tmp, gate='G3', runner=runner, os_name='Darwin')['blocking_failures']
        self.assertIn('g3.xegfx_flips', blocked)
        self.assertIn('g3.refresh_rate', blocked)

    def test_g7_rejects_short_or_incomplete_stress(self):
        ctx = verify.CheckContext(self.tmp, os_name='Darwin')
        result = self.tmp / 'state/stress-result.json'
        result.parent.mkdir(exist_ok=True)
        good = dict(completed=True, duration_seconds=604800, target_seconds=604800,
                    cycles=10080, panics=0, probe_fails=0, windowserver_restarts=0, metal_probe='probe')
        for changes in ({}, {'duration_seconds': 259200}, {'panics': 1}, {'windowserver_restarts': 1},
                        {'probe_fails': 1}, {'metal_probe': ''}, {'completed': False}):
            result.write_text(json.dumps({**good, **changes}), encoding='utf-8')
            self.assertEqual(verify.c_g7_stress(ctx)[0], 'fail' if changes else 'pass')

    def test_table_helper_rejects_bad_checksum(self):
        good = acpi_table(b"DSDT", b"x")
        self.assertTrue(verify._table_ok(good, b"DSDT"))
        bad = bytearray(good)
        bad[9] ^= 0xFF
        self.assertFalse(verify._table_ok(bytes(bad), b"DSDT"))


if __name__ == "__main__":
    unittest.main()
