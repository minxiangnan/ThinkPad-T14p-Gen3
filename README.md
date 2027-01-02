# ThinkPad T14p Gen 3 (21RU) Hackintosh

联想 ThinkPad T14p Gen 3（Core Ultra 5 225H / Arc 130T）的 OpenCore 适配仓库。唯一目标是 **macOS Tahoe** 最新正式版（目前 26.7.5）日用可用，逐项修复。

> [!WARNING]
> **机主已在 21RU 安装并进入 Tahoe 26.7.5（25G450）桌面。** 实测 14 核、3072×1920，WindowServer 使用软件合成，存在卡顿。静默启动、XeGfx 加速、120 Hz 及 7 天稳定性待复测。见[实采摘要](t14p-dump/tahoe-25G450-20270102.md)。

本机 Windows + Ubuntu WSL 路径见[首装部署](docs/INSTALL.md#本机-windows-与-wsl-部署)。只用原仓库构建的 `dist/EFI`；[下载完整部署 ZIP](deploy/21RU/T14p-21RU-Tahoe-EFI.zip) · [SHA-256](deploy/21RU/T14p-21RU-Tahoe-EFI.zip.sha256) · [核对配置和身份](deploy/21RU/)。**包含本机完整 SMBIOS，不含 Apple 安装器或恢复镜像**。网络及图形加速仍需单独验收。

已装好系统时沿用原 U 盘，选择 Tahoe，无需重装。[联网恢复盘镜像](docs/INSTALL.md#本机联网恢复盘)仅用于另备介质。首次进入基础桌面无需手工装显卡驱动。多次正常启动并保留救援盘后，可从 `T14P-TAHOE` 卷解压打开 `T14p.app`，按提示授权离线显卡实验。25G450 加速未在本机验证，启用后会放宽 SIP 和 AMFI。

## 硬件与状态

| 硬件 | 本机 | 方案 | 状态 |
|---|---|---|---|
| 引导 | BIOS R2WET44W (1.26) | OpenCore 1.0.9 DEBUG，图形菜单，默认关闭逐行日志 | 原版已进入桌面，静默启动待测 |
| CPU | 225H，4P + 8E + 2LP-E，无超线程 | MADT 转换 + Ice Lake CPUID 仿冒 | Tahoe 实采 14 核 |
| 核显 | Arc 130T `8086:7D51` | 首启用 UEFIGraphicsFB，五个 XeGfx 扩展默认关闭。[离线助手](docs/INSTALL.md#安装显卡加速)负责试验与回退 | 已确认软件合成，Metal 待实测 |
| 屏幕 | MNE507ZA2-3，3072×1920，120 Hz | 随图形栈处理 | 已看到 3072×1920，120 Hz 待测 |
| Wi-Fi | Intel BE201 `8086:7740` | [BE201 专用驱动](https://github.com/wqhqq1/Airportitlwm-BE201) 1.4.4 | 待测；作者在 26.7.3 上使用 |
| 蓝牙 | Intel BE201 `8087:0037` | 同一套驱动的蓝牙组件 | 待测；作者在 26.7.3 上使用 |
| 有线 | I219-V `8086:57A1` | 自行编译的 IntelMausiEthernet 3.1.0，含本型号专用补丁 | 构建核对专版，Recovery 插线下载待测 |
| 声卡 | Realtek ALC257 `10EC:0257`，控制器 `8086:7728` | SimpleHDA 1.0.3 + `alcid=18` | 待测；同款芯片在 ThinkBook 的 26.7.3 上正常 |
| 键盘 / 小红点 | PS/2，`LEN0071` / `LEN0321` | VoodooPS2 | 待测 |
| 触控板 | `ELAN0676`，I2C0 `8086:7778` | DSDT 补丁 + VoodooI2C 轮询 | 待测 |
| 电池 / 热键 | ThinkPad EC | SMCBatteryManager、ECEnabler；YogaSMC 已放入但默认关闭 | 待测 |
| NVMe | UMIS RPJYJ1T24MML1AWQ `1CC4:6C14` | 原生 | 待测 |
| USB | 两个 USB4 主机路由器 | USBToolBox 通用映射（已排除 USB4 主机路由器）；定制映射工具已写好 | 待测；USB4/雷电预期不可用 |
| 睡眠 | S0ix | S0ixStandby + T14p 专用 ACPI 表 | 可选，默认关闭；待测 |
| 内置麦克风 | 数字麦克风（PDM1） | ArlDmic，改用本机配置 | 可选，默认关闭；待测 |
| 指纹 | `06CB:00F9` | 自研用户态程序，可用于 `sudo` | 离线测试通过，待测 |
| 红外摄像头 | `30C9:00EC` | 自研诊断与采集工具 | 待测；人脸识别未开发 |
| NPU | `8086:7D1D` | 只读探测驱动，见[路线图](docs/ROADMAP.md) | 还不能用于 AI 计算 |

“完美”有硬边界：参考机型至今也没有解决 NPU 和 USB4；指纹和人脸最多用于 `sudo` 等场景，不能变成 Touch ID / Face ID；隔空类功能按需求不做。显卡加速驱动上游仍标为测试版，未经 T14p 长时间验证前不能当作稳定。本仓库会把这些如实列为限制。

## DSDT 补丁

T14p 的固件把 USB、触控板、声卡和网卡放在条件块里，后面又无条件引用它们；macOS 加载时会找不到这些设备。[`tools/dsdt_patches.py`](tools/dsdt_patches.py) 用七条补丁解决，并在构建时用真实 DSDT 核对。**升级 BIOS 后必须重新采集再构建。**

## 开始使用

硬件采集已经完成，未升级 BIOS 时从第 2 步开始。

1. **在 T14p 的 Windows 中采集硬件信息**（采集只读；推送是单独一步），以管理员身份运行：

   ```bash
   cd ~/Downloads
   git clone https://github.com/minxiangnan/ThinkPad-T14p-Gen3.git
   cd ThinkPad-T14p-Gen3
   python3 tools/collect_windows.py
   python3 tools/push_dump.py
   ```

   结果在 `t14p-dump`，第二个脚本把它提交并推送到本仓库，**内容公开**。本机硬件序列号、UUID 和 MAC 已获授权公开；系统密钥和凭据仍禁止提交。

2. **在 Mac 或 Linux 上拉取本仓库，检查并构建**（需要 Python 3.8+）：

   ```bash
   python3 tools/acpi_report.py t14p-dump/acpi
   ```

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios
   ```

3. 按[安装与回退](docs/INSTALL.md)制作 **32 GB 以上完整安装 U 盘**，把安全版 `dist/EFI` 复制到 U 盘的 EFI 分区。另接一块 128 GB 以上的外置 SSD 作为安装目标。

构建脚本从各上游 Release 下载，逐个核对 SHA-256，用 OpenCore 自带的 `Sample.plist` 生成配置，最后运行 `ocvalidate`。直接使用的第三方驱动随部署包交付；需要自行编译的源码和成品在 [third_party/](third_party/README.md)。

## 文档

- [硬件清单与支持状态](docs/HARDWARE.md)
- [安装与回退，逐项启用可选功能](docs/INSTALL.md)
- [日志与排错](docs/DEBUG.md)
- [路线图与验收标准](docs/ROADMAP.md)
- [从参考仓库吸收了什么](docs/REFERENCES.md)
- [第三方代码登记](third_party/README.md)
- [项目强制规范](AGENTS.md)

## 隐私

`t14p-dump/` 是公开的硬件采集结果。`dist/`、`*.aml` 和 OpenCore 日志被 `.gitignore` 排除；核验后的本机完整部署包、配置和身份统一提交到 `main` 的 `deploy/21RU/`。其他设备请自行生成唯一身份，勿复用本机标识。

## 许可证

本仓库自有代码使用 [MIT](LICENSE)。下载的组件遵循各自许可证，见 [tools/sources.json](tools/sources.json)。
