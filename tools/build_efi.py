#!/usr/bin/env python3
"""Build the ThinkPad T14p Gen 3 (21RU) OpenCore EFI for macOS Tahoe from pinned upstream releases.

    python3 tools/build_efi.py                         # 优先读取仓库的实机固件，不生成序列号
    python3 tools/build_efi.py --acpi t14p-dump/acpi   # T14p 实测固件：转换 MADT，并核对 DSDT 补丁能否命中
    python3 tools/build_efi.py --smbios                # also generate a private SMBIOS identity

    python3 tools/build_efi.py --features mic          # 在唯一的 dist/EFI 中启用可选功能（见 FEATURES）

构建输出始终只有 dist/EFI。每次优化前先备份上一份 EFI，失败时从 E:\\EFI_Backups 回滚；不再发布多份并行 EFI。仅将通过预检的本机部署包和对应身份同步到 deploy/21RU/，不提交整个缓存。
"""
import argparse, concurrent.futures, copy, hashlib, io, json, os, platform, plistlib, secrets, shutil, subprocess, sys, urllib.request, uuid, zipfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

import dsdt_patches
import madt
import usbmap_macos

ROOT = Path(__file__).resolve().parent.parent
CACHE, DIST = ROOT / '.cache', ROOT / 'dist'
SOURCES = json.loads((ROOT / 'tools/sources.json').read_text(encoding='utf-8'))
MODEL = 'MacBookPro16,2'
USBMAP = ROOT / 't14p-dump/usbmap.plist'   # 在 T14p 上实测生成，没有这个文件时只能用通用端口表
# 显卡加速版（--graphics）额外使用的参数，取自 ThinkBook 14 G7+（同为 225H + 8086:7D51 + 3072x1920）在 26.7.3 上的可用配置。
# 代价：XeGfx 是未经 Apple 签名的驱动，csr-active-config 0x0A43 放宽 SIP，amfi_get_out_of_my_way 关闭代码签名强制检查，
# 系统防护会明显变弱。因此默认构建不启用，只有系统里已经装好 XeGfx 组件时才使用这一版。
# SETUP_ARGS 单独列出：安装用的过渡版只放宽防护、不启用 XeGfx，这样组件装好之前仍有普通画面。
SETUP_ARGS = ' amfi_get_out_of_my_way=0x1 ipc_control_port_options=0'
GRAPHICS_ARGS = SETUP_ARGS + ' xegfx.irqoff_check=0 -xedisp=1 xegfx.nvram_trace=0'
GRAPHICS_CSR = bytes.fromhex('430a0000')
APPLE = '7C436110-AB2A-4BBB-A880-FE41995C9F82'
# alcid=18：ALC257 的声卡布局，同为 225H + ALC257 的 ThinkBook 14 G7+ 在 26.7.3 上用它配合 SimpleHDA 正常发声。
# msgbuf=1048576：把内核日志缓冲区加大到 1 MB，启动早期的信息不会在收集前被覆盖。
# be201_awdl_*=0：不需要隔空类功能，关闭 AWDL，避免无线网卡周期性切换信道造成延迟抖动。
# -vi2c-force-polling：VoodooGPIO 不支持 Arrow Lake 的 GPIO 控制器（INTC105E），触控板只能轮询。
BOOT_ARGS = '-v keepsyms=1 debug=0x100 revpatch=sbvmm,cpuname revcpu=1 -vi2c-force-polling alcid=18 msgbuf=1048576 be201_awdl_vif=0 be201_awdl_auto=0'

# 本项目只面向 macOS Tahoe（Darwin 25），不再携带 Sequoia 驱动，见 AGENTS.md 的“目标系统”。
TAHOE = ('25.0.0', '25.99.99')
BE201 = 'BE201-Tahoe-Drivers-20261116/'

