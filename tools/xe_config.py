"""唯一 EFI 的显示互斥规则。仅在用户态交付完成、已备份且机主确认后生成实验配置。"""
import copy

APPLE = '7C436110-AB2A-4BBB-A880-FE41995C9F82'
KEXTS = ('XeGfx', 'XeGfxAGDC', 'XeGfxIntelFB', 'XeGfxAccel', 'XeGfxDisplay')
FB = 'UEFIGraphicsFB.kext'
TAHOE = ('25.0.0', '25.99.99')
# 参考 225H 的 25G342 配置。放宽保护会影响所有进程，严禁在首装时使用。
ARGS = ' amfi_get_out_of_my_way=0x1 ipc_control_port_options=0 xegfx.irqoff_check=0 -xedisp=1 xegfx.nvram_trace=0'


def accelerated(safe):
    result = copy.deepcopy(safe)
    nv = result['NVRAM']
    values = nv['Add'][APPLE]
    if (values['csr-active-config'] != bytes(4) or any(arg in values['boot-args'] for arg in
            ('amfi_', 'xedisp', 'xegfx.', 'ipc_control_port_options'))):
        raise ValueError('首装配置已被修改，拒绝叠加图形实验')
    wanted = {k + '.kext' for k in KEXTS}
    found = set()
    for entry in result['Kernel']['Add']:
        name = entry['BundlePath']
        if name not in wanted and name != FB:
            continue
        if name in found or entry['Enabled'] != (name == FB):
            raise ValueError('显示驱动冲突 ' + name)
        if name in wanted and (entry['MinKernel'], entry['MaxKernel']) != TAHOE:
            raise ValueError('显卡驱动必须限制在 Darwin 25')
        entry['Enabled'] = name != FB
        found.add(name)
    if found != wanted | {FB}:
        raise ValueError('显示驱动清单不完整')
    values['boot-args'] += ARGS
    values['csr-active-config'] = bytes.fromhex('430a0000')
    # 225H 参考机启用视频硬解后 WindowServer 崩溃。用配置管理变量，回退时由安全配置清除。
    values['xegfx-disp-bootarm'] = bytes(4)
    values['xegfx-media-gt'] = bytes.fromhex('02000000')
    return result
