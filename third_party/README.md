# 第三方代码

凡是需要在本项目里修改或自行编译的他人代码，都放在这个目录，每个项目一个子目录，并在下表登记。规则见 [AGENTS.md](../AGENTS.md)。

| 目录 | 来源 | 固定提交 | 许可证 | 用途 | 我们的改动 | 成品与构建方法 |
|---|---|---|---|---|---|---|
| `WTLIntelGfx/` | [watchthelight-labs/WTLIntelGfx](https://github.com/watchthelight-labs/WTLIntelGfx) | `ae3cc3e12f421e47b1c6edc77875bbd8aadf2b0f`（声明来源） | BSD-2-Clause、PolyForm Noncommercial 1.0.0 等，见 NOTICE | 随图形组件保留上游版权、许可 | 原样保存声明，无源码修改。作者同意，由机主确认 | 使用下述两个固定发布包，不在本地编译 |
| 图形发布件 | [ThinkBook 225H](https://github.com/SorasakiHinaHusband/ThinkBook-14-G7-IAH-225H-Hackintosh/releases/tag/v2026.12.29)、[HONOR Art](https://github.com/change-48/HONOR-MagicBook-Art-14-2025-Hackintosh/releases/tag/v1.1.0) | v2026.12.29、v1.1.0，固定摘要见 `tools/sources.json` | 各组件保留原许可，Metal 插件限非商业使用 | 5 个内核扩展、Metal 组件和缓存 | 作者同意，由机主确认。直接取发布二进制，组合时补充插件元数据，目标机本地重签名 | `tools/build_efi.py` 与 `tools/preflight.py --package` 打入本机部署包 |
| 离线运行库 | [python-build-standalone](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215)、[py2app](https://pypi.org/project/py2app/0.28.10/) | CPython 3.13.18+20261215、py2app 0.28.10，固定摘要见 `tools/sources.json` | PSF、MIT 及依赖原许可 | Intel 解释器、标准库和 Finder 启动程序 | 取发布二进制，不修改源码或编译 | `tools/xe_app.py` 在打包时放入 `T14p.app` |
| `IntelMausiEthernet/` | [Mieze/IntelMausiEthernet](https://github.com/Mieze/IntelMausiEthernet) | `b50f9d21837874d58592b9fcf7d06b68688c89af`（3.1.0，2026-11-13） | GPL-2.0，另含 APSL 文件；见目录内 `gpl.txt`、`APPLE_LICENSE` | 有线网卡 I219-V `8086:57A1`；上游发行版 3.0.1 不支持这个 ID | 应用 `ThinkBook-14-G7-IAH/patches/i219-v/0001-…` 补丁：补上漏掉的首次连线通知、关闭本型号的 K1、增加 S0ix 进出流程 | `tools/build_mausi.sh` → `prebuilt/IntelMausiEthernet-3.1.0-b50f9d2-57a1.zip`（不带补丁的旧成品 `…-b50f9d2.zip` 保留作对照） |
| `Airportitlwm-BE201/` | [wqhqq1/Airportitlwm-BE201](https://github.com/wqhqq1/Airportitlwm-BE201) | `b71049cf1a650f2a2fce6bfa5f4e2830f0dff50a`（2026-11-16） | 各组件自带 GPL-2.0 等许可证，Intel 固件另有许可；仓库无整体许可证，作者同意公开收录（由机主确认） | BE201 Wi-Fi `8086:7740` 与蓝牙 `8087:0037` | 无，源码与上游一致 | 目前使用作者发布的 Tahoe 成品，构建时核对 SHA-256；源码用于后续修复，入口为 `wifi/airportbz/scripts/build-tahoe-macos.sh` 和 `bluetooth/` 下各 `build.py`（尚未在本项目中编译过） |
| `ThinkBook-14-G7-IAH/` | [Fromnowon/ThinkBook-14-G7-IAH-Hackintosh](https://github.com/Fromnowon/ThinkBook-14-G7-IAH-Hackintosh) | `2bd46e3d5efb8a83fc7bf977612340c39759ade7`（2026-12-26），只收录用到的子目录 | 各部分许可证见 `licenses/`；自有代码无单独许可证，作者同意公开收录（由机主确认） | 内置麦克风 `ArlDmic`、CPU 满频 `ThinkBookHWPFix`、I219-V 补丁 | ArlDmic：改用本机 NHLT 中的麦克风配置（T14p 接在 PDM1，上游写死 PDM0），新增 `nhlt_dmic.h`。ThinkBookHWPFix：调节开关只允许管理员修改 | 见下方“自行编译的成品” |
| `S0ixStandby/` | [labrouss/S0ixStandby](https://github.com/labrouss/S0ixStandby) | `dc043cdf1a963980530c196cbdb35b0909583b43`（0.13.1，2026-12-31），未收录菜单栏应用、图片和部分文档 | BSD-3-Clause | 睡眠与唤醒 | `Info.plist` 增加 Arrow Lake-H（cpu-c5）的电源模块名称表 | 见下方“自行编译的成品” |
| `libfprint-synaptics/` | [libfprint](https://gitlab.freedesktop.org/libfprint/libfprint) 的 `libfprint/drivers/synaptics` | `e7d5dff00aec813df43ed8d13dcd5b5e6ee1ca9b`（2026-12-03） | LGPL-2.1-or-later，见 `COPYING` | 指纹 `06CB:00F9` 的协议参考 | 无；macOS 版程序在 `drivers/fingerprint/` | 不直接编译 |

## 自行编译的成品

成品在 `prebuilt/`，SHA-256 登记在 `tools/sources.json`；同一台电脑连续编译两次，结果逐字节相同。除有线网卡外默认都不启用。

| 成品 | 内容 | 构建方法 |
|---|---|---|
| `IntelMausiEthernet-3.1.0-b50f9d2-57a1.zip` | 有线网卡 | `tools/build_mausi.sh` |
| `ArlDmic-1.0.0-t14p.zip` | 麦克风的内核驱动、守护进程、CoreAudio 插件、诊断工具 | `tools/build_mic.sh` |
| `T14p-kexts.zip` | S0ixStandby、DeepIdleInputWake、ThinkBookHWPFix，以及本仓库自己写的 `drivers/npu`（T14pNPU） | `tools/build_kexts.sh` |

Intel 音频固件 `sof-mtl.ri` 不收录，安装时由 `fetch-firmware.sh` 从 SOF 官方发行版下载并核对哈希。

## 编译依赖（不收录）

| 项目 | 固定提交 | 许可证 | 说明 |
|---|---|---|---|
| [acidanthera/MacKernelSDK](https://github.com/acidanthera/MacKernelSDK) | `3f750085caa17ec3a7880f11c11bf4f48cd6a164` | APSL-2.0 | 内核头文件和 `libkmod.a`，不修改，编译时下载到 `.cache/` |
| [acidanthera/Lilu](https://github.com/acidanthera/Lilu) | 1.7.3（`05001c3997eb2d7f342ebf006068702732710e37`） | BSD-3-Clause | 只用头文件和插件入口代码，与 EFI 中的 Lilu 同版本 |

## 只记录、不收录

| 项目 | 原因 | 当前用法 |
|---|---|---|
| [Gsheep0729/ThinkBook-16Plus-255H-Hackintosh](https://github.com/Gsheep0729/ThinkBook-16Plus-255H-Hackintosh) | 只借鉴了 USB4 NHI 排除的匹配规则，没有复制文件 | `tools/build_efi.py` 的 `exclude_usb4_nhi()` |
| [Linux ivpu](https://github.com/torvalds/linux/tree/v6.18/drivers/accel/ivpu)（v6.18，GPL-2.0-only） | 目前只用到几个寄存器的偏移和含义，没有复制文件；开始移植上电流程时再收录 | `drivers/npu/T14pNPU.cpp` |
