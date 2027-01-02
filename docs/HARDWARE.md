# 硬件清单与 macOS 支持状态

依据 `t14p-dump/report.txt`（2027-01-01，BIOS R2WET44W 1.26）。目标是每一项都能在 Tahoe 中使用，直到解决为止。

状态含义：**已准备** = 驱动或补丁已放进 EFI，等待实测；**可选** = 已开发并通过离线检查，默认关闭，按[逐项启用](INSTALL.md#逐项启用可选功能)的顺序实测；**待开发** = 还没有可用方案；**无需驱动** = macOS 不使用，缺少驱动不影响任何功能。[首启实采摘要](../t14p-dump/tahoe-25G450-20270102.md)记录了原配置的桌面状态。

## 直接影响使用

| 硬件 | ID | 方案 | 状态 |
|---|---|---|---|
| UEFI 引导 | R2WET44W 1.26 | OpenCore 1.0.9 DEBUG、OpenCanopy | 原配置已进入 25G450 桌面。新配置关闭详细输出与 SysReport，实机耗时待复测 |
| CPU 225H | | MADT 转换、CPUID 仿冒 | BIOS 1.26 的 14 组 APIC ID 与处理器 UID 已离线核对，ACPICA 模拟中 14 组 PRxx 与 CPxx 的 UID 一致。25G450 报告物理核和逻辑核均为 14。CPU 传感器（`sensors`）和满频（`hwp`）分别可选 |
| 核显 Arc 130T | `8086:7D51` | UEFIGraphicsFB 首启，五个 XeGfx 扩展预置关闭 | 实机为软件合成，Metal 设备创建失败。离线助手和快照回退已做目录模拟。25G450 上 EFI 注入、Metal、看门狗及恢复均待实测 |
| 屏幕 3072×1920 120 Hz | `LEN41E2` | 随核显；亮度用 PNLF 表 | 已确认 3072×1920。持续翻转不足以证明 120 Hz 或 Metal 渲染正确 |
| 引导 U 盘 | Fanxiang F379Pro | GPT 第 2 分区 T14P-TAHOE，FAT32 | 旧版可启动。新配置与离线包已回读，待试启 |
| NVMe | `1CC4:6C14` | 系统自带 | 已准备 |
| 有线 I219-V | `8086:57A1` | 自编译 IntelMausiEthernet，含 57A1 专用补丁 | 原报告 Error；2027-01-02 Windows PnP OK、链路断开。专版文件核验通过，Tahoe 插线、DHCP 和安装器下载待测 |
| Wi-Fi BE201 | `8086:7740` | BE201 专用驱动 | 已准备 |
| 蓝牙 BE201 | `8087:0037` | BE201 专用驱动 | 已准备 |
| 声卡 ALC257 | `8086:7728` / `10EC:0257` | SimpleHDA，`alcid=18` | 已限定 Darwin 25.0.0 至 25.99.99，扬声器和耳机孔待实测 |
| 内置麦克风 | 数字麦克风，接在音频 DSP 的 PDM1 | ArlDmic，改用本机 NHLT 配置 | 可选（`mic`） |
| 键盘 / 小红点 | `LEN0071` / `LEN0321` | VoodooPS2 | 已准备 |
| 触控板 | `ELAN0676`，控制器 `8086:7778` | VoodooI2C 轮询、DSDT 补丁 | 已准备 |
| 摄像头 | `30C9:00EC` 接口 0 | 预计系统自带 UVC 驱动可用 | 待测 |
| USB | `8086:777D`、`8086:7EC0` | 首装用 USBToolBox 通用映射，定制映射为可选（`usbmap`） | 25G450 模拟中有 USB 依赖警告，真机须验证键鼠、安装盘和 SSD 同时在线。定制工具已离线检查 VID/PID、外部端口和每控制器 15 端口上限，需在本机生成并实测 |
| 电池 / 热键 / 充电阈值 | `LEN0268` 及 EC | SMCBatteryManager、ECEnabler、BrightnessKeys；YogaSMC 默认关闭 | 电池已准备，热键待测 |
| 睡眠 | 固件使用 S0ix | S0ixStandby、DeepIdleInputWake、`SSDT-SLEEP-T14P` | 可选（`sleep`），依赖显卡加速 |

## 需要自研或长期研究

| 硬件 | ID | 现状 |
|---|---|---|
| 指纹 | `06CB:00F9` | 已写出录入、验证和 `sudo` 认证程序，模拟传感器测试通过，待实测，见[说明](../drivers/fingerprint/README.md) |
| 红外摄像头 | `30C9:00EC` 接口 2 | 已写出诊断和采集工具 `t14p-ircam`，待实测能否读出画面；人脸识别未开发 |
| NPU | `8086:7D1D` | 已写出只读探测驱动（可选 `npu`），用于确认寄存器可访问；**还不能运行任何 AI 计算** |
| USB4 / 雷电 | 00:0D.2、00:0D.3，隧道端口 `7EC4`、`7EC6` | 接口的普通 USB 功能走 `7EC0`；USB4 隧道、雷电扩展坞待开发 |
| 外接显示（HDMI / USB-C） | 核显输出 | 依赖显卡加速驱动，待验证 |

## 无需驱动

| 硬件 | ID | 说明 |
|---|---|---|
| 主机桥、LPC、SPI、共享内存 | `7D20`、`7702`、`7723`、`777F` | 基础部件 |
| SMBus | `8086:7722` | 仅个别触控板需要，本机触控板走 I2C |
| 管理引擎 MEI | `8086:7770` | 仅企业管理和版权保护使用 |
| IPF / PMT / GNA | `7D03`、`7D0D`、`774C` | 温控策略、遥测、旧式语音加速。风扇由 EC 自行控制，仍需实测温度 |
| I2C1 上的 `LTCN0001` | 控制器 `8086:7779` | Windows 中也报错，用途未确认 |

## 2027-01-02 本机离线复核

[Windows 采集原件与对照表](../t14p-dump/windows-21ru/)来自当前笔记本，不是同型号参考机。`physical-identifiers.json` 保存固件序列号、物理 UUID、主板和两条内存信息；`physical-devices.json` 保存物理显卡、网卡 MAC、磁盘序列号与布局。`hardware.json` 与 `windows-host.json` 是两次采样，枚举范围、状态可能不同。`firmware.json` 中的 `MSDM` 仅是表数量，不含该表或系统密钥。

`acpi-matches.json` 将 36 个采集文件映射到已有的 `t14p-dump/acpi/*.dat`；内容相同的 SSDT 列出所有匹配项，不重复提交二进制。`windows-evidence.json` 绑定本机 G0 所需的原表、EDID 和宿主数据。`topology-check.json` 是早期 WSL 对照记录，不能作为真实启动证明。可用 `python -X utf8 -B -m unittest discover -s tests -p test_windows_offline.py` 从公开文件在临时目录重放原始核验；涉及私人 EFI 的测试另需本机成品。

- `21RUA001CD` / `R2WET44W`：Windows 宿主 DSDT、APIC 与仓库原表逐字节一致；48 个 x2APIC 槽中 14 个启用，逐核 CPUID 与保留固件 UID 的 MADT 一致。WSL 的虚拟 CPU 不作证据。
- 内屏 LEN41E2 的双块 EDID 已核对；支持 120 Hz 不代表当前正在使用。Tahoe 加速验收要求内屏物理像素 3072×1920、实测约 120 Hz、持续翻转及 Metal 像素回读，不能用外接屏替代。
- XHCI 与 TXHC 的 USB 2/3 协议端口计数分别为 12/2 和 1/4；不是最终端口映射。ELAN0676 确认连接 I2C0，采用轮询。触控手势、BE201 联网及蓝牙外设、七天稳定性均待 Tahoe 真机验证。
