# 第三方代码

凡是需要在本项目里修改或自行编译的他人代码，都放在这个目录，每个项目一个子目录，并在下表登记。规则见 [AGENTS.md](../AGENTS.md)。

| 目录 | 来源 | 固定提交 | 许可证 | 用途 | 我们的改动 | 成品与构建方法 |
|---|---|---|---|---|---|---|
| `IntelMausiEthernet/` | [Mieze/IntelMausiEthernet](https://github.com/Mieze/IntelMausiEthernet) | `b50f9d21837874d58592b9fcf7d06b68688c89af`（3.1.0，2026-11-13） | GPL-2.0，另含 APSL 文件；见目录内 `gpl.txt`、`APPLE_LICENSE` | 有线网卡 I219-V `8086:57A1`；上游发行版 3.0.1 不支持这个 ID | 无，源码与上游一致 | `tools/build_mausi.sh` → `prebuilt/IntelMausiEthernet-3.1.0-b50f9d2.zip` |

## 编译依赖（不收录）

| 项目 | 固定提交 | 许可证 | 说明 |
|---|---|---|---|
| [acidanthera/MacKernelSDK](https://github.com/acidanthera/MacKernelSDK) | `3f750085caa17ec3a7880f11c11bf4f48cd6a164` | APSL-2.0 | 内核头文件和 `libkmod.a`，不修改，编译时下载到 `.cache/` |

## 只记录、不收录

| 项目 | 原因 | 当前用法 |
|---|---|---|
| [wqhqq1/Airportitlwm-BE201](https://github.com/wqhqq1/Airportitlwm-BE201) | 仓库没有给出整体许可证，未确认可否再分发 | 构建时从作者的 Release 下载并核对 SHA-256 |
| [Gsheep0729/ThinkBook-16Plus-255H-Hackintosh](https://github.com/Gsheep0729/ThinkBook-16Plus-255H-Hackintosh) | 只借鉴了 USB4 NHI 排除的匹配规则，没有复制文件 | `tools/build_efi.py` 的 `exclude_usb4_nhi()` |
