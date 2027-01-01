# 安装与回退

## 动手之前

- **确认 BitLocker / 设备加密状态。** 采集时 C 盘和 D 盘都未受保护；若之后开启过，先备份恢复密钥，关闭安全启动后可能要求输入 48 位密钥。可在 <https://account.microsoft.com/devices/recoverykey> 查看。
- **不要装到内置硬盘。** 检测时 C 盘剩 20.33 GB、D 盘剩 24.13 GB，空间不够。用 128 GB 以上的外置 USB SSD，同时也最容易回退。
- **不要改动内置硬盘的 ESP。** OpenCore 只放在外置盘上。
- Windows 始终从 F12 菜单直接启动，不经 OpenCore，避免 macOS 的 ACPI 修改影响 Windows。

## BIOS 设置（F1）

不要在此时升级 BIOS：DSDT 补丁针对 R2WET44W (1.26)，升级后要重新采集并构建。

| 项目 | 设置 |
|---|---|
| Secure Boot | 现为开启，需关闭（测试结束可恢复） |
| VMD（如果有） | 关闭前先确认 Windows 没有使用它，否则 Windows 会无法启动 |
| VT-d / Kernel DMA Protection | 先保持默认，EFI 已移除 DMAR；卡在内核交接时再关 |
| Ethernet LAN | 开启，便于安装时联网 |
| 安全芯片 TPM | 保持开启，不要清除 |

## 装哪个版本

Apple 目前最新是 26.7.5，但无线、蓝牙和显卡驱动的作者都只在 **26.7.3（25G342）** 上验证过。建议第一次先装 26.7.3，逐项跑通后再升级；两个版本都能用 `softwareupdate --fetch-full-installer --full-installer-version` 下载。

## 制作外置盘

1. 外置盘用 GPT：一个 1 GB 以上的 FAT32 分区，其余留给 macOS。**抹盘前核对磁盘编号。**
2. 构建 EFI，把 `dist/EFI` 整个文件夹复制到 FAT32 分区根目录：

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios
   ```

3. 下载恢复镜像。OpenCore 包内的 `Utilities/macrecovery` 提供 `macrecovery.py` 和各版本参数（`recovery_urls.txt`），把得到的 `com.apple.recovery.boot` 放到 FAT32 分区根目录。
   恢复镜像安装需要联网：有线和 BE201 都还未验证，优先使用完整的 Tahoe 安装盘，或准备 USB 网卡。
4. F12 选择外置盘启动。

默认读取仓库中的 `t14p-dump/acpi`。目录缺失且省略 `--acpi` 时会使用 BIOS 1.26 的应急 MADT，跳过 DSDT 核对。正式安装请显式指定实机固件目录。

构建器先在临时目录里校验全部所选版本，再把旧版移到打印出的 `dist/previous-*/`，保留未请求的版本。已有私人身份时，省略 `--smbios` 的预览会放到 `dist/preview/`。所有备份都随同私人身份留在本机。回退时复制备份目录里的整个 `EFI` 文件夹。

## 失败时要留下什么

见 [日志与排错](DEBUG.md)。

| 停在 | 先查 |
|---|---|
| OpenCore 菜单之前 | 安全启动是否关闭、EFI 路径是否正确 |
| `EXITBS:START` 之后无输出 | DMAR、Booter 设置、VT-d |
| CPU 启动或 `LAPIC` 附近 | 是否用了本机 `apic.dat` 构建 |
| `Waiting for root device` | USB 接口，换另一个口；日志里七条 DSDT 补丁是否都已应用 |
| 有日志但黑屏 | UEFIGraphicsFB |

## 进入系统后

图形和 S0ix 适配完成前，先禁止睡眠，避免合盖后无法唤醒：

```bash
sudo pmset -a disablesleep 1 sleep 0 displaysleep 0 standby 0 hibernatemode 0
```

## 安装显卡加速

先用安全版完成路线图的阶段 1。**首次安装时跳过本节**。XeGfx 组合的参考记录到 26.7.3，脚本默认只允许 25G342。26.7.5 的辅助内核集合、显示插件和回退仍需验证，首装保留完整 SIP 和普通显示。

1. 准备一个单独的 FAT32 U 盘，放入安全版 `dist/EFI`，并确认能用它启动。之后出问题就靠它。
2. 生成三份 EFI。脚本会沿用上次的序列号：

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios --graphics
   ```

3. 把外置盘上的 EFI 换成 `dist/EFI-setup`（放到分区后文件夹名必须是 `EFI`），启动后在 T14p 上运行：

   ```bash
   sudo bash tools/graphics_macos.sh install
   ```

   脚本会下载约 140 MB 的组件并核对哈希，中途失败会自动撤销。
4. 关机，把 EFI 换成 `dist/EFI-graphics` 再启动。看门狗进入用户态后才开始计时，约 180 秒内未观察到同一 WindowServer 的翻转计数持续增长，会尝试卸载组件，成功后重启。使用安全版回退。如果内核卡死或无法进入用户态，直接用备用 U 盘启动。卸载失败时用过渡版运行 `sudo bash tools/graphics_macos.sh uninstall`。

加速版会放宽 SIP 并关闭 AMFI 检查。安装脚本还会禁止睡眠；卸载时不会改回，适配 S0ix 之前应保持这样。

## 逐项启用可选功能

前提：对应的基础硬件已经稳定。**一次只启用一项**，用至少一天没有问题再加下一项。这些功能都还没有在 T14p 上验证过。

`--features` 会另外生成 `dist/EFI-test`，原来的三份 EFI 不变；出问题就换回原来的。已装好显卡加速时，加上 `--graphics`，测试版会以加速版为基础。例如启用麦克风：

```bash
python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios --features mic
```

| 顺序 | 功能 | 作用 | 启动后要做的 |
|---|---|---|---|
| 1 | `usbmap` | 定制 USB 端口 | 构建前先在 T14p 上运行 `python3 tools/usbmap_macos.py` |
| 2 | `mic` | 内置麦克风 | `sudo bash tools/mic_macos.sh install` |
| 3 | `hwp` | 解除 CPU 频率限制 | 用 `sysctl debug.arlhwp.status` 查看；`sudo sysctl debug.arlhwp.enable=0` 可立即关闭 |
| 4 | `sleep` | 睡眠与唤醒，必须同时用 `--graphics` | `sudo bash tools/sleep_macos.sh enable`，先测 1 到 2 分钟的短睡眠 |
| 5 | `npu` | 只读探测，不提供 AI 加速 | `ioreg -l -w0 \| grep T14pNPU`，把结果发回来 |

指纹和红外摄像头不需要改 EFI：

- 指纹：见 [drivers/fingerprint](../drivers/fingerprint/README.md)。
- 红外摄像头：运行 `tools/build_ircam.sh`，再运行 `dist/ircam/t14p-ircam info` 和 `dist/ircam/t14p-ircam capture ~/Desktop/ir`。画面可能拍到人脸，不要提交到仓库。

这两个程序要在 T14p 上编译，需先安装命令行工具（`xcode-select --install`）。

## 回退

关机并拔掉外置盘，在 BIOS 中恢复 Secure Boot，即回到原来的 Windows。
