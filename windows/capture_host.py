"""仅从 Windows 宿主获取 21RU 的原始数据，不查询 WSL 的虚拟 PCI、USB 或 CPU。"""
import ctypes as ct
import json
import os
import platform
from pathlib import Path
import struct
import subprocess
import tempfile
try:
    import winreg
except ImportError:  # Linux/macOS 只允许导入模块做离线测试，真实采集必须在 Windows 执行。
    winreg = None

HERE = Path(__file__).resolve().parent
KERNEL = ct.WinDLL('kernel32', use_last_error=True) if os.name == 'nt' else None
if KERNEL is not None:
    KERNEL.CreateFileW.restype = ct.c_void_p


def cpu_records():
    # 复用 Windows 自带的 C# 编译器和已安装的 .NET 8，不下载 SDK、不留探针二进制。
    base = Path(os.environ['ProgramFiles']) / 'dotnet'
    core = max((base / 'shared/Microsoft.NETCore.App').glob('8.0.*'),
               key=lambda p: int(p.name.split('.')[-1]), default=None)
    if core is None:
        raise RuntimeError('Windows 需要 x64 .NET 8 Runtime')
    compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    with tempfile.TemporaryDirectory() as tmp:
        dll = Path(tmp) / 'CpuTopology.dll'
        refs = ['System.Private.CoreLib', 'System.Console', 'System.Runtime', 'System.Runtime.Intrinsics']
        subprocess.run([compiler, '/nologo', '/noconfig', '/nostdlib+', '/target:exe', '/platform:x64',
                        '/out:' + str(dll), *['/reference:' + str(core / (r + '.dll')) for r in refs],
                        HERE / 'CpuTopology.cs'], cwd=tmp, check=True)
        options = {'tfm': 'net8.0', 'framework': {'name': 'Microsoft.NETCore.App', 'version': '8.0.0'}}
        dll.with_suffix('.runtimeconfig.json').write_text(json.dumps({'runtimeOptions': options}))
        text = subprocess.check_output([base / 'dotnet.exe', dll], cwd=tmp, text=True)
        return [list(map(int, row.split())) for row in text.splitlines()]


def firmware(signature):
    api = KERNEL.GetSystemFirmwareTable
    args = (int.from_bytes(b'ACPI', 'big'), int.from_bytes(signature.encode(), 'little'))
    size = api(*args, None, 0)
    if size < 36:
        raise RuntimeError('找不到固件表 ' + signature)
    buf = ct.create_string_buffer(size)
    if api(*args, buf, size) != size or sum(buf.raw) % 256 or buf.raw[:4] != signature.encode():
        raise ValueError('固件读取或校验失败 ' + signature)
    return buf.raw


def hub_protocols(instance):
    # 使用当前 PnP 实例构造设备接口，不能按注册表枚举顺序猜测 XHCI 和 TXHC。
    path = '\\\\?\\' + instance.replace('\\', '#') + '#{f18a0e88-c30c-11d0-8815-00a0c906bed8}'
    handle = ct.c_void_p(KERNEL.CreateFileW(path, 0, 3, None, 3, 0, None))
    if handle.value == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())

    def query(code, data, size):
        buf = ct.create_string_buffer(data, size)
        count = ct.c_ulong()
        if not KERNEL.DeviceIoControl(handle, code, buf, size, buf, size, ct.byref(count), None):
            raise ct.WinError(ct.get_last_error())
        return buf.raw[:count.value]

    try:
        # IOCTL_USB_GET_NODE_INFORMATION / GET_NODE_CONNECTION_INFORMATION_EX_V2。
        # SupportedUsbProtocols 是端口能力，不是当前插入设备的协商速率。
        ports = query(0x220408, b'', 1024)[6]
        return [struct.unpack('<IIII', query(0x22045C, struct.pack('<IIII', n, 16, 4, 0), 16))[2]
                for n in range(1, ports + 1)]
    finally:
        KERNEL.CloseHandle(handle)


def _device_rows():
    """用 Windows 自带 pnputil 读取设备 ID；不调用 PowerShell 或 WMI 脚本。"""
    try:
        text = subprocess.check_output(['pnputil.exe', '/enum-devices', '/connected', '/deviceids'], text=True, errors='replace', timeout=90)
    except (OSError, subprocess.CalledProcessError):
        return []
    rows = []
    current = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('Instance ID:'):
            if current: rows.append(current)
            instance = line.split(':', 1)[1].strip()
            parts = instance.split('\\')
            current = {'bus': parts[0], 'id': parts[1] if len(parts) > 1 else '', 'class': '', 'name': '', 'status': 'Present', 'instance': instance}
        elif current and line.startswith('Device Description:'):
            current['name'] = line.split(':', 1)[1].strip()
    if current: rows.append(current)
    wanted = ('PCI\\', 'USB\\', 'ACPI\\', 'INTELAUDIO\\', 'DISPLAY\\')
    return [row for row in rows if any(str(row.get('instance', '')).startswith(prefix) for prefix in wanted)]


def _host_info():
    """从注册表和标准库取得最少宿主信息，无法取得的字段留空并由 G0 报告。"""
    model = bios = ''
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\\CurrentControlSet\\Control\\SystemInformation') as key:
            model = str(winreg.QueryValueEx(key, 'SystemProductName')[0])
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\\DESCRIPTION\\System\\BIOS') as key:
            bios = str(winreg.QueryValueEx(key, 'BIOSVersion')[0])
    except OSError:
        pass
    return {'model': model, 'bios': bios, 'cpu': platform.processor(), 'devices': _device_rows()}


def capture(dest):
    # 不保存 MAC、磁盘序列号、USB 实例尾缀或 SMBIOS 身份；所有采集均为 Python 原生实现。
    host = _host_info()
    host['source'] = 'windows-21ru-v1'
    host['cpuid'] = cpu_records()
    (dest / 'acpi').mkdir()
    (dest / 'edid').mkdir()
    for name in ['DSDT', 'APIC', 'MCFG', 'ECDT', 'DMAR', 'FACP', 'HPET', 'LPIT', 'NHLT']:
        (dest / 'acpi' / (name + '.aml')).write_bytes(firmware(name))
    for row in host['devices']:
        instance = row.get('instance')
        if row['id'] == 'ROOT_HUB30' and instance:
            row['protocols'] = hub_protocols(instance)
        if row['id'] == 'LEN41E2' and instance:
            key = 'SYSTEM\\CurrentControlSet\\Enum\\' + instance + '\\Device Parameters'
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as reg:
                    panel = winreg.QueryValueEx(reg, 'EDID')[0]
                (dest / 'edid/LEN41E2.bin').write_bytes(panel)
            except OSError:
                pass
        row.pop('instance', None)
    (dest / 'windows-host.json').write_text(json.dumps(host, ensure_ascii=False, indent=2), encoding='utf-8')