# source, path inside the archive, name in EFI/OC/Kexts, enabled, MinKernel, MaxKernel
KEXTS = [
    ('Lilu', 'Lilu.kext', None, True, '', ''),
    ('VirtualSMC', 'Kexts/VirtualSMC.kext', None, True, '', ''),
    # SMCProcessor 只提供 CPU 传感器。25G450 单核虚拟测试的一次崩溃栈经过该插件，
    # 尚不能确定实机是否受影响，首次安装避免额外的 MSR 轮询，进桌面后独立验证。
    ('VirtualSMC', 'Kexts/SMCProcessor.kext', None, False, *TAHOE),
    ('VirtualSMC', 'Kexts/SMCBatteryManager.kext', None, True, '', ''),
    ('ECEnabler', 'ECEnabler.kext', None, True, '', ''),
    ('RestrictEvents', 'RestrictEvents.kext', None, True, '', ''),
    ('CpuTscSync', 'CpuTscSync.kext', None, True, '', ''),
    ('UEFIGraphicsFB', 'UEFIGraphicsFB.kext', None, True, '', ''),
    ('BrightnessKeys', 'BrightnessKeys.kext', None, True, '', ''),
    ('YogaSMC', 'YogaSMC.kext', None, False, '', ''),
    ('VoodooPS2', 'VoodooPS2Controller.kext', None, True, '', ''),
    ('VoodooI2C', 'VoodooI2C.kext', None, True, '', ''),
    ('VoodooI2C', 'VoodooI2CHID.kext', None, True, '', ''),
    ('USBToolBox', 'USBToolBox.kext', None, True, '', ''),
    ('USBToolBox', 'UTBDefault.kext', None, True, '', ''),
    # 上游源码 3.1.0 自行编译：发行版 3.0.1 不认识本机的 8086:57A1，见 tools/build_mausi.sh。
    ('IntelMausiEthernet', 'IntelMausiEthernet.kext', None, True, '', ''),
    # Tahoe 移除了 AppleHDA，由 SimpleHDA 恢复；它的控制器表已包含本机的 8086:7728。
    ('SimpleHDA', 'SimpleHDA-Tahoe-v1.0.3-RELEASE/SimpleHDA.kext', None, True, *TAHOE),
    # BE201 专用驱动组（Wi-Fi 8086:7740 + 蓝牙 8087:0037）。四个必须成套使用，顺序按作者说明，
    # 且不能再加载通用的 IntelBluetoothFirmware / BlueToolFixup，否则会重名或抢同一个设备。
    ('BE201-Tahoe', BE201 + 'IntelBTPatcher-Tahoe.kext', 'IntelBTPatcher.kext', True, *TAHOE),
    ('BE201-Tahoe', BE201 + 'BE201BluetoothFirmware-Tahoe.kext', 'BE201BluetoothFirmware.kext', True, *TAHOE),
    ('BE201-Tahoe', BE201 + 'BlueToolFixup-Tahoe.kext', 'BlueToolFixup.kext', True, *TAHOE),
    ('BE201-Tahoe', BE201 + 'AirportItlwm-Tahoe.kext', 'AirportItlwm.kext', True, *TAHOE),
    # 以下是自行编译的可选驱动，默认关闭，由 --features 逐项启用，见 FEATURES。
    ('ArlDmic', 'ArlDmic.kext', None, False, *TAHOE),
    ('T14p-kexts', 'ThinkBookHWPFix.kext', None, False, *TAHOE),
    ('T14p-kexts', 'S0ixStandby.kext', None, False, *TAHOE),
    ('T14p-kexts', 'DeepIdleInputWake.kext', None, False, *TAHOE),
    ('T14p-kexts', 'T14pNPU.kext', None, False, *TAHOE),
]
# 可选功能：名称 ->（要启用的驱动，附加启动参数）。启用后直接更新唯一的 dist/EFI；
# 执行前必须先保存 E:\\EFI_Backups 快照，出问题时从 Windows 恢复上一份 EFI。
FEATURES = {
    'sensors': (['SMCProcessor.kext'], ''),  # CPU 传感器读数，独立于电池和 HWP 倍频控制
    'mic': (['ArlDmic.kext'], ''),            # 内置麦克风；系统里还要运行 tools/mic_macos.sh
    'hwp': (['ThinkBookHWPFix.kext'], ''),    # 解除 CPU 大核约 3.2 GHz 的限制
    # 睡眠：-s0ixd3 让没有驱动的设备断电；-s0ixnogpureset 由 XeGfx 自己恢复核显；-s0ixwifipm 让无线网卡睡眠；
    # 前三个与 ThinkBook 14 G7+ 相同。-s0ixpwrbtnwake 用于电源键唤醒，在 ThinkPad L13 Yoga Gen 4 上需要它。
    'sleep': (['S0ixStandby.kext', 'DeepIdleInputWake.kext'], ' -s0ixd3 -s0ixnogpureset -s0ixwifipm -s0ixpwrbtnwake'),
    'npu': (['T14pNPU.kext'], ''),            # 只读探测 NPU 寄存器，用于后续移植，不提供 AI 加速
    'usbmap': (['T14pUSBMap.kext'], ''),      # 用实测端口表代替通用的 UTBDefault
}
SLEEP_ACPI = 'SSDT-SLEEP-T14P.aml'
# Nested bundles to load, in order, before (-) or after (+) their parent.
PLUGINS = {
    'VoodooPS2Controller.kext': ('+', ['VoodooInput', 'VoodooPS2Keyboard', 'VoodooPS2Mouse']),
    'VoodooI2C.kext': ('-', ['VoodooGPIO', 'VoodooI2CServices']),
}
# OpenCanopy 是 OpenCore 的图形启动界面，图标和字体来自 OcBinaryData；资源缺失时 OpenCore 会自动退回文字菜单。
DRIVERS = ['OpenRuntime.efi', 'OpenHfsPlus.efi', 'OpenCanopy.efi', 'ResetNvramEntry.efi', 'ToggleSipEntry.efi', 'LegionCbmrFix.efi']
# SSDT-USBX-T14P 是本仓库 acpi/ 里自己写的表：固件已有名为 EC 的控制器，不能再用会重复创建 EC 的通用表。
ACPI = ['SSDT-PLUG-ALT.aml', 'SSDT-USBX-T14P.aml', 'SSDT-RTCAWAC.aml', 'SSDT-PNLF.aml']


