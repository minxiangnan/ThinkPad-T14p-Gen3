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

2027-01-01 用 Apple 的 `softwareupdate --list-full-installers` 确认当前最新正式版为 **Tahoe 26.7.5（25G450）**。安装前以 Apple 当日列表为准。若有更新，先核对 BE201 无线与蓝牙、SimpleHDA 和 XeGfx 的支持记录。当前首装使用安全版，普通显示、SIP 开启、睡眠驱动关闭。

## 制作外置盘

准备一只可以清空的 32 GB 以上安装 U 盘和一块 128 GB 以上的外置目标 SSD。先只接安装 U 盘。备好有线网络和 USB 键鼠，尽量直连机身接口。

### 首选完整安装盘

1. 在准备电脑上打开“磁盘工具 → 显示所有设备”，按容量和型号确认安装 U 盘，抹为 GUID 分区图、Mac OS 扩展（日志式），卷名 `T14PUSB`。以下命令会清空此卷。已有完整安装器时直接运行第二条。

   ```bash
   softwareupdate --fetch-full-installer --full-installer-version 26.7.5
   sudo "/Applications/Install macOS Tahoe.app/Contents/Resources/createinstallmedia" --volume /Volumes/T14PUSB
   ```

2. 等待出现 `Install media now available`，运行 `diskutil list`。按安装卷名、容量、USB 连接确认其所在物理盘和同盘 EFI 分区。部分电脑会把正在运行的系统盘也列为 external。用 `diskutil info diskN` 核对后，将 `diskNs1` 替换为安装 U 盘实际的 EFI 分区号。

   ```bash
   sudo diskutil mount diskNs1
   diskutil info diskNs1
   ```

