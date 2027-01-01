# 第三方代码

凡是需要在本项目里修改或自行编译的他人代码，都放在这个目录，每个项目一个子目录，并在下表登记。规则见 [AGENTS.md](../AGENTS.md)。

| 目录 | 来源 | 固定提交 | 许可证 | 用途 | 我们的改动 | 成品与构建方法 |
|---|---|---|---|---|---|---|
| `IntelMausiEthernet/` | [Mieze/IntelMausiEthernet](https://github.com/Mieze/IntelMausiEthernet) | `b50f9d21837874d58592b9fcf7d06b68688c89af`（3.1.0，2026-11-13） | GPL-2.0，另含 APSL 文件；见目录内 `gpl.txt`、`APPLE_LICENSE` | 有线网卡 I219-V `8086:57A1`；上游发行版 3.0.1 不支持这个 ID | 无，源码与上游一致 | `tools/build_mausi.sh` → `prebuilt/IntelMausiEthernet-3.1.0-b50f9d2.zip` |
| `Airportitlwm-BE201/` | [wqhqq1/Airportitlwm-BE201](https://github.com/wqhqq1/Airportitlwm-BE201) | `b71049cf1a650f2a2fce6bfa5f4e2830f0dff50a`（2026-11-16） | 各组件自带 GPL-2.0 等许可证，Intel 固件另有许可；仓库无整体许可证，作者同意公开收录（由机主确认） | BE201 Wi-Fi `8086:7740` 与蓝牙 `8087:0037` | 无，源码与上游一致 | 目前使用作者发布的 Tahoe 成品，构建时核对 SHA-256；源码用于后续修复，入口为 `wifi/airportbz/scripts/build-tahoe-macos.sh` 和 `bluetooth/` 下各 `build.py`（尚未在本项目中编译过） |

## 编译依赖（不收录）

| 项目 | 固定提交 | 许可证 | 说明 |
|---|---|---|---|
| [acidanthera/MacKernelSDK](https://github.com/acidanthera/MacKernelSDK) | `3f750085caa17ec3a7880f11c11bf4f48cd6a164` | APSL-2.0 | 内核头文件和 `libkmod.a`，不修改，编译时下载到 `.cache/` |

## 只记录、不收录

| 项目 | 原因 | 当前用法 |
|---|---|---|
| [Gsheep0729/ThinkBook-16Plus-255H-Hackintosh](https://github.com/Gsheep0729/ThinkBook-16Plus-255H-Hackintosh) | 只借鉴了 USB4 NHI 排除的匹配规则，没有复制文件 | `tools/build_efi.py` 的 `exclude_usb4_nhi()` |