def fetch(name):
    src = SOURCES[name]
    if 'path' in src:  # 随仓库提供的自编译成品，同样核对哈希
        data = (ROOT / src['path']).read_bytes()
        if hashlib.sha256(data).hexdigest() != src['sha256']:
            sys.exit('%s: %s does not match its pinned SHA-256' % (name, src['path']))
        return data
    path = CACHE / (name + ('' if name.endswith('.aml') else '.zip'))
    if not path.exists():
        print('download', name)
        CACHE.mkdir(exist_ok=True)
        with urllib.request.urlopen(src['url'], timeout=90) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != src['sha256']:
            sys.exit('%s: SHA-256 mismatch, refusing to use it' % name)
        path.write_bytes(data)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != src['sha256']:
        sys.exit('%s: cached file does not match its pinned SHA-256; delete %s' % (name, path))
    return data


def install_resources(dest):
    """下载图形界面资源到 EFI/OC/Resources。

    只取 GoldenGate 主题、标签和字体，不下载整个 65 MB 的仓库；每个文件都按 ocbinarydata.json 核对 SHA-256。
    """
    pin = json.loads((ROOT / 'tools/ocbinarydata.json').read_text(encoding='utf-8'))
    base = pin['repository'].replace('github.com', 'raw.githubusercontent.com') + '/' + pin['revision'] + '/'

    def get(item):
        name, sha = item
        cached = CACHE / 'ocbinarydata' / name
        if not cached.is_file() or hashlib.sha256(cached.read_bytes()).hexdigest() != sha:
            with urllib.request.urlopen(base + name, timeout=60) as r:
                data = r.read()
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError('%s: SHA-256 mismatch' % name)
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cached, target)

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(get, pin['files'].items()))
    # Audio 目录只用于启动语音，本配置不启用；保留空目录，避免 OpenCore 报告资源不完整。
    (dest / 'Resources/Audio').mkdir(parents=True, exist_ok=True)