3. 在仓库根目录操作。已有本次生成的私人安全版 `dist/EFI` 时跳过构建。按上一步的 Mount Point 打开 U 盘 EFI 分区，把整个 `dist/EFI` 文件夹复制到分区根目录，确保路径是 `EFI/BOOT/BOOTx64.efi` 和 `EFI/OC/config.plist`。用 `⌘⇧.` 确认 `EFI/BOOT/.contentVisibility` 也复制成功。将 `tools/collect_macos.sh` 放入分区根目录下的 `tools/` 方便排错。

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --smbios
   ```

4. 弹出前逐文件核对，包括隐藏文件。把下面的 `/Volumes/EFI` 换成上一步确认的 U 盘 EFI 挂载点。出现“EFI 校验通过”后弹出整个安装盘。若有文件缺失或校验失败，按提示重新复制后再检查。

   ```bash
   # 从仓库根目录运行。两侧以各自的 EFI 父目录为基准，相对路径包含 BOOT 和 OC。
   (
     set -o pipefail
     (cd dist && find EFI -type f -exec shasum -a 256 {} +) |
       (cd "/Volumes/EFI" && shasum -a 256 -c --quiet --strict -) &&
       echo 'EFI 校验通过'
   )
   ```

### 本机 Windows 与 WSL 部署

仅用于当前 21RUA001CD、R2WET44W。物理设备证据来自 Windows，不从 WSL 猜测硬件。以下操作在仓库根目录执行，不分区、不挂载 ESP。首次初始化才运行第一组；本机已有通过的 G0 时直接跳到第二组。不要覆盖已有状态或删除私人身份。

```powershell
python -X utf8 -I -B hackctl.py init
python -X utf8 -I -B windows/build_offline.py --capture --check-only
python -X utf8 -I -B hackctl.py attempt new --gate G0 --hypothesis "本机原表匹配" --change "验证宿主采集"
python -X utf8 -I -B hackctl.py verify --gate G0 --apply
python -X utf8 -I -B hackctl.py promote
```

已有同机 `host-*` 快照时用 `--snapshot <目录>` 代替 `--capture`，只导入原始证据。第一次配置依赖时需联网；此部署入口要求本机已保存并核对 `state/smbios.json`，不自动换号。不同机型、固件或身份不匹配时先查原因，不要修改校验值硬过。

```powershell
python -X utf8 -I -B windows/build_offline.py
python -X utf8 -I -B tools/preflight.py --package
wsl.exe -d Ubuntu --exec /bin/bash tools/smoke_uefi.sh
```

最后一条可选，需要 Ubuntu 的 `qemu-system-x86 ovmf-generic dosfstools mtools`。用临时虚拟 USB 和临时 OVMF 变量区启动，不连接物理盘或网络，只查日志和 `dist/uefi-smoke-*/menu.ppm`。正式成品是 **`dist/EFI`**；`dist/T14p-21RU-safe-*/` 保存本次打包结果。机主授权公开的[部署目录](../deploy/21RU/)提供相同内容的 [ZIP](../deploy/21RU/T14p-21RU-Tahoe-EFI.zip)、SHA-256、完整 `config.plist` 和 `smbios.json`。本机重新检出时，确认 `state/smbios.json` 不存在后可从部署目录复制该文件；已有身份不覆盖。解压后将 `EFI` 文件夹和 `recovery_network.sh` 放在安装 U 盘对应 FAT32 卷根目录，不要套成 `EFI/EFI`。其中的身份只供这台机器使用，其他设备须自行生成。**单独的 EFI 只能启动引导器**，必须另备下述 Apple 恢复文件或完整安装介质；保留另一只可启动救援盘。

首装只使用外置 USB SSD。`windows/install-efi.ps1 -DiskNumber <核对过的外置盘号> -SourceEfi dist/EFI` 默认只预检，不制作 Apple 恢复盘。仅在明确核实目标盘、具备备份和救援介质后才使用预演命令中的 `-ExpectedTarget <摘要> -Execute`。正式执行重新核对磁盘唯一标识、磁盘 GUID 和 ESP GUID；拒绝 Disk 0、系统盘、非 USB、非 GPT 和已有任何 EFI 目录的目标。只向尚无 EFI 目录的外置 ESP 暂存、回读并改名，不用于覆盖升级。切勿向 Windows ESP 写入。

### 机载 RJ45 在线安装检查

插好网线，暂时断开 Wi-Fi、USB 网卡及其他网络。在 Recovery 的“实用工具 → 终端”执行 `ls /Volumes`，把示例卷名换为脚本所在的已挂载卷：

```bash
bash "/Volumes/T14P/recovery_network.sh"
```

脚本不依赖 Python，不重置 DHCP。按 PCI 设备、驱动、BSD 接口、物理链路、IPv4、默认路由和 Apple 软件目录 HTTPS 逐步检查。若地址为 `169.254.*`，先查网线和 DHCP。通过仅说明目录可达，还要实际选中外置 SSD，确认安装器开始下载。安装后可运行 `sudo bash tools/collect_macos.sh --wired` 连同网络结果采证；发生崩溃必须留存日志。

### 安装后可选的验收与回退

Windows 用 `python hackctl.py attempt new --gate G1 --hypothesis "安全版启动" --change "首次启动"` 建立单项实验。只有准备了唯一的外置 `T14P-SHARED` exFAT 卷才使用 `windows/sync-state.ps1 -Push`，先备份，两端轮流运行。Tahoe 上用本机仓库副本、Python 3 和 Xcode 命令行工具执行 `bash macos/scripts/build-probes.sh`，`python3 macos/install_agents.py` 只检查模板；加 `--install` 才安装三个用户登录任务，不安装第二套系统看门狗。原始日志、私人身份、探针和 EFI 快照不随共享卷传递。

回 Windows 后 `windows/sync-state.ps1 -Pull`，核实报告与启动版本再 `python hackctl.py promote`。失败时 `python hackctl.py rollback --restore-workspace` 只恢复已有快照中的工作区文件，不写实体 ESP；首次失败无快照时使用救援盘。G3 必须实测内屏与 Metal。G7 用 `caffeinate -i bash macos/scripts/stress-test.sh --hours 168`，另记录编译、大量磁盘读写、视频会议、外接显示、网络长连接及无死机的使用情况；不可用短测或人工覆盖代替。

### 备用联网恢复盘

原准备机上的 `dist/T14p-Tahoe-25G450-Recovery.img`（当前 Windows 工作区不随仓库提供）是 2 GiB 的整盘镜像，含私人 EFI、Apple 恢复环境和日志采集脚本。用镜像写入工具把它写到单独的空白 U 盘，写入会覆盖该盘。也可在空白 FAT32 U 盘根目录直接复制 `dist/EFI` 和 `dist/com.apple.recovery.boot` 两个文件夹，预留至少 2 GiB。恢复安装需要联网下载系统，开始前确认能联网，优先插网线。

镜像含有私人 SMBIOS，只保存在准备电脑，普通 EFI 构建不会同步重写它。更新 EFI 后请重新复制完整的 EFI 文件夹。Apple 恢复服务器的 `latest` 请求有时返回较早的恢复版本，此次使用完整安装器中经 Apple 签名分块校验的 x86_64 BaseSystem 和配套 chunklist。

### 在 T14p 上启动和重启

1. 接电源、安装 U 盘及目标 SSD。按 F12 选择安装 U 盘的 UEFI 项。安全版等待手动选择，首次选 `Install macOS Tahoe`，使用恢复盘时选带 `(dmg)` 的项目。跳过 OpenShell、Reset NVRAM、Toggle SIP 和 Windows。
2. 在磁盘工具中显示所有设备，按接口、型号和容量核对**外置目标 SSD**。只在可以清空的目标盘上选择 GUID 分区图、APFS，命名为 `Tahoe`。内置 UMIS 和安装 U 盘都要保留。退出磁盘工具，把系统安装到 `Tahoe`。
3. 安装期间保持两块盘连接。每次重启都按 F12 进同一份 OpenCore，有 `macOS Installer` 时优先选它，安装项消失后选 `Tahoe`。一直进入最初安装界面通常是重复选了 U 盘安装项。
4. 进入桌面后先按下文禁用睡眠、留存日志。安全版仍需安装 U 盘引导。确认多次启动通过后，再将同一份 EFI 复制到外置 SSD 自己的 EFI 分区，保留 U 盘作为退路。

### 重新构建与回退

默认读取仓库中的 `t14p-dump/acpi`。目录缺失且省略 `--acpi` 时会使用 BIOS 1.26 的应急 MADT，跳过 DSDT 核对。正式安装请显式指定实机固件目录。

构建器先在临时目录里校验全部所选版本，再把旧版移到打印出的 `dist/previous-*/`，保留未请求的版本。已有私人身份时，省略 `--smbios` 的预览会放到 `dist/preview/`。本地保留旧版备份；当前部署版及本机身份同步到 `main` 的 `deploy/21RU/`。回退时复制备份目录里的整个 `EFI` 文件夹。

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

先用安全阶段完成路线图的阶段 1。**首次安装时跳过本节**。XeGfx 组合的参考记录到 26.7.3，脚本默认只允许 25G342；当前实机是 26.7.5 / 25G450，必须显式实验放行，不能写成已修复。

仓库只维护一个 `dist/EFI`。每次改动前，在 Windows 管理员 PowerShell 中执行外置 ESP 备份；这一步失败就不要继续：

```powershell
powershell -ExecutionPolicy Bypass -File windows\backup-efi.ps1 -DiskNumber 1 -Execute
```

1. 用 `--graphics-stage setup` 更新唯一的 `dist/EFI`，预检后同步到外置 ESP，重启进入桌面：

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --local-identity --graphics-stage setup
   ```

