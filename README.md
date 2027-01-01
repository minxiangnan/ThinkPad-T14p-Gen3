# ThinkPad T14p Gen 3 (21RU) Hackintosh

联想 ThinkPad T14p Gen 3（Core Ultra 5 225H / Arc 130T）的 OpenCore 适配仓库。目标是 macOS Tahoe 26.7.3 日用可用，逐项修复。

> [!WARNING]
> **当前处于 v0.1 首次引导准备阶段，还没有在 T14p 上启动过。** 配置通过了 `ocvalidate` 和离线检查，这只说明格式正确，不说明能启动。下表中没有任何一项是 T14p 实测结果。

## 硬件与状态

| 硬件 | 本机 | 方案 | 状态 |
|---|---|---|---|
| 引导 | BIOS R2WET44W (1.26) | OpenCore 1.0.9 DEBUG，`MacBookPro16,2` | 待首次启动 |
| CPU | 225H，4P + 8E + 2LP-E，无超线程 | MADT 转换 + Ice Lake CPUID 仿冒 | 待测 |
| 核显 | Arc 130T | 第一阶段 UEFIGraphicsFB（无加速）；第二阶段 WTLIntelGfx | 待测；同款核显已在 ThinkBook 上加速成功 |
| 屏幕 | MNE507ZA2-3，3072×1920，120 Hz | 随图形栈处理 | 待测 |
| Wi-Fi | Intel BE201 | [AirportBZ](https://github.com/HuajiFruit/AirportBZ) | 待测，见下文限制 |
| 蓝牙 | Intel BE201 | IntelBluetoothFirmware 2.5.4 | USB ID 未知，可能不在支持列表 |
| 有线 | I219-V | IntelMausiEthernet 3.0.1 | 待测，Windows 中现为禁用 |
| 声卡 | Realtek，具体型号未知 | Tahoe 需 SimpleHDA | 等编解码器 ID |
| 键盘 / 小红点 | 推测为 PS/2 | VoodooPS2 | 待测 |
| 触控板 | 未确认；`LTCN0001` 在 Windows 报 Code 19 | VoodooI2C 轮询 + Arrow Lake-H 匹配 | 待测 |
| 电池 / 热键 | ThinkPad EC | SMCBatteryManager、ECEnabler；YogaSMC 已放入但默认关闭 | 待测 |
| NVMe | UMIS RPJYJ1T24MML1AWQ | 原生 | 待测 |
| USB | 两个 USB4 主机路由器 | USBToolBox 通用映射，之后定制 | 待测；USB4/雷电预期不可用 |
| 睡眠 | S0ix | 第三阶段 | 未开始 |
| 指纹、红外人脸、NPU | | | 预期不可用或需长期研究 |

“完美”有硬边界：参考机型至今也没有解决 AirDrop / 随航、NPU 和 USB4。本仓库会把这些如实列为限制。

## 开始使用

1. **在 T14p 的 Windows 中采集硬件信息**（采集只读；推送是单独一步），以管理员身份运行：

   ```powershell
   cd $env:USERPROFILE\Downloads
   git clone https://github.com/minxiangnan/ThinkPad-T14p-Gen3.git
   cd ThinkPad-T14p-Gen3
   powershell -ExecutionPolicy Bypass -File .\tools\collect_windows.ps1
   powershell -ExecutionPolicy Bypass -File .\tools\push_dump.ps1
   ```

   结果在 `t14p-dump`，第二个脚本把它推送到**私有**仓库 `ThinkPad-T14p-Gen3-dump`（ACPI 表是联想固件代码，不进公开仓库）。

2. **把 `t14p-dump` 拷到 Mac 或 Linux，检查并构建**（需要 Python 3.8+）：

   ```bash
   python3 tools/acpi_report.py t14p-dump/acpi
   ```

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios
   ```

3. 按 [docs/INSTALL.md](docs/INSTALL.md) 制作 **外置 USB SSD** 并启动。

构建脚本从各上游 Release 下载，逐个核对 SHA-256，用 OpenCore 自带的 `Sample.plist` 生成配置，最后运行 `ocvalidate`。仓库里不放第三方二进制。

## 文档

- [安装与回退](docs/INSTALL.md)
- [路线图与验收标准](docs/ROADMAP.md)
- [从参考仓库吸收了什么](docs/REFERENCES.md)

## 隐私

`dist/`、`t14p-dump/`、`*.aml` 和 OpenCore 日志已被 `.gitignore` 排除。不要公开带序列号的 `config.plist`，也不要公开 ACPI 转储（联想固件代码）。

## 许可证

本仓库自有代码使用 [MIT](LICENSE)。下载的组件遵循各自许可证，见 [tools/sources.json](tools/sources.json)。