def extract(data, prefix, dest):
    """Copy one file or directory out of a zip."""
    found = False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir() or not (info.filename == prefix or info.filename.startswith(prefix + '/')):
                continue
            rel = info.filename[len(prefix):].lstrip('/')
            target = dest / rel if rel else dest
            if dest.resolve() not in (target.resolve(), *target.resolve().parents):
                sys.exit('unsafe path in archive: ' + info.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
            found = True
    if not found:
        sys.exit('%s not found in archive' % prefix)


def i2c_matcher(dest):
    """Codeless kext: VoodooI2C 2.9.1 does not list the Arrow Lake-H I2C controllers (8086:7778-777B)."""
    (dest / 'Contents').mkdir(parents=True)
    plist = {
        'CFBundleIdentifier': 'io.github.t14p.I2CArrowLakeH', 'CFBundleName': 'T14pI2CArrowLakeH',
        'CFBundleInfoDictionaryVersion': '6.0', 'CFBundlePackageType': 'KEXT', 'CFBundleSignature': '????',
        'CFBundleShortVersionString': '1.0.0', 'CFBundleVersion': '1.0.0', 'OSBundleRequired': 'Root',
        'OSBundleLibraries': {'com.alexandred.VoodooI2C': '2.0', 'com.apple.kpi.iokit': '14'},
        'IOKitPersonalities': {'ArrowLakeH': {
            'CFBundleIdentifier': 'com.alexandred.VoodooI2C', 'IOClass': 'VoodooI2CPCILakeController',
            'IOPCIMatch': '0x77788086&0xFFFCFFFF', 'IOProviderClass': 'IOPCIDevice', 'IOProbeScore': 9999,
            'I2CClkRate': 133000000, 'I2CSclFallingTimeNs': 208, 'I2CSdaFallingTimeNs': 171, 'I2CSdaHoldTimeNs': 42}}}
    (dest / 'Contents/Info.plist').write_bytes(plistlib.dumps(plist))


def exclude_usb4_nhi(kexts):
    """收紧 UTBDefault 的 PCI 类匹配，避免把 USB4 主机路由器当成 USB 控制器。

    原规则 0x0c030000&0xffff0000 会命中类代码 0c0340 的 USB4 NHI（T14p 有两个，00:0D.2 和 00:0D.3）。
    改为只匹配 UHCI / OHCI / EHCI / xHCI；做法来自 Gsheep0729 的 255H 仓库，已在同平台确认误绑消失。
    """
    path = kexts / 'UTBDefault.kext/Contents/Info.plist'
    info = plistlib.loads(path.read_bytes())
    for personality in info['IOKitPersonalities'].values():
        if personality.get('IOPCIClassMatch') != '0x0c030000&0xffff0000':
            sys.exit('UTBDefault: unexpected IOPCIClassMatch, review exclude_usb4_nhi()')
        personality['IOPCIClassMatch'] = ' '.join('0x0c03%s000&0xffffff00' % n for n in '0123')
    path.write_bytes(plistlib.dumps(info))


def usb_map(dest):
    """用 tools/usbmap_macos.py 在 T14p 上生成的端口表做成无代码驱动，供 USBToolBox 使用。"""
    table = plistlib.loads(USBMAP.read_bytes())
    usbmap_macos.validate(table)
    (dest / 'Contents').mkdir(parents=True)
    plist = {
        'CFBundleIdentifier': 'io.github.t14p.USBMap', 'CFBundleName': 'T14pUSBMap',
        'CFBundleInfoDictionaryVersion': '6.0', 'CFBundlePackageType': 'KEXT', 'CFBundleSignature': '????',
        'CFBundleShortVersionString': '1.0.0', 'CFBundleVersion': '1.0.0', 'OSBundleRequired': 'Root',
        'OSBundleLibraries': {'com.dhinakg.USBToolBox.kext': '1.0.0'},
        'IOKitPersonalities': table}
    (dest / 'Contents/Info.plist').write_bytes(plistlib.dumps(plist))


def kext_entry(kexts, rel, enabled, lo, hi):
    info = plistlib.loads((kexts / rel / 'Contents/Info.plist').read_bytes())
    exe = info.get('CFBundleExecutable')
    exe_path = 'Contents/MacOS/' + exe if exe else ''
    if exe and not (kexts / rel / exe_path).is_file():
        sys.exit('%s: executable is missing' % rel)
    return {'Arch': 'x86_64', 'BundlePath': rel, 'Comment': '', 'Enabled': enabled, 'ExecutablePath': exe_path,
            'MaxKernel': hi, 'MinKernel': lo, 'PlistPath': 'Contents/Info.plist'}


def install_kexts(kexts, features):
    add = []
    for source, inner, name, enabled, lo, hi in KEXTS:
        name = name or Path(inner).name
        extract(fetch(source), inner, kexts / name)
        where, plugins = PLUGINS.get(name, ('+', []))
        nested = [kext_entry(kexts, '%s/Contents/PlugIns/%s.kext' % (name, p), enabled, lo, hi) for p in plugins]
        main = [kext_entry(kexts, name, enabled, lo, hi)]
        add += nested + main if where == '-' else main + nested
        if name == 'UTBDefault.kext':
            exclude_usb4_nhi(kexts)
            # 定制表损坏时，仅阻止该项实验，安全版始终可以独立重建。
            if 'usbmap' in features:
                usb_map(kexts / 'T14pUSBMap.kext')
                add.append(kext_entry(kexts, 'T14pUSBMap.kext', False, *TAHOE))
        if name == 'VoodooI2C.kext':
            i2c_matcher(kexts / 'T14pI2CArrowLakeH.kext')
            add.append(kext_entry(kexts, 'T14pI2CArrowLakeH.kext', enabled, lo, hi))
    return add


def find_madt(folder):
    for name in ('apic.dat', 'APIC.dat', 'apic.bin', 'APIC.aml'):
        if (folder / name).is_file():
            return (folder / name).read_bytes()
    sys.exit('no apic.dat in %s' % folder)


def configure(sample, kext_add, madt_table, identity, mode='safe', features=()):
    c = plistlib.loads(sample)
    for key in [k for k in c if k.startswith('#')]:
        del c[key]
    names = (['APIC-T14P.aml'] if madt_table else []) + ACPI
    c['ACPI']['Add'] = [{'Comment': '', 'Enabled': True, 'Path': n} for n in names]
    # 睡眠表与 GPRW 改名补丁必须同时启用或同时关闭。
    c['ACPI']['Add'].append({'Comment': '', 'Enabled': 'sleep' in features, 'Path': SLEEP_ACPI})
    drop = {'All': True, 'Enabled': True, 'OemTableId': b'\0' * 8, 'TableLength': 0}
    c['ACPI']['Delete'] = [dict(drop, Comment='Drop VT-d DMAR', TableSignature=b'DMAR')]
    if madt_table:
        c['ACPI']['Delete'].append(dict(drop, Comment='Drop x2APIC-only MADT, replaced by APIC-T14P', TableSignature=b'APIC'))
    c['ACPI']['Patch'] = dsdt_patches.opencore('sleep' in features)
    c['ACPI']['Quirks']['ResetLogoStatus'] = True

    c['Booter']['MmioWhitelist'] = []
    c['Booter']['Patch'] = []
    c['Booter']['Quirks'].update(
        AvoidRuntimeDefrag=True, DevirtualiseMmio=False, EnableSafeModeSlide=True, EnableWriteUnprotector=False,
        ProtectUefiServices=True, ProvideCustomSlide=True, RebuildAppleMemoryMap=True, ResizeAppleGpuBars=-1,
        SetupVirtualMap=True, SyncRuntimePermissions=True)
    c['DeviceProperties'] = {'Add': {}, 'Delete': {}}

    k = c['Kernel']
    k['Add'], k['Block'], k['Force'], k['Patch'] = copy.deepcopy(kext_add), [], [], []
    # Ice Lake (MacBookPro16,2) CPUID: macOS has no Arrow Lake power-management tables.
    k['Emulate'].update(Cpuid1Data=bytes.fromhex('e5060700' + '00' * 12), Cpuid1Mask=bytes.fromhex('ffffffff' + '00' * 12),
                        DummyPowerManagement=False, MinKernel='', MaxKernel='')
    k['Quirks'].update(
        AppleXcpmCfgLock=True, CustomSMBIOSGuid=True, DisableIoMapper=True, DisableIoMapperMapping=True,
        DisableLinkeditJettison=True, PanicNoKextDump=True, PowerTimeoutKernelPanic=True, ProvideCurrentCpuInfo=True,
        XhciPortLimit=False)

    m = c['Misc']
    m['BlessOverride'], m['Entries'], m['Tools'] = [], [], [
        {'Arguments': '', 'Auxiliary': True, 'Comment': '', 'Enabled': True, 'Flavour': 'OpenShell:UEFIShell:Shell',
         'FullNvramAccess': False, 'Name': 'OpenShell', 'Path': 'OpenShell.efi', 'RealPath': False, 'TextMode': False}]
    # 首装盘和 Windows 可能同时存在。安全版直接显示恢复镜像，等待用户选定安装阶段，
    # 避免倒计时后误进 Windows。已安装系统的过渡、加速版继续使用原有菜单行为。
    m['Boot'].update(HibernateMode='None', PickerMode='External', PickerVariant='Acidanthera\\GoldenGate', PickerAttributes=17,
                     PollAppleHotKeys=True, ShowPicker=True, Timeout=0 if mode == 'safe' else 10,
                     HideAuxiliary=mode != 'safe')
    # PickerAttributes 17 = 1（使用卷自带图标）+ 16（允许鼠标指针）。
    # 日志：Target 67 = 1（启用）+ 2（屏幕）+ 64（写入 EFI 分区根目录的 opencore-日期.txt）。
    # DisplayLevel 0x80000042 = 错误 + 警告 + 一般信息；更细的级别会明显拖慢启动。
    # ApplePanic 把内核崩溃写成 panic-日期.txt；SysReport 将固件信息写到启动分区根目录的 SysReport。
    m['Debug'].update(AppleDebug=True, ApplePanic=True, DisableWatchDog=True, DisplayLevel=0x80000042,
                      SysReport=True, Target=67)
    m['Security'].update(AllowSetDefault=True, BlacklistAppleUpdate=True, DmgLoading='Signed', ExposeSensitiveData=6,
                         ScanPolicy=0, SecureBootModel='Disabled', Vault='Optional')

    nv = c['NVRAM']
    # 两个 bluetooth* 变量让 bluetoothd 接受非苹果蓝牙控制器，BE201 驱动作者在 Tahoe 上同样需要它们。
    nv['Add'][APPLE].update({
        'boot-args': BOOT_ARGS, 'csr-active-config': bytes(4), 'prev-lang:kbd': b'zh-Hans:252',
        'bluetoothExternalDongleFailed': bytes(1), 'bluetoothInternalControllerInfo': bytes(14)})
    # mode：safe = 安全版；setup = 安装或卸载加速组件时用的过渡版；graphics = 加速版。
    if mode != 'safe':
        nv['Add'][APPLE]['boot-args'] += GRAPHICS_ARGS if mode == 'graphics' else SETUP_ARGS
        nv['Add'][APPLE]['csr-active-config'] = GRAPHICS_CSR
    if mode == 'graphics':
        nv['Add'][APPLE]['xegfx-disp-bootarm'] = bytes(4)
        # XeGfx 自己接管屏幕；无加速的 UEFIGraphicsFB 必须让位，否则两者会抢同一个显示输出。
        for entry in k['Add']:
            if entry['BundlePath'] == 'UEFIGraphicsFB.kext':
                entry['Enabled'] = False
    for name in features:
        wanted, args = FEATURES[name]
        nv['Add'][APPLE]['boot-args'] += args
        for entry in k['Add']:
            if entry['BundlePath'] in wanted:
                entry['Enabled'] = True
            elif name == 'usbmap' and entry['BundlePath'] == 'UTBDefault.kext':
                entry['Enabled'] = False      # 两份端口表不能同时生效
    nv['Delete'].setdefault(APPLE, [])
    # 先删除再写入，保证每次启动用的都是配置里的值，而不是上次留在 NVRAM 里的旧值。
    for key in ('boot-args', 'csr-active-config', 'prev-lang:kbd', 'bluetoothExternalDongleFailed',
                'bluetoothInternalControllerInfo'):
        if key not in nv['Delete'][APPLE]:
            nv['Delete'][APPLE].append(key)
    nv['WriteFlash'] = True

    p = c['PlatformInfo']
    p.update(Automatic=True, UpdateSMBIOSMode='Custom', UpdateDataHub=True, UpdateNVRAM=True, UpdateSMBIOS=True)
    p['Generic'].update(SystemProductName=MODEL, **identity)

    u = c['UEFI']
    u['Drivers'] = [{'Arguments': '', 'Comment': '', 'Enabled': True, 'HideVerbose': False, 'LoadEarly': False, 'Path': d} for d in DRIVERS]
    u['ReservedMemory'] = []
    u['Quirks'].update(EnableVectorAcceleration=True, ReleaseUsbOwnership=True, RequestBootVarRouting=True, ResizeGpuBars=-1)
    return c


def verify_ethernet(kexts, entries):
    """恢复环境依赖机载网口。避免只改 PCI 列表，或把通用 IntelMausi 当成 57A1 专版。"""
    bundle = 'IntelMausiEthernet.kext'
    active = [e for e in entries if e['Enabled'] and e['BundlePath'] in (bundle, 'IntelMausi.kext')]
    if len(active) != 1 or active[0]['BundlePath'] != bundle:
        raise ValueError('必须仅启用一份 IntelMausiEthernet 57A1 专版')
    entry = active[0]
    if (entry['Arch'] not in ('Any', 'x86_64') or entry['MinKernel'] not in ('', TAHOE[0])
            or entry['MaxKernel'] not in ('', TAHOE[1]) or entry['PlistPath'] != 'Contents/Info.plist'
            or entry['ExecutablePath'] != 'Contents/MacOS/IntelMausiEthernet'):
        raise ValueError('IntelMausiEthernet 路径或 Tahoe 内核范围错误')
    # 原包由 fetch 按 sources.json 校验。再比对最终落盘的两个文件，检测复制失败或旧驱动混入。
    with zipfile.ZipFile(io.BytesIO(fetch('IntelMausiEthernet'))) as archive:
        for rel in (entry['PlistPath'], entry['ExecutablePath']):
            if (kexts / bundle / rel).read_bytes() != archive.read(bundle + '/' + rel):
                raise ValueError('IntelMausiEthernet 与本项目固定的 57A1 成品不一致：' + rel)
    info = plistlib.loads((kexts / bundle / entry['PlistPath']).read_bytes())
    driver = info['IOKitPersonalities']['IntelMausi']
    if (info['CFBundleIdentifier'] != 'com.insanelymac.IntelMausiEthernet'
            or driver['IOClass'] != 'IntelMausi' or driver['IOProviderClass'] != 'IOPCIDevice'
            or '0x57a18086' not in driver['IOPCIMatch'].lower().split()
            or info.get('OSBundleRequired') != 'Network-Root'):
        raise ValueError('57A1 的 IOKit 匹配或网络启动属性异常')


def verify_files(efi):
    """补充 ocvalidate 的配置检查。也可用于核对复制到 FAT32 后的实际文件。"""
    oc = efi / 'OC'
    config = plistlib.loads((oc / 'config.plist').read_bytes())
    if (efi / 'BOOT/.contentVisibility').read_bytes() != b'Disabled':
        raise ValueError('EFI/BOOT/.contentVisibility 异常，菜单可能再次启动 OpenCore 自身')
    # UEFI 从可移动介质的缺省入口加载，再由 OpenCore 按配置寻找驱动与工具。
    paths = [efi / 'BOOT/BOOTx64.efi', oc / 'OpenCore.efi']
    for group, section in [('UEFI', 'Drivers'), ('Misc', 'Tools')]:
        paths.extend(oc / section / e['Path'] for e in config[group][section] if e['Enabled'])
    for path in paths:
        if not path.is_file() or path.read_bytes()[:2] != b'MZ':
            raise ValueError('缺少或损坏的 EFI 文件：%s' % path)

    for item in config['ACPI']['Add']:
        path = oc / 'ACPI' / item['Path']
        data = path.read_bytes()
        signature = b'APIC' if path.name == 'APIC-T14P.aml' else b'SSDT'
        if (len(data) < 36 or data[:4] != signature or
                int.from_bytes(data[4:8], 'little') != len(data) or sum(data) % 256):
            raise ValueError('ACPI 表签名、长度或校验和错误：%s' % path)

    # 同名插件（如两套输入驱动自带的 VoodooInput）只能注入一次。
    # 系统依赖由 Tahoe 提供，第三方依赖则应在本驱动之前出现。
    verify_ethernet(oc / 'Kexts', config['Kernel']['Add'])
    loaded = set()
    for item in config['Kernel']['Add']:
        if not item['Enabled']:
            continue
        bundle = oc / 'Kexts' / item['BundlePath']
        info = plistlib.loads((bundle / item['PlistPath']).read_bytes())
        name = info['CFBundleIdentifier']
        if name in loaded:
            raise ValueError('重复启用驱动：' + name)
        for dep in info.get('OSBundleLibraries', {}):
            if not dep.startswith('com.apple.') and dep not in loaded:
                raise ValueError('%s 需要先加载 %s' % (name, dep))
        if 'CFBundleExecutable' in info:
            exe = 'Contents/MacOS/' + info['CFBundleExecutable']
            if item['ExecutablePath'] != exe or not (bundle / exe).stat().st_size:
                raise ValueError('驱动可执行文件异常：' + name)
        loaded.add(name)


def run_tool(oc, tool, *args):
    suffix = {'Linux': '.linux', 'Windows': '.exe'}.get(platform.system(), '')
    path = CACHE / (tool + suffix)
    extract(oc, 'Utilities/%s/%s%s' % (tool, tool, suffix), path)
    path.chmod(0o755)
    return subprocess.run([str(path), *args], capture_output=True, text=True)


def make_identity(oc):
    result = run_tool(oc, 'macserial', '-m', MODEL, '-n', '1')
    serial, _, mlb = result.stdout.strip().rpartition('|')
    serial, mlb = serial.strip(), mlb.strip()
    if result.returncode or len(serial) != 12 or len(mlb) != 17 or not (serial + mlb).isalnum():
        sys.exit('macserial 未生成完整的 MacBookPro16,2 身份，停止构建')
    return {'SystemSerialNumber': serial, 'MLB': mlb, 'SystemUUID': str(uuid.uuid4()).upper(), 'ROM': secrets.token_bytes(6)}


def saved_identity(config):
    # 只允许新目录或本工具生成的空白预览创建身份。其他旧配置损坏时停止，避免静默换号。
    if not config.parent.parent.exists():
        return None
    return checked_identity(config)


def checked_identity(config, *, local_json=False):
    # 迁移前的私人资料只取四个身份字段；绝不把历史 EFI 的补丁、启动参数或驱动带入本仓库。
    keys = ('SystemSerialNumber', 'MLB', 'SystemUUID', 'ROM')
    try:
        if local_json:
            generic = json.loads(config.read_text(encoding='utf-8-sig'))
            generic['ROM'] = bytes.fromhex(generic['ROM'].replace(':', '').replace('-', ''))
        else:
            generic = plistlib.loads(config.read_bytes())['PlatformInfo']['Generic']
        serial, mlb, uid, rom = (generic[k] for k in keys)
        if generic['SystemProductName'] != MODEL:
            raise ValueError
        if not local_json and (serial, mlb, uid, rom) == ('', '', '', bytes(6)):
            return None
        if not (isinstance(serial, str) and isinstance(mlb, str) and isinstance(uid, str)
                and len(serial) == 12 and len(mlb) == 17 and (serial + mlb).isalnum()
                and isinstance(rom, bytes) and len(rom) == 6 and any(rom) and uuid.UUID(uid).int):
            raise ValueError
    except (OSError, KeyError, TypeError, ValueError, AttributeError, plistlib.InvalidFileException):
        sys.exit('旧 EFI 的身份损坏或机型不符，请先从备份恢复 %s' % config)
    return {k: generic[k] for k in keys}


@contextmanager
def build_lock():
    # 两次构建共用缓存里的可执行文件和 SMBIOS。用系统文件锁串行化，进程退出自动解锁。
    DIST.mkdir(parents=True, exist_ok=True)
    with (DIST / '.build.lock').open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def publish(stage, output):
    """只发布唯一的 dist/EFI，并把旧目录整体移入 previous-* 作为本地回退。"""
    output.mkdir(parents=True, exist_ok=True)
    # 即使旧工作区残留阶段副本目录，也只把它们移入回退目录，
    # 不再把多个候选版本留在正式输出位置，避免部署脚本或用户误选旧配置。
    folders = [stage / 'EFI']
    stale = sorted(output.glob('EFI-*'))
    backup = None
    moved = []
    moved_stale = []
    try:
        for folder in folders:
            if not folder.is_dir():
                raise ValueError('构建阶段缺少唯一 EFI 目录')
            dest = output / folder.name
            old = None
            if dest.exists():
                if backup is None:
                    backup = Path(tempfile.mkdtemp(prefix='previous-', dir=output))
                    print('上一版保留在', backup)
                old = backup / folder.name
                dest.rename(old)
            moved.append((dest, old))
            folder.rename(dest)
        for old_candidate in stale:
            if backup is None:
                backup = Path(tempfile.mkdtemp(prefix='previous-', dir=output))
                print('旧候选版本移入', backup)
            target = backup / old_candidate.name
            if target.exists():
                target = backup / (old_candidate.name + '-stale')
            old_candidate.rename(target)
            moved_stale.append((old_candidate, target))
    except BaseException:
        # 任何一步失败都还原已移动的唯一正式 EFI 和旧候选目录。
        for original, archived in reversed(moved_stale):
            if archived.exists() and not original.exists():
                archived.rename(original)
        for dest, old in reversed(moved):
            if dest.exists():
                dest.rename(stage / dest.name)
            if old:
                old.rename(dest)
        raise
    for dest, _ in moved:
        print('built', dest)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    dump = ROOT / 't14p-dump/acpi'
    ap.add_argument('--acpi', type=Path, default=dump if dump.is_dir() else None,
                    help='实机固件目录，默认使用仓库中的 t14p-dump/acpi')
    ap.add_argument('--smbios', action='store_true', help='generate a private serial/MLB/UUID/ROM')
    ap.add_argument('--local-identity', action='store_true', help='只复用本机 state/smbios.json，不生成新身份')
    ap.add_argument('--graphics', action='store_true',
                    help='将唯一的 dist/EFI 构建为最终图形加速版；会关闭 UEFIGraphicsFB，必须先备份当前 EFI')
    ap.add_argument('--graphics-stage', choices=('setup', 'graphics'),
                    help='仅更新唯一的 dist/EFI：setup 保留普通 framebuffer 供安装组件，graphics 为最终加速模式；不产生第二份 EFI')
    ap.add_argument('--features', default='', metavar='名称,名称',
                    help='在唯一的 dist/EFI 中启用可选功能：%s；加速阶段使用 --graphics 或 --graphics-stage graphics' % '、'.join(FEATURES))
    a = ap.parse_args()
    features = [f for f in a.features.split(',') if f]
    for f in features:
        if f not in FEATURES:
            ap.error('未知功能 %s，可选：%s' % (f, '、'.join(FEATURES)))
    if a.graphics and a.graphics_stage:
        ap.error('--graphics 与 --graphics-stage 不能同时使用')
    if a.graphics_stage == 'graphics':
        a.graphics = True
    if 'sleep' in features and not (a.graphics and a.acpi):
        ap.error('sleep 需要显卡加速驱动负责熄屏和恢复画面，还要核对固件，请使用 --graphics 或 --graphics-stage graphics，并同时提供 --acpi')
    if 'usbmap' in features and not USBMAP.is_file():
        ap.error('还没有 %s，请先在 T14p 上运行 tools/usbmap_macos.py' % USBMAP.relative_to(ROOT))

    if a.acpi:
        table, note = madt.convert(find_madt(a.acpi))
    else:
        table, note = madt.fallback(), 'generic 225H table (no T14p dump supplied)'
    print('MADT:', note)
    if a.acpi:
        # 先在内存里套用一遍补丁：固件与特征对不上时立刻停止，而不是等到启动失败才发现。
        try:
            dsdt_patches.apply((a.acpi / 'dsdt.dat').read_bytes(), 'sleep' in features)
        except (OSError, ValueError) as e:
            sys.exit('DSDT patches: %s' % e)
        print('DSDT: all %d patches match' % len(dsdt_patches.PATCHES))

    with build_lock(), tempfile.TemporaryDirectory(dir=DIST, prefix='.build-') as tmp:
        stage = Path(tmp)
        # 仅预览时避免拿空身份覆盖已生成的私人启动盘。首次在空目录构建仍沿用 dist/EFI。
        config = DIST / 'EFI/OC/config.plist'
        previous = saved_identity(config)
        if a.local_identity:
            local = checked_identity(ROOT / 'state/smbios.json', local_json=True)
            if previous and previous != local:
                sys.exit('当前安全版与本机身份不同，停止构建，不覆盖任一份资料')
            previous, a.smbios = local, True
        if previous and not a.smbios and not a.local_identity:
            sys.exit('已有私人身份；请使用 --local-identity 或 --smbios，拒绝生成第二个 preview EFI')
        output = DIST
        build(stage, a, table, previous, features)
        publish(stage, output)


def build(stage, a, table, previous, features):
    # 解压、复制和校验过程中只写 staging 目录，任何校验失败都会由 TemporaryDirectory 清理。
    oc = fetch('OpenCore')
    efi = stage / 'EFI'
    acpi, kexts = efi / 'OC/ACPI', efi / 'OC/Kexts'
    acpi.mkdir(parents=True)
    extract(oc, 'X64/EFI/BOOT/BOOTx64.efi', efi / 'BOOT/BOOTx64.efi')
    # 仅对 OpenCore 菜单隐藏自身的回退入口，UEFI 仍能按标准路径启动。
    # 放在 BOOT 目录而非分区根目录，否则同盘的 com.apple.recovery.boot 也会被隐藏。
    (efi / 'BOOT/.contentVisibility').write_bytes(b'Disabled')
    extract(oc, 'X64/EFI/OC/OpenCore.efi', efi / 'OC/OpenCore.efi')
    extract(oc, 'X64/EFI/OC/Tools/OpenShell.efi', efi / 'OC/Tools/OpenShell.efi')
    for d in DRIVERS:
        if d == 'LegionCbmrFix.efi':
            extract(fetch('LegionCbmrFix'), d, efi / 'OC/Drivers' / d)
        else:
            extract(oc, 'X64/EFI/OC/Drivers/' + d, efi / 'OC/Drivers' / d)
    install_resources(efi / 'OC')
    for t in ACPI + [SLEEP_ACPI]:
        if (ROOT / 'acpi' / t).is_file():
            shutil.copyfile(ROOT / 'acpi' / t, acpi / t)
        elif t in SOURCES:
            (acpi / t).write_bytes(fetch(t))
        else:
            extract(oc, 'Docs/AcpiSamples/Binaries/' + t, acpi / t)
    if table:
        (acpi / 'APIC-T14P.aml').write_bytes(table)

    identity = {'SystemSerialNumber': '', 'MLB': '', 'SystemUUID': '', 'ROM': bytes(6)}
    if a.smbios:
        identity = previous or make_identity(oc)
        print('SMBIOS: %s' % ('reusing the existing local identity' if previous else 'new identity generated'))
    with zipfile.ZipFile(io.BytesIO(oc)) as z:
        sample = z.read('Docs/Sample.plist')
    kext_add = install_kexts(kexts, features)

    def finish(folder, mode, features=()):
        config = folder / 'OC/config.plist'
        config.write_bytes(plistlib.dumps(configure(sample, kext_add, table, identity, mode, features), sort_keys=False))
        verify_files(folder)
        check = run_tool(oc, 'ocvalidate', str(config))
        print((check.stdout + check.stderr).strip())
        if check.returncode:
            sys.exit('ocvalidate reported problems')

    # 只生成一份当前 EFI。图形加速和可选功能都直接进入这份配置，
    # 使用前必须先完成 E:\\EFI_Backups 备份；失败时从 Windows 恢复上一份快照。
    mode = 'graphics' if a.graphics else (a.graphics_stage or 'safe')
    finish(efi, mode, features)
    if mode == 'setup':
        print('唯一 dist/EFI 已配置为图形组件安装阶段：保留 UEFIGraphicsFB，不生成第二份 EFI')
    elif mode == 'graphics':
        print('唯一 dist/EFI 已配置为最终图形加速模式：关闭 UEFIGraphicsFB，不生成第二份 EFI')
    if features:
        print('唯一 dist/EFI 启用的功能：' + '、'.join(features))
    if not a.smbios:
        print('SMBIOS identity is empty: rebuild with --smbios before booting macOS')


if __name__ == '__main__':
    main()