2. 在 setup 阶段启动后安装组件。25G450 必须明确承认是未验证实验：

   ```bash
   sudo bash tools/graphics_macos.sh install
   # 25G450 实验才使用：sudo env T14P_EXPERIMENTAL=1 bash tools/graphics_macos.sh install
   ```

   脚本会下载约 140 MB 的组件并核对哈希；中途失败会自动撤销用户态文件。安装前后都保留 E 盘快照。
3. 组件安装成功后，回 Windows/WSL 再备份一次，用同一份 EFI 切换到 graphics 阶段：

   ```bash
   python3 tools/build_efi.py --acpi t14p-dump/acpi --local-identity --graphics-stage graphics
   ```

   同步 `dist/EFI` 到外置 ESP 后重启。看门狗进入用户态后约 180 秒内检查同一 WindowServer 的翻转计数；失败则关机，使用 E 盘历史快照恢复：

   ```powershell
   powershell -ExecutionPolicy Bypass -File windows\restore-efi.ps1 -DiskNumber 1 -Snapshot E:\EFI_Backups\external-esp\<指纹>\<时间> -ExpectedTarget <指纹> -Execute
   ```

   加速阶段会放宽 SIP 并关闭 AMFI；安装脚本还会禁止睡眠。恢复 EFI 后仍要用 setup 阶段启动并运行 `sudo bash tools/graphics_macos.sh uninstall` 清理组件。

## 逐项启用可选功能

前提：对应的基础硬件已经稳定。**一次只启用一项**，用至少一天没有问题再加下一项。这些功能都还没有在 T14p 上验证过。

`--features` 直接更新唯一的 `dist/EFI`；启用前先备份当前 EFI。例如启用麦克风：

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
| 6 | `sensors` | SMCProcessor 的 CPU 传感器 | 单独检查温度读数和持续编译，记录是否出现内核异常 |

指纹和红外摄像头不需要改 EFI：

- 指纹：见 [drivers/fingerprint](../drivers/fingerprint/README.md)。
- 红外摄像头：运行 `tools/build_ircam.sh`，再运行 `dist/ircam/t14p-ircam info` 和 `dist/ircam/t14p-ircam capture ~/Desktop/ir`。画面可能拍到人脸，不要提交到仓库。

这两个程序要在 T14p 上编译，需先安装命令行工具（`xcode-select --install`）。

## 回退

关机并拔掉外置盘，在 BIOS 中恢复 Secure Boot，即回到原来的 Windows。
