# 参考仓库

以下结论来自各仓库的文档，均**未在 T14p 上复现**。查阅时间：2027-01-01。

| 仓库 | 与 T14p 的关系 | 吸收了什么 | 没有照搬什么 |
|---|---|---|---|
| [ThinkBook 14 G7+ IAH](https://github.com/SorasakiHinaHusband/ThinkBook-14-G7-IAH-225H-Hackintosh) | 最接近：同为 225H + Arc 130T + 3072×1920，26.7.3 已跑通加速和 S0ix | SMBIOS、CPUID 仿冒、Booter / Kernel 设置、LegionCbmrFix、I2C 时序、CPU 编号；构建时下载其三张 SSDT | DSDT 二进制补丁、EC 唤醒、USB 映射、BE200 驱动 |
| [MotoBook 60 Pro](https://github.com/sortedcord/MotoBook60Pro-Hackintosh-EFI) | 同为 225H，Sequoia 15.8.3 | 先无加速启动的分阶段做法、移除 DMAR、x2APIC 与 `PCHS` 问题、USBToolBox 通用映射 | Realtek 无线、旧 IOSkywalk 替换 |
| [HONOR Art 14 2025](https://github.com/change-48/HONOR-MagicBook-Art-14-2025-Hackintosh) | 255H + Arc 140T，同为 `7D51` | HWP 频率上限问题、图形组件失败后的回滚教训、脱敏规则 | 触控板 SSDT、面板 stride 守护进程 |
| [WTLIntelGfx](https://github.com/watchthelight-labs/WTLIntelGfx) | Xe 图形驱动上游 | 第三阶段的驱动来源 | 暂不启用：上游仍称其为测试驱动。Metal 插件为 PolyForm 非商业许可 |
| [ArrowWhatever](https://github.com/journeyaway/ArrowWhatever) | 275HX 的图形补丁 | 零拷贝翻转、硬件光标、eDP 接管的思路 | 针对 `7D67` 的补丁 |
| [AirportBZ](https://github.com/HuajiFruit/AirportBZ) | BE201 驱动 | Sequoia 与 Tahoe 两个版本，按内核版本自动选择 | |

## 为什么不能直接用 ThinkBook 的 EFI

- 它的十几条 DSDT 补丁按固定字节匹配 ThinkBook 固件，ThinkPad 是另一套固件。
- 它的无线驱动面向独立网卡 BE200（`8086:272B`）；T14p 是 CNVi 的 BE201。
- 它的 EC 唤醒和电池补丁针对 IdeaPad 系的 `VPC2004`；ThinkPad 用 `LEN0268` 一类接口。

## BE201 验证情况

- Sequoia 15.2+：AirportBZ v1.0.0 有实机验证。
- Tahoe：v1.0.0 仅编译检查；之后合并的 [PR](https://github.com/HuajiFruit/AirportBZ/pull/1) 在 255H + 26.5.2 上验证了 GF 射频版本。

还参考了 [Fromnowon/ThinkBook-14-G7-IAH-Hackintosh](https://github.com/Fromnowon/ThinkBook-14-G7-IAH-Hackintosh) 和 [samwu07/xegfx-thinkbook14plus-mtl](https://github.com/samwu07/xegfx-thinkbook14plus-mtl)。感谢以上作者及 acidanthera、VoodooI2C、OpenIntelWireless、USBToolBox 等项目。
