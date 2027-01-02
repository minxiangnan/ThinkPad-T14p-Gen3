# 安装与回退

## 本机已经安装好 Tahoe

使用现有 Fanxiang F379Pro 引导盘，F12 进入 OpenCore，选 **Tahoe**。无需重装、刷镜像或更改内置盘。第一次只核对菜单耗时、选中 Tahoe 后到桌面的时间和基础显示。原版约 217 秒出现菜单，选中后约 45 秒到内核交接，见[实采摘要](../t14p-dump/tahoe-25G450-20270102.md)。确认多次正常启动后再做[独立图形实验](#安装显卡加速)。

本机 `windows/boot_usb.py` 只接受已核对的 E 盘这一个 F379Pro。它的第 2 分区是 FAT32 普通数据分区，没有标准 ESP。脚本核实物理设备序列号、GPT 磁盘与分区 GUID、卷序列号、类型和几何布局，拒绝内置盘及其他 USB。工作区构建前由 `tools/efi_history.py` 保存到 `EFI_Backups`。更新或恢复 U 盘时在 E 和独立 D 盘各保存一份快照，逐文件回读后发布。不会格式化或改动现有恢复镜像。

如本次测试无法引导，直接从 Windows 启动，接回原 U 盘并在项目根目录预演恢复。确认目标和快照无误后在同一命令末尾加 `--execute` 才写入。该路径只适用于 2027-01-02 此次实机备份。

```bash
python windows/boot_usb.py --restore D:/EFI_Backups/21RU/20270102-085513-591440Z-before-usb
```

## 重新安装前的准备

- **确认 BitLocker / 设备加密状态。** 采集时 C 盘和 D 盘都未受保护；若之后开启过，先备份恢复密钥，关闭安全启动后可能要求输入 48 位密钥。可在 <https://account.microsoft.com/devices/recoverykey> 查看。
- **不要改写已有的 Tahoe 或 Windows 内置盘。** 下文是另行准备外置测试盘的流程。用 128 GB 以上的外置 USB SSD，同时也最容易回退。
- **不要改动内置硬盘的 ESP。** OpenCore 只放在外置盘上。
- Windows 始终从 F12 菜单直接启动，不经 OpenCore，避免 macOS 的 ACPI 修改影响 Windows。

## BIOS 设置（F1）

不要在此时升级 BIOS：DSDT 补丁针对 R2WET44W (1.26)，升级后要重新采集并构建。

| 项目 | 设置 |
|---|---|
| Secure Boot | 启动前核实，OpenCore 测试需关闭 |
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

```bash
python3 -X utf8 -I -B hackctl.py init
python3 -X utf8 -I -B windows/build_offline.py --capture --check-only
python3 -X utf8 -I -B hackctl.py attempt new --gate G0 --hypothesis "本机原表匹配" --change "验证宿主采集"
python3 -X utf8 -I -B hackctl.py verify --gate G0 --apply
python3 -X utf8 -I -B hackctl.py promote
```

已有同机 `host-*` 快照时用 `--snapshot <目录>` 代替 `--capture`，只导入原始证据。第一次配置依赖时需联网；此部署入口要求本机已保存并核对 `state/smbios.json`，不自动换号。不同机型、固件或身份不匹配时先查原因，不要修改校验值硬过。

```bash
python3 -X utf8 -I -B windows/build_offline.py
python3 -X utf8 -I -B tools/preflight.py --package
bash tools/smoke_uefi.sh
```

最后一条可选，需要 Ubuntu 的 `qemu-system-x86 ovmf-generic dosfstools mtools`。用临时虚拟 USB 和临时 OVMF 变量区启动，不连接物理盘或网络，只查临时卷回读和 `dist/uefi-smoke-*/menu.ppm`。正式成品是 **`dist/EFI`**；`dist/T14p-21RU-safe-*/` 保存本次打包结果。机主授权公开的[部署目录](../deploy/21RU/)提供相同内容的 [ZIP](../deploy/21RU/T14p-21RU-Tahoe-EFI.zip)、SHA-256、完整 `config.plist` 和 `smbios.json`。本机重新检出时，确认 `state/smbios.json` 不存在后可从部署目录复制该文件；已有身份不覆盖。解压后将 `EFI` 文件夹和 `recovery_network.sh` 放在安装 U 盘对应 FAT32 卷根目录，不要套成 `EFI/EFI`。其中的身份只供这台机器使用，其他设备须自行生成。**单独的 EFI 只能启动引导器**，必须另备下述 Apple 恢复文件或完整安装介质；保留另一只可启动救援盘。

首装只使用外置 USB SSD。通用 `windows/efi.py` 的 Windows 原生磁盘后端尚未实现，前述本机专用工具只支持更新已有引导盘，无法安全识别磁盘时会拒绝执行。不要据此假定已修改实体 EFI 或生成快照。下文的离线助手仅在 Tahoe 内操作，不依赖 Windows 存储后端。

### 机载 RJ45 在线安装检查

插好网线，暂时断开 Wi-Fi、USB 网卡及其他网络。在 Recovery 的“实用工具 → 终端”执行 `ls /Volumes`，把示例卷名换为脚本所在的已挂载卷：

```bash
bash "/Volumes/T14P/recovery_network.sh"
```

脚本不依赖 Python，不重置 DHCP。按 PCI 设备、驱动、BSD 接口、物理链路、IPv4、默认路由和 Apple 软件目录 HTTPS 逐步检查。若地址为 `169.254.*`，先查网线和 DHCP。通过仅说明目录可达，还要实际选中外置 SSD，确认安装器开始下载。安装后可运行 `sudo bash tools/collect_macos.sh --wired` 连同网络结果采证；发生崩溃必须留存日志。

### 安装后可选的验收与回退

Windows 用 `python hackctl.py attempt new --gate G1 --hypothesis "安全版启动" --change "首次启动"` 建立单项实验。共享卷同步统一使用 `python windows/sync_state.py push|pull --shared <固定外置卷>/t14p/state`，先预演再显式加 `--execute`。Tahoe 上用本机仓库副本、Python 3 和 Xcode 命令行工具执行 `bash macos/scripts/build-probes.sh`；原始日志、私人身份、探针和 EFI 快照不随共享卷传递。

回 Windows 后用 `python windows/sync_state.py pull --shared <固定外置卷>/t14p/state`，核实报告与启动版本再 `python hackctl.py promote`。失败时 `python hackctl.py rollback --restore-workspace` 只恢复已有快照中的工作区文件，不写实体 ESP；图形实验回退使用下方助手。G3 必须实测内屏与 Metal。G7 用 `caffeinate -i bash macos/scripts/stress-test.sh --hours 168`，另记录编译、大量磁盘读写、视频会议、外接显示、网络长连接及无死机的使用情况；不可用短测或人工覆盖代替。

### 本机联网恢复盘

已在 Windows 工作区生成 `dist/T14p-21RU-Tahoe-25G450-Recovery.img` 和同名 `.img.sha256`。2 GiB 整盘镜像包含一个 200 MiB 的 FAT32 ESP，以及可见的 `T14P` 卷。后者包含 Apple 签名的 Intel BaseSystem、分块签名、网络诊断和带 Python 的 `T14p.zip`。Apple 文件仅本机使用，不进仓库。**图形助手可离线使用，恢复安装仍要联网下载系统**，安装器可能提供更新的版本。先接网线，检查版本再安装。

只在确认可以完全清空、没有既有 EFI 的独立 U 盘上使用整盘镜像。整盘写入会覆盖分区表，禁止选择内置盘、系统盘或外置 Tahoe SSD。若使用已有 ESP，必须走独立物理盘快照、逐文件回读及身份复核流程，不要直接覆盖。此处构建只生成文件，没有执行物理写盘。保留另一只基础引导盘以防实验时发生早期内核崩溃。

需要重建时，在准备机保留上一版成品后执行以下命令。Ubuntu WSL 需 Python 3.12+、gdisk、mtools 和 7zip，且本机 G0、身份、构建输出及已核验的部署包一致。

```bash
wsl.exe -d Ubuntu --exec python3 -I -B tools/recovery_image.py
```

工具按 [Apple 142-76409](https://swdist.apple.com/content/downloads/56/25/142-76409-A_12GDBACTIY/h1z8je5npxmtjlll9qr3pnc4gsm5b6dnmf/142-76409.English.dist) 固定位置读取 x86_64 组件，核对 DMG 和签名表 SHA-256，用 OpenCore 1.0.9 的官方 macrecovery 校验 Apple 签名及 140 块内容，最后核实系统版本并回读两个 FAT32 分区。不要复用旧目录 `.cache/tahoe-25g450` 中的 25G83 镜像。

### 在 T14p 上启动和重启

1. 接电源、安装 U 盘及目标 SSD。按 F12 选择安装 U 盘的 UEFI 项。安全版等待手动选择，首次选 `Install macOS Tahoe`，使用恢复盘时选带 `(dmg)` 的项目。跳过 OpenShell、Reset NVRAM、Toggle SIP 和 Windows。
2. 在磁盘工具中显示所有设备，按接口、型号和容量核对**外置目标 SSD**。只在可以清空的目标盘上选择 GUID 分区图、APFS，命名为 `Tahoe`。内置 UMIS 和安装 U 盘都要保留。退出磁盘工具，把系统安装到 `Tahoe`。
3. 安装期间保持两块盘连接。每次重启都按 F12 进同一份 OpenCore，有 `macOS Installer` 时优先选它，安装项消失后选 `Tahoe`。一直进入最初安装界面通常是重复选了 U 盘安装项。
4. 进入桌面后先按下文禁用睡眠、留存日志。安全版仍需安装 U 盘引导。确认多次启动通过后，再将同一份 EFI 复制到外置 SSD 自己的 EFI 分区，保留 U 盘作为退路。

### 重新构建与回退

默认读取仓库中的 `t14p-dump/acpi`。目录缺失且省略 `--acpi` 时会使用 BIOS 1.26 的应急 MADT，跳过 DSDT 核对。正式安装请显式指定实机固件目录。

构建器先在临时目录里校验全部所选版本，再把旧版移到打印出的 `dist/previous-*/`，不再发布并行版本。已有身份时使用 `--local-identity` 复用。本地保留旧版备份；当前部署版及本机身份同步到 `main` 的 `deploy/21RU/`。回退时复制备份目录里的整个 `EFI` 文件夹。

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

首启保持 UEFIGraphicsFB、完整 SIP 和原有 AMFI 检查。五个 XeGfx 驱动已在同一份 EFI 中，默认全部关闭。只进入基础桌面无需运行图形安装命令。确认本机多次正常进入桌面、已经禁用睡眠、保留独立可启动的救援盘后再单独试验。**25G450 上直接注入五个驱动、Metal 加速、黑屏自动回退均待本机实测。**

1. 保持引导 U 盘与 Tahoe SSD 连接，把现有 `T14P-TAHOE` 卷（新恢复镜像为 `T14P`）的 `T14p.zip` 复制到桌面，双击解压并打开 `T14p.app`。公开部署包也可在 Tahoe 直接解压。Windows 解压可能丢失执行权限。助手自带 Intel Python 3.13，无需安装开发工具或联网。应用未经 Apple 公证，若系统阻止启动，先核实包与来源，不要关闭系统保护来绕过提示。
2. 助手核验组件、本机 UUID、同节点 `8086:7D51`、25G450 及 G1 基础桌面，成功后报告保存在 `~/Library/Logs/T14p/`。关闭窗口保持原状。全新系统不会自动执行外部卷上的程序。
3. 选择 **启用实验加速** 并通过系统管理员授权。助手以 `--execute --experimental-25G450` 启动 Python 事务，定位唯一独立 USB 引导盘，拒绝系统所在盘、未知组合及旧版 AuxKC 安装。先将完整 EFI 复制到 Tahoe 数据卷并回读，再部署 `/Library/GPUBundles`、重签 Metal 插件并安装看门狗。最后只替换同一 ESP 的 `OC/config.plist`。**此操作从下次启动起放宽 SIP 和 AMFI**。保存工作，从同一 U 盘重启。助手不改内核集合、不设置睡眠策略、不自动重启。
4. 再打开助手可选 **恢复基础显示**。回退会保存实验 EFI，核对原快照、目录清单和磁盘身份，再恢复配置并移走本次安装的文件。版本变化时先回退，再用对应版本的交付物复测。基础启动恢复后复核 SIP 和启动参数。持续翻转仍需配合 G3 内屏 3072×1920、实测约 120 Hz、Metal 像素回读及人工检查。

约 180 秒未看到同一 WindowServer 连续两次翻转增长，看门狗会尝试运行 `tools/collect_macos.sh` 并回退，**不会强制重启**。记录在 `/Library/Application Support/T14pGraphics/EFI_Backups/trial-*/`，原快照在 `before/EFI`，采集日志在 `runtime/t14p-logs/`。引导盘被拔走、身份不一致、磁盘权限不足或内核在 launchd 前卡死时，自动回退无法保证。请用救援盘引导，留存崩溃日志，移除额外的救援盘后连接原引导盘，打开助手恢复，未查明原因前不要反复试启。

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
| 4 | `sleep` | 睡眠与唤醒，仅在图形验收后单独验证 | `sudo bash tools/sleep_macos.sh enable`，先测 1 到 2 分钟的短睡眠 |
| 5 | `npu` | 只读探测，不提供 AI 加速 | `ioreg -l -w0 \| grep T14pNPU`，把结果发回来 |
| 6 | `sensors` | SMCProcessor 的 CPU 传感器 | 单独检查温度读数和持续编译，记录是否出现内核异常 |

指纹和红外摄像头不需要改 EFI：

- 指纹：见 [drivers/fingerprint](../drivers/fingerprint/README.md)。
- 红外摄像头：运行 `tools/build_ircam.sh`，再运行 `dist/ircam/t14p-ircam info` 和 `dist/ircam/t14p-ircam capture ~/Desktop/ir`。画面可能拍到人脸，不要提交到仓库。

这两个程序要在 T14p 上编译，需先安装命令行工具（`xcode-select --install`）。

## 回退

关机并拔掉外置盘，在 BIOS 中恢复 Secure Boot，即回到原来的 Windows。
