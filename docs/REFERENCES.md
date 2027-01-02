# 参考仓库

以下结论来自各仓库的文档，均**未在 T14p 上复现**。查阅时间：2027-01-01。

| 仓库 | 与 T14p 的关系 | 吸收了什么 | 没有照搬什么 |
|---|---|---|---|
| [ThinkBook 14 G7+ IAH](https://github.com/SorasakiHinaHusband/ThinkBook-14-G7-IAH-225H-Hackintosh) | 最接近：同为 225H + Arc 130T + 3072×1920，26.7.3 已跑通加速和 S0ix | SMBIOS、CPUID 仿冒、Booter / Kernel 设置、LegionCbmrFix、I2C 时序、CPU 编号；构建时下载其 RTC、背光两张 SSDT | DSDT 二进制补丁、EC 唤醒、USB 映射、BE200 驱动 |
| [MotoBook 60 Pro](https://github.com/sortedcord/MotoBook60Pro-Hackintosh-EFI) | 同为 225H，Sequoia 15.8.3 | 先无加速启动的分阶段做法、移除 DMAR、x2APIC 与 `PCHS` 问题、USBToolBox 通用映射 | Realtek 无线、旧 IOSkywalk 替换 |
| [HONOR Art 14 2025](https://github.com/change-48/HONOR-MagicBook-Art-14-2025-Hackintosh) | 255H + Arc 140T，同为 `7D51` | HWP 频率上限问题、图形组件失败后的回滚教训、脱敏规则 | 触控板 SSDT、面板 stride 守护进程 |
| [WTLIntelGfx](https://github.com/watchthelight-labs/WTLIntelGfx) | Xe 图形驱动上游 | 第三阶段的驱动来源 | 暂不启用：上游仍称其为测试驱动。Metal 插件为 PolyForm 非商业许可 |
| [ArrowWhatever](https://github.com/journeyaway/ArrowWhatever) | 275HX 的图形补丁 | 零拷贝翻转、硬件光标、eDP 接管的思路 | 针对 `7D67` 的补丁 |
| [Airportitlwm-BE201](https://github.com/wqhqq1/Airportitlwm-BE201) | 同为 BE201 `7740` + 蓝牙 `0037` | Tahoe 成套驱动：Wi-Fi 1.4.4、蓝牙固件 2.5.3、IntelBTPatcher 2.7.0、BlueToolFixup 2.9.0 | Sequoia 版本；无整体许可证，只在构建时下载 |
| [ThinkBook 16+ 255H](https://github.com/Gsheep0729/ThinkBook-16Plus-255H-Hackintosh) | 同为 BE201、`57A1`、ALC257，系统是 Sequoia 15.8.2 | USB4 NHI 误绑的修法，以及各项故障记录 | 只替换设备 ID 的有线补丁、`SSDT-HDA0`（T14p 固件已有 `HDAS`）、触控板表 |
| [SimpleHDA](https://github.com/laobamac/SimpleHDA) | Tahoe 声卡驱动 | 控制器表已含 `8086:7728`，无需仿冒 ID | 通用模式 `-shdavd`，留作备选 |
| [IntelMausiEthernet](https://github.com/Mieze/IntelMausiEthernet) | 有线驱动上游 | 3.1.0 源码已支持 `57A1`，收录并自行编译 | 发行版 3.0.1 |
| [AirportBZ](https://github.com/HuajiFruit/AirportBZ) | 另一个 BE201 驱动 | 已被上面的专用驱动取代，留作备选 | |

## 为什么不能直接用 ThinkBook 的 EFI

- 它的十几条 DSDT 补丁按固定字节匹配 ThinkBook 固件，ThinkPad 是另一套固件。
- 它的无线驱动面向独立网卡 BE200（`8086:272B`）；T14p 是 BE201（`8086:7740`）。
- 它的 EC 唤醒和电池补丁针对 IdeaPad 系的 `VPC2004`；ThinkPad 用 `LEN0268` 一类接口。

麦克风、CPU 满频和有线网卡补丁来自 [Fromnowon/ThinkBook-14-G7-IAH-Hackintosh](https://github.com/Fromnowon/ThinkBook-14-G7-IAH-Hackintosh)，睡眠来自 [S0ixStandby](https://github.com/labrouss/S0ixStandby)，指纹协议来自 [libfprint](https://gitlab.freedesktop.org/libfprint/libfprint)，改动见[第三方代码登记](../third_party/README.md)。还参考了 [samwu07/xegfx-thinkbook14plus-mtl](https://github.com/samwu07/xegfx-thinkbook14plus-mtl)。感谢以上作者及 acidanthera、VoodooI2C、OpenIntelWireless、USBToolBox 等项目。

## 显卡加速与离线助手

`tools/sources.json` 固定以下发行版及 SHA-256。准备机在打包时提取指定文件，目标机不下载。

| 来源 | 版本 | 使用的部分 | SHA-256 |
|---|---|---|---|
| [ThinkBook 14 G7+ IAH](https://github.com/SorasakiHinaHusband/ThinkBook-14-G7-IAH-225H-Hackintosh/releases/tag/v2026.12.29) | v2026.12.29 | XeGfx、XeGfxAccel、XeGfxDisplay、XeMTLDriver 主体 | `6d78e0b041a89655805a93e48130d5cc0333aacabbd253b937fec7dca0f20ffc` |
| [HONOR MagicBook Art 14](https://github.com/change-48/HONOR-MagicBook-Art-14-2025-Hackintosh/releases/tag/v1.1.0) | v1.1.0 | Vulkan 库、libdrm、着色器翻译器与缓存、XeGfxAGDC、XeGfxIntelFB | `2396bd8fdbc3a7daa8a52e2592aa0e1b097e6eeab9ad008acd0e5eb477f1dc05` |

上游许可与离线 Python 运行库见[第三方登记](../third_party/README.md)。参考机在 25G342 使用 AuxKC；本机预置驱动直接由 OpenCore 注入的途径尚无 25G450 实机证据。上游两个包没有提供完整的 XeMTLDriver 插件元数据，本项目根据 XeGfxAccel 声明组合文件并在本机重签，尚待实测。
