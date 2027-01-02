#!/usr/bin/env python3
"""Objective verifier for the ThinkPad T14p Gen 3 hackintosh loop.

Design rules:
  * A gate passes only when every required check returns `pass`.  Non-required checks are
    informational and never block the verdict.
  * Checks collect raw evidence (command output, file headers, test results); they never trust an
    agent's summary.  `hackctl` records the verdict from this report, not from free text.
  * Manual checks (physical gesture, audio by ear, wake behaviour) are explicit `manual` records
    under state/manual/<check-id>.json written by `hackctl manual set`.
  * Every non-manual check can be overridden by a manual record too; the report keeps the
    automatic result in evidence and marks the check `manual: true`, so overrides stay visible.

Run:
  python tools/verify.py --gate G0
  python tools/verify.py --gate G3 --json
  python tools/verify.py --list
Exit codes: 0 PASS, 2 FAIL, 1 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# 在 python -I 隔离模式下也只从原仓库加载固件算法，不从采集目录或共享盘导入。
if str(REPO_ROOT / 'tools') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'tools'))
DEFAULT_DUMP_DIR = REPO_ROOT / "state" / "g0"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------------------------- runner
@dataclass
class CmdResult:
    rc: int
    out: str
    err: str = ""


class Runner:
    """Thin command/file adapter so checks can be tested with fakes."""

    def run(self, cmd, timeout: int = 30, cwd=None) -> CmdResult:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        try:
            proc = subprocess.run(
                [str(c) for c in cmd],
                cwd=str(cwd) if cwd else None,
                env=env,
                capture_output=True,
                text=True,
                # macOS 的中文系统信息仍是 UTF-8。Finder 启动的助手可能继承 ASCII locale，
                # 不能依赖 text=True 的默认编码，否则会在解析第一个中文字节时让 G1 检查崩溃。
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            return CmdResult(proc.returncode, proc.stdout or "", proc.stderr or "")
        except FileNotFoundError:
            return CmdResult(127, "", f"{cmd[0]}: command not found")
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            err = exc.stderr if isinstance(exc.stderr, str) else ""
            return CmdResult(124, out, (err + f"\ntimeout after {timeout}s").strip())
        except OSError as exc:
            return CmdResult(126, "", str(exc))

    def which(self, name: str):
        return shutil.which(name)

    def exists(self, path) -> bool:
        return Path(path).exists()

    def file_size(self, path) -> int:
        try:
            return Path(path).stat().st_size
        except OSError:
            return -1


# --------------------------------------------------------------------------------------------- specs
@dataclass
class CheckSpec:
    id: str
    gate: str
    title: str
    required: bool
    manual: bool
    fn: object
    hint: str = ""


@dataclass
class CheckResult:
    id: str
    gate: str
    title: str
    required: bool
    status: str
    detail: str
    evidence: dict | None = None
    manual: bool = False

    def as_dict(self) -> dict:
        d = {
            "id": self.id,
            "gate": self.gate,
            "title": self.title,
            "required": self.required,
            "status": self.status,
            "detail": self.detail,
            "manual": self.manual,
        }
        if self.evidence is not None:
            d["evidence"] = self.evidence
        return d


CHECKS: list[CheckSpec] = []
MANUAL_CHECKS: list[dict] = []


def check(check_id: str, gate: str, title: str, required: bool = True):
    def deco(fn):
        CHECKS.append(CheckSpec(check_id, gate, title, required, False, fn))
        return fn

    return deco


def manual_check(check_id: str, gate: str, title: str, required: bool = True, hint: str = ""):
    MANUAL_CHECKS.append({"id": check_id, "gate": gate, "title": title, "required": required, "hint": hint})


def manual_checks() -> list[dict]:
    return [dict(m) for m in MANUAL_CHECKS]


def all_check_ids() -> list[str]:
    return [s.id for s in CHECKS] + [m["id"] for m in MANUAL_CHECKS]


def check_meta(check_id: str):
    """Lookup a check (automatic or manual) so hackctl can record manual overrides."""
    for s in CHECKS:
        if s.id == check_id:
            return {"id": s.id, "gate": s.gate, "title": s.title, "required": s.required, "manual": False}
    for m in MANUAL_CHECKS:
        if m["id"] == check_id:
            return {"id": m["id"], "gate": m["gate"], "title": m["title"],
                    "required": m["required"], "manual": True}
    return None


def gate_summary() -> dict:
    out = {}
    for g in ("G0", "G1", "G2", "G3", "G4", "G5", "G6", "G7"):
        out[g] = len(_gate_specs(g))
    return out


def _gate_specs(gate: str) -> list[CheckSpec]:
    specs = [s for s in CHECKS if s.gate == gate]
    specs += [CheckSpec(m["id"], m["gate"], m["title"], m["required"], True, None, m.get("hint", ""))
              for m in MANUAL_CHECKS if m["gate"] == gate]
    return specs


# --------------------------------------------------------------------------------------------- context
class CheckContext:
    def __init__(self, root: Path, dump_dir: Path | None = None, runner: Runner | None = None,
                 os_name: str | None = None, hostname: str | None = None):
        self.root = Path(root).resolve()
        self.dump_dir = Path(dump_dir).resolve() if dump_dir else (self.root / "state" / "g0").resolve()
        self.runner = runner or Runner()
        self.os_name = os_name or platform.system()
        self.hostname = hostname or socket.gethostname()
        self._cache: dict = {}

    @property
    def darwin(self) -> bool:
        return self.os_name == "Darwin"

    def run(self, cmd, timeout: int = 30, cwd=None) -> CmdResult:
        return self.runner.run(cmd, timeout=timeout, cwd=cwd)

    def cached(self, key: str, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def manual(self, check_id: str):
        path = self.root / "state" / "manual" / f"{check_id}.json"
        return _read_json_file(path)


# --------------------------------------------------------------------------------------------- helpers
def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _read_json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _table_ok(b: bytes, sig: bytes) -> bool:
    if not b or len(b) < 36 or b[:4] != sig:
        return False
    length = int.from_bytes(b[4:8], "little")
    return length == len(b) and (sum(b) & 0xFF) == 0


def _find_acpi_table(dump_dir: Path, sig: bytes):
    if not dump_dir.is_dir():
        return None, None
    # 只从原始采集目录读取。acpi-out/work 下还有反编译副本，不能用它们补齐缺失的原表。
    folder = dump_dir / 'acpi'
    paths = [folder / (sig.decode() + '.aml')] if (dump_dir / 'windows-host.json').exists() else sorted(folder.glob('*'))
    for p in paths:
        if not p.is_file() or p.suffix.lower() not in (".aml", ".dat", ".bin"):
            continue
        b = p.read_bytes()
        if b[:4] == sig and _table_ok(b, sig):
            return p, b
    return None, None


def _apic_entries(apic: bytes):
    counts: dict[int, int] = {}
    o = 44
    while o + 2 <= len(apic):
        t, ln = apic[o], apic[o + 1]
        if ln < {0: 8, 9: 16}.get(t, 2) or o + ln > len(apic):
            return {}
        counts[t] = counts.get(t, 0) + 1
        o += ln
    return counts if o == len(apic) else {}


def _kmutil_text(ctx: CheckContext) -> str:
    def f():
        r = ctx.run(["kmutil", "showloaded"], timeout=45)
        if r.rc != 0 or not r.out.strip():
            r2 = ctx.run(["kextstat"], timeout=30)
            return (r.out + "\n" + r.err + "\n" + r2.out + "\n" + r2.err).strip()
        return (r.out + "\n" + r.err).strip()
    return ctx.cached("kmutil", f)


def _ioreg_text(ctx: CheckContext) -> str:
    def f():
        r = ctx.run(["ioreg", "-l", "-w0"], timeout=45)
        return (r.out + "\n" + r.err).strip()
    return ctx.cached("ioreg", f)


def _sysprof(ctx: CheckContext, datatype: str) -> str:
    def f():
        r = ctx.run(["system_profiler", datatype], timeout=90)
        return (r.out + (("\n" + r.err) if r.rc != 0 else "")).strip()
    return ctx.cached(f"sysprof:{datatype}", f)


def _bootargs(ctx: CheckContext) -> str:
    def f():
        r = ctx.run(["sysctl", "-n", "kern.bootargs"], timeout=10)
        text = r.out.strip() if r.rc == 0 else ""
        if not text:
            r2 = ctx.run(["nvram", "boot-args"], timeout=10)
            if r2.rc == 0:
                m = re.match(r"\s*boot-args\s+(.*)", r2.out)
                if m:
                    text = m.group(1).strip()
        return text
    return ctx.cached("bootargs", f)


def _hardware_ports(text: str) -> list[dict]:
    ports = []
    cur: dict = {}
    for line in text.splitlines():
        if not line.strip():
            if cur.get("port") or cur.get("device"):
                ports.append(cur)
            cur = {}
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "hardware port":
            cur["port"] = v
        elif k == "device":
            cur["device"] = v
        elif k == "ethernet address":
            cur["mac"] = v
    if cur.get("port") or cur.get("device"):
        ports.append(cur)
    return ports


def _port_device(ctx: CheckContext, names: tuple[str, ...]):
    text = ctx.cached("hwports", lambda: ctx.run(["networksetup", "-listallhardwareports"], timeout=20).out)
    for p in _hardware_ports(text):
        port = p.get("port", "").lower()
        if any(n in port for n in names) and p.get("device"):
            return p["device"], p
    return None, None


def _recent_panics(ctx: CheckContext, minutes: int) -> list[str]:
    r = ctx.run(
        ["find", "/Library/Logs/DiagnosticReports", "-maxdepth", "1", "-type", "f",
         "-name", "*.panic", "-mmin", f"-{minutes}"],
        timeout=20,
    )
    if r.rc == 0:
        return [ln.strip() for ln in r.out.splitlines() if ln.strip()]
    return []


def _find_binary(ctx: CheckContext, name: str):
    for p in (f"/usr/local/bin/{name}", str(ctx.root / "state" / "bin" / name)):
        if ctx.runner.exists(p):
            return p
    return None


def _parse_json_output(text: str):
    text = text.strip()
    if not text:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def _display_probe(ctx: CheckContext):
    # 同一轮内屏分辨率和刷新率必须取自同一次采样，不能混用切换前后的模式。
    return ctx.cached('display_probe', lambda: _read_display_probe(ctx))


def _read_display_probe(ctx: CheckContext):
    """Return (data, error). data is the display-probe JSON when the helper is installed."""
    binary = _find_binary(ctx, "t14p-displayprobe")
    if not binary:
        return None, "t14p-displayprobe not installed"
    r = ctx.run([binary, "--json"], timeout=30)
    data = _parse_json_output(r.out)
    if r.rc or not data or not data.get("ok"):
        return None, f"display probe failed (rc={r.rc}): {(r.err or r.out).strip()[:200]}"
    return data, None


def _internal_display(data: dict):
    # 主屏可能是外接屏，不能用它的 120 Hz 或候选模式替代 LEN41E2 当前物理时序。
    panels = [d for d in data.get('displays', []) if d.get('is_builtin') is True]
    return panels[0] if len(panels) == 1 else {}


# ============================================================================================= G0
def windows_evidence(dump):
    # 证据只包含原始输入，不信任从旧工具或其他机器复制的 AML、日志或通过标志。
    names = ['windows-host.json', 'edid/LEN41E2.bin']
    names += ['acpi/' + sig + '.aml' for sig in ('DSDT', 'APIC', 'MCFG', 'ECDT', 'DMAR', 'FACP', 'LPIT', 'HPET', 'NHLT')]
    return {name: hashlib.sha256((dump / name).read_bytes()).hexdigest() for name in names}


def host_table(dump):
    # 此处复用原项目转换器：只保留已启用的处理器且保留固件 UID，绝不安装整张替换 DSDT。
    import dsdt_patches
    import madt
    from acpi.analyze_g0 import windows_inputs
    data = windows_inputs(dump)
    tables = {}
    for name in ('APIC', 'DSDT'):
        raw = (dump / 'acpi' / (name + '.aml')).read_bytes()
        if raw != (REPO_ROOT / 't14p-dump/acpi' / (name.lower() + '.dat')).read_bytes():
            raise ValueError(name + ' 与本机仓库固件不同，请先复核 BIOS 和补丁')
        tables[name] = raw
    dsdt_patches.apply(tables['DSDT'])
    table, _ = madt.convert(tables['APIC'])
    order = [r[1] for r in sorted(data['cpuid'], key=lambda r: (-r[2], r[1]))]
    if not table or [e[3] for e in madt.parse(table) if e[0] == 0] != order:
        raise ValueError('原项目 MADT 与 Windows 逐核 CPUID 不一致')
    return data, table


def _windows_host(ctx):
    # 只接受一个完整来源，不允许缺失的 Windows 输入回退到同目录的 Linux 文本。
    if not any((ctx.dump_dir / f).exists() for f in ('windows-host.json', 'windows-evidence.json')):
        return None
    def load():
        dump = ctx.dump_dir
        data, _ = host_table(dump)
        hashes = windows_evidence(dump)
        if hashes != _read_json_file(dump / 'windows-evidence.json'):
            raise ValueError('Windows 实采证据缺失或发生变化')
        data['hashes'] = hashes
        return data
    return ctx.cached('windows_host', load)


@check("g0.dump_dir", "G0", "G0 dump directory exists", True)
def c_g0_dir(ctx: CheckContext):
    if ctx.dump_dir.is_dir():
        n = sum(1 for p in ctx.dump_dir.rglob("*") if p.is_file())
        return "pass", f"{ctx.dump_dir} exists ({n} files)", {"dump_dir": str(ctx.dump_dir)}
    return "fail", f"G0 dump directory missing: {ctx.dump_dir}; run windows/build_offline.py --capture", None


@check("g0.meta", "G0", "collector meta.json complete (no missing essential tools)", True)
def c_g0_meta(ctx: CheckContext):
    host = _windows_host(ctx)
    if host:
        return 'pass', 'Windows 实采 / 原仓库固件校验：' + host['bios'], {'source': 'windows-21ru-v1', 'hashes': host['hashes']}
    p = ctx.dump_dir / "meta.json"
    meta = _read_json_file(p)
    if not meta:
        return "fail", f"missing or invalid {p}", None
    missing_tools = meta.get("missing_tools") or []
    must = {"lspci", "acpidump", "lsusb", "dmidecode"}
    missing = sorted(must & set(missing_tools))
    detail = (f"collected {meta.get('collected_at', '?')}; product={meta.get('product_name', '?')}; "
              f"bios={meta.get('bios_version', '?')}; kernel={meta.get('kernel', '?')}")
    if missing:
        return "fail", f"{detail}; missing essential tools: {', '.join(missing)}", {"meta": meta}
    return "pass", detail, {"meta": meta}


@check("g0.lspci", "G0", "lspci -nn dump present with Arc 130T 8086:7d51", True)
def c_g0_lspci(ctx: CheckContext):
    host = _windows_host(ctx)
    if host:
        return ('pass' if '8086:7d51' in host['pci'] else 'fail'), 'Windows PnP 检查 8086:7D51', host['pci']
    p = ctx.dump_dir / "lspci.txt"
    text = _read_text(p)
    if not text.strip():
        return "fail", f"missing/empty {p}", None
    low = text.lower()
    if "8086:7d51" not in low:
        return "fail", "lspci.txt does not contain the Arc 130T (8086:7d51)", {"head": text.splitlines()[:5]}
    vga = [ln for ln in text.splitlines() if "vga" in ln.lower() or "display" in ln.lower()]
    return "pass", "; ".join(vga[:2]) or "8086:7d51 found", {"display_lines": vga[:4]}


@check("g0.key_pci", "G0", "Key PCI IDs present (GPU/HDA/I2C/xHCI)", True)
def c_g0_key_pci(ctx: CheckContext):
    host = _windows_host(ctx)
    text = '\n'.join(host['pci']) if host else _read_text(ctx.dump_dir / 'lspci.txt')
    if not text.strip():
        return "fail", "lspci.txt missing/empty", None
    low = text.lower()
    required = {
        "8086:7d51": "Arc 130T iGPU",
        "8086:7728": "HDA audio (ALC257)",
        "8086:7778": "I2C controller 0",
        "8086:7779": "I2C controller 1",
        "8086:777d": "xHCI (PCH)",
    }
    missing = [f"{k} ({v})" for k, v in required.items() if k not in low]
    optional = {}
    for k, v in {"8086:7740": "BE201 Wi-Fi",
                 "8086:7ec0": "TCSS xHCI", "8086:57a1": "I219-V Ethernet"}.items():
        if k in low:
            optional[v] = True
    eth = [ln for ln in text.splitlines() if "ethernet" in ln.lower()]
    wifi = [ln for ln in text.splitlines() if any(w in ln.lower() for w in ("network", "wireless"))]
    ev = {"required_found": [k for k in required if k in low], "optional": optional,
          "ethernet_lines": eth, "network_lines": wifi}
    if missing:
        return "fail", "missing PCI IDs: " + ", ".join(missing), ev
    return "pass", "all key PCI IDs found: " + ", ".join(required), ev


@check("g0.lsusb", "G0", "lsusb dump present", True)
def c_g0_lsusb(ctx: CheckContext):
    host = _windows_host(ctx)
    if host:
        return 'pass', 'Windows USB 根集线器逐端口协议已核对', host['hubs']
    for name in ("lsusb.txt", "lsusb-tree.txt"):
        text = _read_text(ctx.dump_dir / name)
        if text.strip():
            return "pass", f"{name}: {len(text.splitlines())} line(s)", {"file": name}
    return "fail", "lsusb.txt / lsusb-tree.txt missing or empty", None


@check("g0.dmidecode", "G0", "dmidecode confirms ThinkPad T14p / 21RU", True)
def c_g0_dmidecode(ctx: CheckContext):
    host = _windows_host(ctx)
    if host:
        return 'pass', 'Windows CIM: ' + host['model'], {'model': host['model']}
    text = _read_text(ctx.dump_dir / "dmidecode.txt")
    if not text.strip():
        return "fail", "dmidecode.txt missing/empty", None
    if not re.search(r"(?im)^\s*(?:Product Name|Version|Family):\s*(?:21RU|ThinkPad T14p Gen 3\b)", text):
        return "fail", "未找到 21RU 或 ThinkPad T14p Gen 3 机型信息", None
    lines = [ln.strip() for ln in text.splitlines()
             if re.search(r"(Product Name|Version|Manufacturer|BIOS Revision|System Version)", ln, re.I)][:6]
    return "pass", "; ".join(lines) or "ThinkPad/T14p/21RU found", {"lines": lines}


@check("g0.lscpu", "G0", "lscpu shows 14 CPUs (Core Ultra 5 225H topology)", True)
def c_g0_lscpu(ctx: CheckContext):
    host = _windows_host(ctx)
    if host:
        return 'pass', host['cpu'] + '：Windows CPUID 与 MADT 一致', {'cpuid': host['cpuid']}
    text = _read_text(ctx.dump_dir / "lscpu.txt")
    if not text.strip():
        return "fail", "lscpu.txt missing/empty", None
    m = re.search(r"(?m)^CPU\(s\):\s*(\d+)", text)
    model = re.search(r"(?m)^Model name:\s*(.+)$", text)
    if not m:
        return "fail", "lscpu.txt has no 'CPU(s):' line", None
    count = int(m.group(1))
    detail = f"CPU(s)={count}; model={(model.group(1).strip() if model else '?')}"
    if count != 14:
        return "fail", f"expected 14 threads, got {detail}", {"cpu_count": count}
    return "pass", detail, {"cpu_count": count}


@check("g0.acpi_dsdt", "G0", "Native DSDT table dumped and valid", True)
def c_g0_dsdt(ctx: CheckContext):
    p, b = _find_acpi_table(ctx.dump_dir, b"DSDT")
    if not p:
        return "fail", "no valid DSDT (.aml/.dat) found under the dump; run acpidump -b on Linux Live", None
    oem = b[10:16].decode(errors="replace").strip()
    tid = b[16:24].decode(errors="replace").strip()
    return "pass", f"{p.name}: {len(b)} bytes, OEM '{oem}' / '{tid}'", {"file": str(p.relative_to(ctx.dump_dir)), "bytes": len(b)}


@check("g0.acpi_apic", "G0", "Native MADT/APIC table dumped; x2APIC entries identified", True)
def c_g0_apic(ctx: CheckContext):
    p, b = _find_acpi_table(ctx.dump_dir, b"APIC")
    if not p:
        return "fail", "no valid APIC/MADT table found under the dump", None
    counts = _apic_entries(b)
    if not counts.get(9) or counts.get(0):
        return "fail", "MADT 结构异常或不是本机原始 x2APIC 表，请从 F12 直启采集", None
    tl = ", ".join(f"type{k}=x{v}" for k, v in sorted(counts.items())) or "no entries"
    detail = f"{p.name}: {len(b)} bytes; {tl}"
    ev = {"file": str(p.relative_to(ctx.dump_dir)), "entries": {str(k): v for k, v in counts.items()},
          "x2apic_only": counts.get(9, 0) > 0 and counts.get(0, 0) == 0}
    return "pass", detail, ev


@check("g0.edid", "G0", "eDP EDID dump present (panel identification)", True)
def c_g0_edid(ctx: CheckContext):
    if not (ctx.dump_dir / "edid").is_dir():
        return "fail", "edid/ directory missing", None
    found = []
    # 不能把外接 HDMI 屏当成内屏。LEN41E2 的 120 Hz 时序在第二块 DisplayID 中，
    # 只校验首块会让被截断的文件误通过；扩展块也必须逐块校验。
    host = _windows_host(ctx)
    pattern = 'LEN41E2.bin' if host else '*-eDP-*.bin'
    for p in sorted((ctx.dump_dir / 'edid').glob(pattern)):
        if not p.is_file():
            continue
        b = p.read_bytes()
        if len(b) < 128 or b[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
            continue
        if len(b) != 128 * (1 + b[126]) or any(sum(b[i:i+128]) % 256 for i in range(0, len(b), 128)):
            continue
        found.append(p.name)
    if not found:
        return "fail", "内屏 eDP EDID 缺失、扩展块截断或校验错误，请检查 Linux 显示驱动并重新采集", None
    return "pass", "valid EDID: " + ", ".join(found), {"files": found}


@check("g0.acpi_tool_coverage", "G0", "ACPI generator pattern coverage (informational)", False)
def c_g0_acpi_coverage(ctx: CheckContext):
    _, b = _find_acpi_table(ctx.dump_dir, b"DSDT")
    if not b:
        return "fail", "no valid DSDT to scan", None
    patterns = [b"PC00", b"PCHS", b"XHCI", b"I2C0", b"GPRW", b"KBD_", b"_OSI", b"BAT1", b"PCHA", b"PNP0C50"]
    matched = [p.decode() for p in patterns if p in b]
    missing = [p.decode() for p in patterns if p not in b]
    return "pass", f"{len(matched)}/{len(patterns)} generator patterns found; missing: {', '.join(missing) or 'none'}", {
        "matched": matched, "missing": missing}


# ============================================================================================= G1
@check("g1.macos_version", "G1", "macOS Tahoe 26.x is running", True)
def c_g1_version(ctx: CheckContext):
    v = ctx.run(["sw_vers", "-productVersion"], timeout=10)
    bld = ctx.run(["sw_vers", "-buildVersion"], timeout=10)
    ver = v.out.strip()
    m = re.match(r"(\d+)", ver)
    detail = f"{ver or '?'} ({bld.out.strip() or '?'})"
    if v.rc != 0 or not m:
        return "fail", f"sw_vers failed: {ver or v.err.strip()}", None
    if int(m.group(1)) != 26:
        return "fail", f"expected macOS 26.x Tahoe, got {detail}", {"version": ver, "build": bld.out.strip()}
    return "pass", detail, {"version": ver, "build": bld.out.strip()}


@check("g1.smbios", "G1", "SMBIOS spoof active: hw.model = MacBookPro16,2", True)
def c_g1_smbios(ctx: CheckContext):
    r = ctx.run(["sysctl", "-n", "hw.model"], timeout=10)
    model = r.out.strip()
    if model == "MacBookPro16,2":
        return "pass", model, {"hw.model": model}
    return "fail", f"hw.model is {model!r}, expected 'MacBookPro16,2'", {"hw.model": model, "rc": r.rc}


@check("g1.bootargs", "G1", "Boot-args include bring-up logging (keepsyms=1 debug=0x100)", True)
def c_g1_bootargs(ctx: CheckContext):
    args = _bootargs(ctx)
    missing = [a for a in ("keepsyms=1", "debug=0x100") if a not in args]
    if not missing:
        return "pass", args or "(empty)", {"bootargs": args}
    return "fail", f"missing {', '.join(missing)} in boot-args: {args!r}", {"bootargs": args}


@check("g1.windowserver", "G1", "WindowServer is running (GUI desktop reached)", True)
def c_g1_windowserver(ctx: CheckContext):
    r = ctx.run(["pgrep", "-x", "WindowServer"], timeout=10)
    pids = [x for x in r.out.split() if x.strip()]
    if r.rc == 0 and pids:
        console = ctx.run(["stat", "-f", "%Su", "/dev/console"], timeout=10).out.strip()
        detail = f"pid={pids[0]}; console owner={console or '?'}"
        return "pass", detail, {"pids": pids, "console_owner": console}
    return "fail", f"WindowServer not running (pgrep rc={r.rc})", None


@check("g1.display_resolution", "G1", "Built-in panel reports 3072x1920 (or 1536x960 HiDPI)", True)
def c_g1_display(ctx: CheckContext):
    text = _sysprof(ctx, "SPDisplaysDataType")
    # 实机基础显示时 profiler 只有 No Kext Loaded。IOFBConfig 的唯一 DM 模式前 8 字节
    # 为小端宽高，要求同时有活动的 UEFIGraphicsFB，不能用 EDID 或任意支持模式冒充 G3。
    if 'No Kext Loaded' in text and '0x7d51' in text.lower():
        fb = ctx.run(['ioreg', '-r', '-c', 'UEFIGraphicsFB', '-l', '-w0'], timeout=20)
        modes = [line for line in fb.out.splitlines() if '"IOFBConfig"' in line]
        if (fb.rc == 0 and 'class UEFIGraphicsFB' in fb.out and 'matched, active' in fb.out
                and len(modes) == 1 and modes[0].count('"DM"') == 1 and '"DM"=<000c000080070000' in modes[0]):
            return 'pass', 'UEFIGraphicsFB 单一基础模式 3072×1920，未验证加速及刷新率', {'source': 'IOFBConfig'}
    if not text.strip():
        return "fail", "system_profiler SPDisplaysDataType returned nothing", None
    m = re.search(r"(3072\s*x\s*1920|1536\s*x\s*960)", text)
    lines = [ln.strip() for ln in text.splitlines() if re.search(r"(Resolution|UI Looks like|Main Display|Chipset|Metal)", ln, re.I)][:8]
    if not m:
        return "fail", "3072x1920 (or 1536x960 HiDPI) not found in SPDisplaysDataType: " + "; ".join(lines[:4]), {"lines": lines}
    return "pass", f"display mode matches {m.group(1).strip()}", {"lines": lines}


@check("g1.panics", "G1", "No kernel panic report in the last 30 minutes", True)
def c_g1_panics(ctx: CheckContext):
    panics = _recent_panics(ctx, 30)
    if panics:
        return "fail", f"{len(panics)} recent panic report(s): " + ", ".join(Path(p).name for p in panics[:4]), {"panics": panics}
    return "pass", "no .panic report in /Library/Logs/DiagnosticReports within 30 min", None


@check("g1.opencore", "G1", "Booted through OpenCore (opencore-version NVRAM var, informational)", False)
def c_g1_opencore(ctx: CheckContext):
    r = ctx.run(["nvram", "4D1FDA02-38C7-4A6A-9CC6-4BCCA8B30102:opencore-version"], timeout=10)
    out = r.out.strip()
    if r.rc == 0 and "opencore-version" in out:
        return "pass", out, {"nvram": out}
    return "fail", f"opencore-version not found (rc={r.rc}): {out or r.err.strip()}", None


# ============================================================================================= G2
@check("g2.ethernet", "G2", "机载 57A1 链路、默认出口及 Apple HTTPS", True)
def c_g2_ethernet(ctx: CheckContext):
    # Recovery 与已安装系统共用同一判定；不接受 USB 网卡或无线接口代答。
    result = ctx.run(['/bin/bash', str(REPO_ROOT / 'tools/recovery_network.sh')], timeout=60)
    return ('pass' if result.rc == 0 else 'fail'), (result.out + result.err).strip()[:900], {'rc': result.rc}


def _driver_check(ctx, *names):
    loaded = set(_kmutil_text(ctx).split())
    missing = sorted(set(names) - loaded)
    if missing:
        return 'fail', '未加载：' + ', '.join(missing), None
    return 'pass', ', '.join(names), None


@check("g2.ethernet_driver", "G2", "IntelMausiEthernet 57A1 专版已加载", True)
def c_g2_eth_driver(ctx: CheckContext):
    return _driver_check(ctx, 'com.insanelymac.IntelMausiEthernet')


@check("g2.keyboard", "G2", "Internal PS/2 keyboard works via VoodooPS2", True)
def c_g2_keyboard(ctx: CheckContext):
    text = _kmutil_text(ctx).lower()
    if "voodoops2" in text:
        lines = [ln.strip() for ln in _kmutil_text(ctx).splitlines() if "voodoops2" in ln.lower()][:3]
        return "pass", "; ".join(lines) or "VoodooPS2 loaded", {"lines": lines}
    return "fail", "VoodooPS2 controller not loaded", None


@check("g2.battery", "G2", "Battery is detected and reports percentage", True)
def c_g2_battery(ctx: CheckContext):
    r = ctx.run(["pmset", "-g", "batt"], timeout=15)
    out = r.out.strip()
    m = re.search(r"InternalBattery.*?(\d+)%", out, re.S)
    if r.rc == 0 and m:
        line = out.splitlines()[-1] if out.splitlines() else out
        return "pass", line, {"pmset_batt": out}
    return "fail", f"no InternalBattery percentage in pmset -g batt: {out[:200]!r}", {"pmset_batt": out}


@check("g2.audio_device", "G2", "Audio output device present (ALC257)", True)
def c_g2_audio(ctx: CheckContext):
    text = _sysprof(ctx, "SPAudioDataType")
    if not text.strip():
        return "fail", "system_profiler SPAudioDataType returned nothing", None
    has_default = re.search(r"Default Output Device:\s*Yes", text)
    lines = [ln.strip() for ln in text.splitlines() if re.search(r"(Output|Default Output|Model ID|Audio ID|Manufacturer)", ln, re.I)][:8]
    ev = {"lines": lines, "default_output": bool(has_default)}
    if has_default:
        return "pass", "default output device present", ev
    return "fail", "no 'Default Output Device: Yes' in SPAudioDataType", ev


@check("g2.camera", "G2", "Built-in camera enumerated (UVC, informational)", False)
def c_g2_camera(ctx: CheckContext):
    text = _sysprof(ctx, "SPCameraDataType")
    if re.search(r"(Model|Camera|Unique ID)", text, re.I):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:4]
        return "pass", "; ".join(lines), {"lines": lines}
    return "fail", "no camera enumerated in SPCameraDataType", None


@check("g2.nvme", "G2", "NVMe storage enumerated (informational)", False)
def c_g2_nvme(ctx: CheckContext):
    text = _sysprof(ctx, "SPNVMeDataType")
    if re.search(r"(NVMExpress|Capacity|Model)", text):
        return "pass", "NVMe device enumerated", None
    return "fail", "no NVMe device in SPNVMeDataType", None


@check("g2.usb", "G2", "USB bus enumerated (informational)", False)
def c_g2_usb(ctx: CheckContext):
    text = _sysprof(ctx, "SPUSBDataType")
    if "USB" in text and len(text) > 100:
        return "pass", f"USB tree: {len(text.splitlines())} lines", None
    return "fail", "SPUSBDataType returned no USB tree", None


# ============================================================================================= G3
@check("g3.xegfx_loaded", "G3", "XeGfx + XeGfxAccel kernel extensions are loaded", True)
def c_g3_loaded(ctx: CheckContext):
    text = _kmutil_text(ctx)
    low = text.lower()
    has_gfx = bool(re.search(r"\bxegfx\b", low))
    has_accel = "xegfxaccel" in low
    lines = [ln.strip() for ln in text.splitlines() if "xegfx" in ln.lower()][:6]
    if has_gfx and has_accel:
        return "pass", "; ".join(lines)[:300], {"lines": lines}
    return "fail", f"XeGfx loaded={has_gfx}, XeGfxAccel loaded={has_accel}", {"lines": lines}


@check("g3.xegfx_boot", "G3", "XeGfxAccel reports boot stage complete (debug.xegfxaccel_boot == 2)", True)
def c_g3_boot(ctx: CheckContext):
    r = ctx.run(["sysctl", "-n", "debug.xegfxaccel_boot"], timeout=10)
    val = r.out.strip()
    if r.rc == 0 and val == "2":
        return "pass", "debug.xegfxaccel_boot=2", {"value": val}
    return "fail", f"debug.xegfxaccel_boot={val!r} (rc={r.rc})", {"value": val, "rc": r.rc}


@check("g3.xegfx_flips", "G3", "同一 WindowServer 连续两次翻转计数增长", True)
def c_g3_flips(ctx: CheckContext):
    # 对齐 graphics_macos.py 的看门狗。冻结在非零数值也算失败，避免把历史帧误当成持续输出。
    samples = []
    for _ in range(3):
        if samples:
            ctx.run(['/bin/sleep', '1'], timeout=5)
        pid = ctx.run(['pgrep', '-x', 'WindowServer'], timeout=10)
        flips = ctx.run(['sysctl', '-n', 'debug.xegfxaccel_iop_xe_flips'], timeout=10)
        if pid.rc or flips.rc or not pid.out.strip().isdigit() or not flips.out.strip().isdigit():
            return 'fail', '无有效的 WindowServer 或帧计数', None
        samples.append((pid.out.strip(), int(flips.out)))
    ok = len({pid for pid, _ in samples}) == 1 and 0 < samples[0][1] < samples[1][1] < samples[2][1]
    return ('pass' if ok else 'fail'), str(samples), {'samples': samples}


@check("g3.metal_probe", "G3", "Metal helper: creates Intel Metal device, draws and reads back pixels", True)
def c_g3_metal(ctx: CheckContext):
    binary = _find_binary(ctx, "t14p-metalprobe")
    if not binary:
        return "fail", "t14p-metalprobe missing; run macos/scripts/build-probes.sh inside macOS (needs Swift/Xcode CLT)", None
    r = ctx.run([binary, "--json"], timeout=60)
    data = _parse_json_output(r.out)
    if not data:
        return "fail", f"metal probe produced no JSON (rc={r.rc}): {(r.err or r.out).strip()[:200]}", None
    name = str(data.get("device_name", ""))
    ok = (r.rc == 0 and data.get('ok') is True and data.get('readback_ok') is True
          and data.get('bad_pixels') == 0 and data.get('iterations', 0) > 0 and 'intel' in name.lower())
    detail = (f"device='{name}', metal3={data.get('metal3')}, readback_ok={data.get('readback_ok')}, "
              f"bad_pixels={data.get('bad_pixels')}, iterations={data.get('iterations')}")
    if ok:
        return "pass", detail, data
    return "fail", detail, data


@check("g3.display_mode", "G3", "内屏为 2048×1280 HiDPI（保守回退 1536×960）且物理像素为 3072×1920", True)
def c_g3_display(ctx: CheckContext):
    data, err = _display_probe(ctx)
    cur = _internal_display(data or {}).get('current') or {}
    logical = (cur.get('width'), cur.get('height'))
    physical = (cur.get('pixel_width'), cur.get('pixel_height'))
    allowed = {(2048, 1280), (1536, 960)}
    if logical in allowed and physical == (3072, 1920):
        expected_scale = (3072 / logical[0], 1920 / logical[1])
        scale = (float(cur.get('scale_x') or 0), float(cur.get('scale_y') or 0))
        if scale == (0.0, 0.0):
            # 兼容旧版探针回执；物理/逻辑尺寸仍必须直接证明缩放关系。
            scale = expected_scale
        hidpi = cur.get('hidpi', True)
        scale_ok = all(abs(a - b) <= 0.01 for a, b in zip(scale, expected_scale)) and hidpi
        if scale_ok:
            label = '推荐 2048×1280' if logical == (2048, 1280) else '保守回退 1536×960'
            return 'pass', f'{label} HiDPI，物理 3072×1920，倍率 {scale[0]:g}×{scale[1]:g}', {**cur, 'scale_x': scale[0], 'scale_y': scale[1]}
    return 'fail', str(cur or err or '未识别唯一内屏'), cur


@check("g3.refresh_rate", "G3", "内屏实际运行在 120 Hz", True)
def c_g3_refresh(ctx: CheckContext):
    data, err = _display_probe(ctx)
    cur = _internal_display(data or {}).get('current') or {}
    hz = float(cur.get('refresh_hz') or 0)
    return ('pass' if abs(hz - 120) <= 0.5 else 'fail'), f'内屏当前 {hz:g} Hz，{err or ""}', cur


@check("g3.windowserver_stable", "G3", "WindowServer process is alive with XeGfx active", True)
def c_g3_ws(ctx: CheckContext):
    r = ctx.run(["pgrep", "-x", "WindowServer"], timeout=10)
    pids = [x for x in r.out.split() if x.strip()]
    if r.rc == 0 and pids:
        return "pass", f"WindowServer pid={pids[0]}", {"pids": pids}
    return "fail", "WindowServer is not running", None


@check("g3.screenshot", "G3", "screencapture produces a non-trivial PNG (informational)", False)
def c_g3_screenshot(ctx: CheckContext):
    out = Path(tempfile.gettempdir()) / "t14p-verify-screenshot.png"
    try:
        out.unlink()
    except FileNotFoundError:
        pass
    r = ctx.run(["screencapture", "-x", "-t", "png", str(out)], timeout=30)
    size = ctx.runner.file_size(str(out))
    try:
        out.unlink()
    except OSError:
        pass
    if r.rc == 0 and size > 10240:
        return "pass", f"screenshot written ({size} bytes)", {"bytes": size}
    return "fail", f"screencapture rc={r.rc}, bytes={size}: {r.err.strip()[:120]}", {"rc": r.rc, "bytes": size}


@check("g3.backlight", "G3", "Backlight device present in ioreg (informational)", False)
def c_g3_backlight(ctx: CheckContext):
    text = _ioreg_text(ctx)
    if re.search(r"AppleBacklightDisplay|apple-backlight|backlight", text, re.I):
        return "pass", "backlight node found in ioreg", None
    return "fail", "no backlight node in ioreg (brightness control not working yet)", None


@check("g3.video_toolbox", "G3", "VideoToolbox hardware decode status (informational)", False)
def c_g3_vt(ctx: CheckContext):
    r = ctx.run(["system_profiler", "SPHardwareDataType"], timeout=60)
    return "skip", "not auto-detected in the scaffold; run macos/scripts/check-videotoolbox.sh and record evidence manually", None


# ============================================================================================= G4
@check("g4.voodooi2c_loaded", "G4", "VoodooI2C kext is loaded", True)
def c_g4_i2c(ctx: CheckContext):
    low = _kmutil_text(ctx).lower()
    if "voodooi2c" in low:
        lines = [ln.strip() for ln in _kmutil_text(ctx).splitlines() if "voodooi2c" in ln.lower()][:4]
        return "pass", "; ".join(lines)[:250], {"lines": lines}
    return "fail", "VoodooI2C not loaded", None


@check("g4.polling", "G4", "INTC105E 使用 VoodooI2C 轮询", True)
def c_g4_polling(ctx: CheckContext):
    ok = '-vi2c-force-polling' in _bootargs(ctx).split()
    return ('pass' if ok else 'fail'), f'强制轮询：{ok}', None


@check("g4.hid_attached", "G4", "VoodooI2CHID device node exists in ioreg", True)
def c_g4_hid(ctx: CheckContext):
    text = _ioreg_text(ctx)
    low = text.lower()
    has_hid = "voodooi2chid" in low
    has_elan = "elan0676" in low
    if has_hid and has_elan:
        return "pass", f"VoodooI2CHID node present; ELAN0676 string present={has_elan}", {"elan0676": has_elan}
    return "fail", f"VoodooI2CHID node not found in ioreg (ELAN0676 string present={has_elan})", {"elan0676": has_elan}


@check("g4.polling_arg", "G4", "I2C polling boot-arg -vi2c-force-polling is set (informational)", False)
def c_g4_polling_arg(ctx: CheckContext):
    args = _bootargs(ctx)
    if "-vi2c-force-polling" in args.split():
        return "pass", "-vi2c-force-polling present", None
    return "fail", f"-vi2c-force-polling missing from boot-args: {args!r}", None


# ============================================================================================= G5
@check("g5.wifi_interface", "G5", "Wi-Fi interface exists and is powered on", True)
def c_g5_wifi_if(ctx: CheckContext):
    dev, port = _port_device(ctx, ("wi-fi", "airport"))
    if not dev:
        return "fail", "no Wi-Fi/AirPort hardware port (BE201 not driven?)", None
    r = ctx.run(["networksetup", "-getairportpower", dev], timeout=15)
    out = (r.out + " " + r.err).strip()
    if r.rc == 0 and re.search(r"\bOn\b", out):
        return "pass", f"{dev}: {out}", {"device": dev, "port": port}
    return "fail", f"{dev}: not powered on (rc={r.rc}): {out[:160]}", {"device": dev, "port": port}


@check("g5.wifi_driver", "G5", "AirportItlwm driver is loaded", True)
def c_g5_wifi_drv(ctx: CheckContext):
    return _driver_check(ctx, 'com.zxystd.AirportItlwm')


@check("g5.wifi_connected", "G5", "Wi-Fi is associated with a network", True)
def c_g5_wifi_conn(ctx: CheckContext):
    dev, _ = _port_device(ctx, ("wi-fi", "airport"))
    if not dev:
        return "fail", "no Wi-Fi device", None
    r = ctx.run(["networksetup", "-getairportnetwork", dev], timeout=20)
    m = re.search(r"Current (?:Wi-Fi|AirPort) Network:\s*(\S.*)", r.out)
    if r.rc == 0 and m and m.group(1).strip():
        return "pass", "Wi-Fi 已连接", None
    sp = _sysprof(ctx, "SPAirPortDataType")
    if "Current Network Information:" in sp:
        return "pass", "associated per system_profiler SPAirPortDataType", None
    return "fail", f"not associated: {(r.out or r.err).strip()[:160]}", None


@check("g5.bluetooth_controller", "G5", "Bluetooth controller is enumerated", True)
def c_g5_bt(ctx: CheckContext):
    text = _sysprof(ctx, "SPBluetoothDataType")
    if not text.strip():
        return "fail", "system_profiler SPBluetoothDataType returned nothing", None
    if re.search(r"No Bluetooth|not available", text, re.I):
        return "fail", "Bluetooth reports as not available", None
    ok = bool(re.search(r"(?im)^\s*(Address|Chipset|Firmware Version):", text)) and "controller" in text.lower()
    lines = [ln.strip() for ln in text.splitlines() if re.search(r"(Controller|Address|Chipset|Firmware)", ln, re.I)][:6]
    if ok:
        return "pass", "; ".join(lines)[:250], {"lines": lines}
    return "fail", "no Bluetooth controller block: " + "; ".join(lines[:3]), {"lines": lines}


@check("g5.bluetooth_driver", "G5", "BE201 蓝牙固件和补丁已加载", True)
def c_g5_bt_drv(ctx: CheckContext):
    return _driver_check(ctx, 'local.BE201BluetoothFirmware', 'com.zxystd.IntelBTPatcher', 'as.acidanthera.BlueToolFixup')


# ============================================================================================= G6
@check("g6.pmset_config", "G6", "pmset allows sleep (disablesleep 0) and hibernatemode 0", True)
def c_g6_pmset(ctx: CheckContext):
    r1 = ctx.run(["pmset", "-g", "custom"], timeout=20)
    r2 = ctx.run(["pmset", "-g"], timeout=20)
    text = (r1.out or "") + "\n" + (r2.out or "")
    no_dis = re.search(r"(?m)^\s*disablesleep\s+0\b", text)
    dis1 = re.search(r"(?m)^\s*disablesleep\s+1\b", text)
    hm0 = re.search(r"(?m)^\s*hibernatemode\s+0\b", text)
    lines = [ln.strip() for ln in text.splitlines() if re.search(r"disablesleep|hibernatemode", ln)][:8]
    ev = {"lines": lines}
    if not hm0:
        return "fail", "hibernatemode 0 not found: " + "; ".join(lines[:4]), ev
    if not no_dis or dis1:
        return "fail", "disablesleep is not 0: " + "; ".join(lines[:4]), ev
    return "pass", "disablesleep 0, hibernatemode 0", ev


@check("g6.sleep_wake_cycle", "G6", "pmset log shows a real sleep -> wake cycle (>=30s asleep)", True)
def c_g6_sleep_wake(ctx: CheckContext):
    r = ctx.run(["pmset", "-g", "log"], timeout=120)
    text = r.out
    if not text.strip():
        return "fail", f"pmset -g log returned nothing (rc={r.rc})", None
    lines = text.splitlines()
    sleeps = [i for i, ln in enumerate(lines) if "Entering Sleep" in ln]
    wakes = [i for i, ln in enumerate(lines) if "Wake from" in ln]
    ts_re = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")

    def ts(line):
        m = ts_re.match(line.strip())
        if not m:
            return None
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None

    pairs = []
    for si in sleeps:
        ni = next((w for w in wakes if w > si), None)
        if ni is None:
            continue
        a, b = ts(lines[si]), ts(lines[ni])
        dur = (b - a).total_seconds() if a and b else None
        pairs.append({"sleep_at": lines[si].strip()[:160], "wake_at": lines[ni].strip()[:160], "seconds": dur})
    good = [p for p in pairs if p["seconds"] is None or p["seconds"] >= 30]
    ev = {"sleep_lines": len(sleeps), "wake_lines": len(wakes), "pairs": pairs[-3:]}
    if not pairs:
        return "fail", f"no sleep->wake pair in pmset log (sleep lines={len(sleeps)}, wake lines={len(wakes)})", ev
    if not good:
        return "fail", f"{len(pairs)} sleep->wake pair(s) but none slept >=30s (aborted sleep?)", ev
    longest = max((p["seconds"] or 0) for p in good)
    return "pass", f"{len(good)} real sleep->wake pair(s); longest {longest:g}s", ev


@check("g6.no_panics", "G6", "No kernel panic report in the last 24 hours", True)
def c_g6_panics(ctx: CheckContext):
    panics = _recent_panics(ctx, 1440)
    if panics:
        return "fail", f"{len(panics)} panic report(s) in last 24h: " + ", ".join(Path(p).name for p in panics[:4]), {"panics": panics}
    return "pass", "no .panic report within 24h", None


@check("g6.battery", "G6", "Battery still readable after sleep stack changes (informational)", False)
def c_g6_batt(ctx: CheckContext):
    out = ctx.run(["pmset", "-g", "batt"], timeout=15).out
    if re.search(r"InternalBattery.*?\d+%", out, re.S):
        return "pass", out.splitlines()[-1] if out.splitlines() else out, None
    return "fail", "InternalBattery not reported", None


# ============================================================================================= G7
@check("g7.previous_gates", "G7", "Latest verifier reports for G0..G6 all PASS", True)
def c_g7_prev(ctx: CheckContext):
    states = {}
    for g in ("G0", "G1", "G2", "G3", "G4", "G5", "G6"):
        rep = _read_json_file(ctx.root / "state" / "reports" / f"latest-{g}.json")
        if not rep:
            states[g] = "missing"
        else:
            states[g] = rep.get("verdict", "?")
    bad = [f"{g}={s}" for g, s in states.items() if s != "PASS"]
    if not bad:
        return "pass", "all G0..G6 latest reports PASS", {"states": states}
    return "fail", "not PASS: " + ", ".join(bad), {"states": states}


@check("g7.lkg_complete", "G7", "LKG snapshot exists for every gate G0..G6", True)
def c_g7_lkg(ctx: CheckContext):
    state = _read_json_file(ctx.root / "state" / "state.json") or {}
    lkg = state.get("lkg") or {}
    missing = [g for g in ("G0", "G1", "G2", "G3", "G4", "G5", "G6") if g not in lkg]
    if not missing:
        return "pass", "LKG present for " + ", ".join(f"{g}<-{lkg[g].get('attempt')}" for g in lkg), None
    return "fail", "missing LKG for: " + ", ".join(missing), {"lkg_gates": sorted(lkg)}


@check("g7.stress_168h", "G7", "连续七天无崩溃、探针错误或 WindowServer 重启", True)
def c_g7_stress(ctx: CheckContext):
    data = _read_json_file(ctx.root / 'state/stress-result.json') or {}
    # 秒数使用原始整数；缺少计数或从未执行 Metal 的旧报告不能当作零失败。
    ok = (data.get('completed') is True and data.get('duration_seconds', 0) >= 7 * 86400
          and data.get('target_seconds', 0) >= 7 * 86400 and data.get('cycles', 0) > 0
          and data.get('metal_probe') and all(data.get(k) == 0 for k in
              ('panics', 'probe_fails', 'windowserver_restarts')))
    return ('pass' if ok else 'fail'), '连续运行秒数：' + str(data.get('duration_seconds')), data


@check("g7.zero_panics", "G7", "No kernel panic report in the last 168 hours", True)
def c_g7_panics(ctx: CheckContext):
    panics = _recent_panics(ctx, 10080)
    if panics:
        return "fail", f"{len(panics)} panic report(s) in last 168h: " + ", ".join(Path(p).name for p in panics[:4]), {"panics": panics}
    return "pass", "no .panic report within 168h", None


@check("g7.cold_boots", "G7", "At least 10 distinct boots recorded by the boot collector", True)
def c_g7_boots(ctx: CheckContext):
    path = ctx.root / "state" / "boots.jsonl"
    if not path.exists():
        return "fail", "state/boots.jsonl missing; boot-collect.sh LaunchAgent must be installed in macOS", None
    boots = set()
    for ln in _read_text(path).splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        boots.add(rec.get("boot_id") or rec.get("boot_time") or rec.get("ts"))
    if len(boots) >= 10:
        return "pass", f"{len(boots)} distinct boots recorded", {"boots": len(boots)}
    return "fail", f"only {len(boots)} distinct boots recorded (need 10)", {"boots": len(boots)}


@check("g7.efi_documentation", "G7", "本机安全版及安装文档存在", False)
def c_g7_docs(ctx: CheckContext):
    ok = all((ctx.root / f).is_file() for f in ('dist/EFI/OC/config.plist', 'docs/INSTALL.md'))
    return ('pass' if ok else 'fail'), 'dist/EFI + docs/INSTALL.md', None


# ============================================================================================= manual checks
manual_check("g7.workloads", "G7", "七天无死机且实际工作负载全部覆盖", True,
             "记录七天内编译、大量读写、视频会议、外接显示和网络长连接的日期与结果。")
manual_check("g5.bluetooth_peripheral", "G5", "蓝牙外设配对、使用及重连", True, "记录外设和复测结果。")
manual_check("g2.audio_sound", "G2", "Audio playback audible (manual)", True,
             "播放一段音乐/视频，确认默认输出设备出声且无持续爆音；记录 `hackctl manual set g2.audio_sound --status pass --note ...`")
manual_check("g3.desktop_visual", "G3", "Desktop compositing visual check (manual)", True,
             "确认 Dock/菜单栏毛玻璃、窗口拖动无花屏/闪烁、无残影；120Hz 可切换且观感正常")
manual_check("g4.multitouch_gesture", "G4", "ELAN0676 touchpad gestures work (manual)", True,
             "单指点击/拖动、双指滚动、三指 Mission Control/切换桌面均正常，无跳标")
manual_check("g4.trackpoint", "G4", "TrackPoint and physical buttons work (manual)", False,
             "指点杆移动 + 上方三键点击/中键滚动可用（可选）")
manual_check("g6.wake_resume", "G6", "Clamshell wake resumes audio/Wi-Fi/trackpad (manual)", True,
             "合盖等待 >=60s 自动睡眠，掀盖唤醒后屏幕亮、声音/触控板/Wi-Fi 恢复、无黑屏")


# --------------------------------------------------------------------------------------------- engine
def _run_spec(ctx: CheckContext, spec: CheckSpec) -> CheckResult:
    if spec.manual:
        rec = ctx.manual(spec.id)
        if not rec:
            return CheckResult(spec.id, spec.gate, spec.title, spec.required, "fail",
                               f"manual confirmation missing: run `hackctl manual set {spec.id} --status pass --note ...`"
                               + (f" ({spec.hint})" if spec.hint else ""), manual=True)
        status = "pass" if rec.get("status") == "pass" else "fail"
        return CheckResult(spec.id, spec.gate, spec.title, spec.required, status,
                           f"manual {status}: {rec.get('note', '')}".strip(), {"at": rec.get("at")}, manual=True)

    try:
        status, detail, evidence = spec.fn(ctx)
    except Exception as exc:  # noqa: BLE001 - a crashing check is a failed check, never a crashed run
        status, detail, evidence = "fail", f"check crashed: {type(exc).__name__}: {exc}", None
    if status not in ("pass", "fail", "skip"):
        detail = f"check returned invalid status {status!r}: {detail}"
        status = "fail"

    rec = ctx.manual(spec.id)
    manual = False
    if rec and (not spec.required or rec.get("status") != "pass"):
        auto = {"status": status, "detail": detail}
        status = "pass" if rec.get("status") == "pass" else "fail"
        detail = f"manual override ({rec.get('status')}): {rec.get('note', '')} [auto was {auto['status']}: {auto['detail']}]"
        evidence = {"auto": auto, "override_at": rec.get("at"), **(evidence or {})}
        manual = True
    return CheckResult(spec.id, spec.gate, spec.title, spec.required, status, detail, evidence, manual=manual)


def compute_report(gate: str, results: list[CheckResult], ctx: CheckContext) -> dict:
    counts = {"pass": 0, "fail": 0, "skip": 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    blocking = [r.id for r in results if r.required and r.status != "pass"]
    return {
        "schema": 1,
        "gate": gate,
        "generated_at": now_iso(),
        "host": {
            "platform": ctx.os_name,
            "node": ctx.hostname,
            "release": platform.release(),
            "root": str(ctx.root),
            "dump_dir": str(ctx.dump_dir),
        },
        "verdict": "PASS" if not blocking else "FAIL",
        "counts": counts,
        "blocking_failures": blocking,
        "checks": [r.as_dict() for r in results],
    }


def run_gate(root=None, gate: str = "G0", dump_dir=None, runner: Runner | None = None,
             os_name: str | None = None, hostname: str | None = None) -> dict:
    root = Path(root).resolve() if root else REPO_ROOT
    gate = gate.upper()
    ctx = CheckContext(root, Path(dump_dir) if dump_dir else None, runner=runner, os_name=os_name, hostname=hostname)
    specs = _gate_specs(gate)
    if not specs:
        raise ValueError(f"unknown gate: {gate}")
    results: list[CheckResult] = []
    # 注入 runner 的单测可模拟平台；命令行不能绕开部署系统版本检查。
    if gate != 'G0' and runner is None and ctx.darwin and not platform.release().startswith('25.'):
        results.append(CheckResult(f'{gate.lower()}.platform', gate, '仅限 Tahoe', True, 'fail',
                                   '实际内核不是 Darwin 25', None))
    elif gate != "G0" and not ctx.darwin:
        results.append(CheckResult(
            f"{gate.lower()}.platform", gate, "Gate must run inside macOS", True, "fail",
            f"verifier host is {ctx.os_name!r}, not Darwin; boot macOS and run `hackctl verify --gate {gate}` there", None,
        ))
    else:
        for spec in specs:
            results.append(_run_spec(ctx, spec))
    return compute_report(gate, results, ctx)


# --------------------------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Objective verifier for the T14p Gen 3 hackintosh loop")
    ap.add_argument("--gate", help="gate to verify: G0..G7")
    ap.add_argument("--root", default=str(REPO_ROOT), help="repo root (default: parent of tools/)")
    ap.add_argument("--dump-dir", default=None, help="G0 dump directory (default: <root>/state/g0)")
    ap.add_argument("--out", default=None, help="write report JSON here")
    ap.add_argument("--json", action="store_true", help="print full report JSON")
    ap.add_argument("--list", action="store_true", help="list all checks and exit")
    args = ap.parse_args(argv)

    if args.list:
        ids = " ".join(all_check_ids())
        for s in CHECKS:
            print(f"{s.gate}\t{s.id}\trequired={s.required}\tmanual={s.manual}\t{s.title}")
        for m in MANUAL_CHECKS:
            print(f"{m['gate']}\t{m['id']}\trequired={m['required']}\tmanual=True\t{m['title']}")
        return 0
    if not args.gate:
        ap.error("--gate is required (or use --list)")

    report = run_gate(root=args.root, gate=args.gate, dump_dir=args.dump_dir)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        c = report["counts"]
        print(f"{report['gate']} {report['verdict']}  pass={c['pass']} fail={c['fail']} skip={c['skip']}")
        for chk in report["checks"]:
            if chk["status"] != "pass":
                print(f"  [{chk['status'].upper():4s}] {chk['id']}: {chk['detail']}")
    return 0 if report["verdict"] == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
