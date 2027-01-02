# 路线图

目标系统：macOS Tahoe。验收标准是主力机 7×24 稳定，见 [AGENTS.md](../AGENTS.md)。
一次只改一项；每项要有实测证据（日志、`ioreg` 或 `kextstat` 输出）才标记完成。

## 阶段 0：采集（完成）

- [x] 在 T14p 运行 Python 硬件采集入口（BIOS R2WET44W 1.26）
- [x] MADT 确实只有 x2APIC 条目：48 项，转换为 14 个可用核心
- [x] DSDT 确实用 `PCHS` 条件隐藏 XHCI / I2C / 声卡 / 网卡：三处，连同端口数量、寄存器基址和触控板方法共七条补丁
- [x] PCI ID：核显 `7D51`、BE201 `7740`、I219-V `57A1`、声卡 `7728`、I2C `7778`–`7779`
- [x] ALC257 `10EC:0257`、触控板 `ELAN0676`、蓝牙 `8087:0037`

## 阶段 1：能启动、能安装（现在）

以下各项都以 T14p 实测为准。首次使用[完整安装盘和安全版 EFI](INSTALL.md#首选完整安装盘)。

- [x] OpenCore 菜单出现，旧配置约 217 秒。关闭屏幕、文件调试输出及固件报告后待复测
- [x] Tahoe 26.7.5 报告 14 个物理核与逻辑核
- [x] 2027-01-02：本机 Windows 实采 G0 通过，WSL 生成私人安全版，Windows 独立重建 158 个文件一致。WSL 的 QEMU 10.2.1 + OVMF 从临时 FAT32 USB 进入 OpenCore 1.0.9 菜单（`Showing menu`），未带 Apple 镜像，未启动 XNU。
- [ ] 机载 I219-V：在真实 Recovery 核实 `8086:57A1 → IntelMausi → enN`，插线获取地址、核实默认路由和 Apple HTTPS，再观察安装器实际下载
- [ ] 进入恢复界面，键盘、小红点、USB 可用
- [x] 机主已装到独立的 512 GB 内置盘并进入桌面，见[实采摘要](../t14p-dump/tahoe-25G450-20270102.md)。当前为软件合成，外置 SSD 安装路径未实测。

### 模拟启动记录

本次实测前的工程检查使用 QEMU 10.2.1、OVMF、临时 USB 和 25G450。默认 TCG CPU 报告频率为零，在 OpenCore 的 CPU 补丁中触发除零断言。虚拟 CPU 改为 Haswell-noTSX 并隐藏 hypervisor 位后，原调试配置注入 25 项扩展并进入 XNU，重现下文的 `processor 0 already booted`。两次都在可运行日志脚本前停止。实机日志记录 3686 MHz，Tahoe 报告 14 核，不为模拟器改动实机 ACPI。静默配置另用临时空白 USB 验证菜单，画面与原调试配置逐字节相同。

2027-01-01 用 Alpine 3.22 的 ACPICA 20230628-r0（`iasl` 和 `acpiexec`）加载 BIOS 1.26 的 DSDT、原厂 SSDT 和安全版附加表。在模拟的 Darwin 接口下，`PR00` 至 `PR13` 与 `CP00` 至 `CP13` 的 `_UID` 逐对相同，后者的 `_STA` 均返回 `0x0F`。

采集文件缺少固件运行时内存值。全零模拟时原表与补丁版均有 14 处 XHCI 端口引用找不到对象。按原厂 SSDT 的引用设置模拟输入 `PU2C=10`、`PU3C=2`、`CWFC=1`、`GBES=1` 后，安全版和可选睡眠版均可加载，HS01、HS10、SS01、SS02 的地址分别为 1、10、13、14。GLAN、CNVW、HDAS、I2C0 的地址与采集记录一致。以上输入只用于检查条件分支，真机继续读取固件提供的值。

QEMU 10.0.0、TCG、OVMF 测试使用空白 SMBIOS 身份，日志、串口和屏幕截图保留在本机。早期崩溃时尚未进入可执行采集脚本的系统。

- **虚拟 USB 启动菜单**。使用恢复服务器返回的 26.6.2，复现了自动选择 `BOOTx64.efi` 导致的 `Already started`。隐藏自身入口并取消首装倒计时后，OpenCore 1.0.9 加载六个 UEFI 驱动，手动选择同盘的 `T14P (dmg)` 后进入镜像中的 `boot.efi`。
- **26.7.5（25G450）虚拟 USB 恢复盘**。从完整安装器提取 x86_64 BaseSystem，核对 Apple 签名和 140 个分块。逐文件读回 FAT32 镜像后，仅清空副本的私人身份。手选 `T14P (dmg)`，OpenCore 读出的 SHA-256 与原文件相同，通过签名检查并加载 APFS 驱动。25 项驱动注入成功，串口记录 `HANDOFF TO XNU`。Darwin 25.6.0 随后在 `_processor_boot` 路径发生内核崩溃。
- **25G450 恢复环境对照**。用虚拟 SATA 盘直接挂载同一 BaseSystem 的 APFS，4 GB 内存、单 vCPU，按下文调整虚拟机副本。25 项驱动同样注入成功，屏幕显示 `hello from launchd` 和 `BaseSystem environment starting`。恢复服务 `recoveryosd` 运行后报告找不到外层镜像设备信息并尝试建立 Aqua 会话。实体 USB 引导、图形安装界面、外置盘安装和重启仍待实测。

对照试验中，QEMU 原有的 `Processor (C000)` 与 `SSDT-PLUG-ALT` 重复声明 CPU 0，触发 `processor 0 already booted`。临时关闭该表后又在 `xcpm_idle` 出现异常。T14p BIOS 1.26 的固件使用 `ACPI0007` 设备。最终模拟仅在虚拟机副本中将 C000 改为该设备类型，并使用 `cpus=1` 匹配单 vCPU。实机 EFI 保留 PLUG-ALT 与 14 核配置，仍需核对所有核心上线。

模拟中还出现过计时器路径异常，其中一次调用栈涉及 SMCProcessor，原因待查。先将 CPU 传感器移到 `--features sensors`，保留 VirtualSMC 和电池插件。另有 `IOUSBHostFamily` 找不到 `AppleUSBHostPlatformProperties` 的提示，随后虚拟 USB 键盘枚举成功。真机需验证两个 XHCI 控制器及安装过程中的持续读写。

## 阶段 2：日用硬件

参考仓库没有做好的部分在这里继续，“已准备”指已放进 EFI、等待实测。

- [ ] 有线 `57A1`（已准备）：255H 仓库只做到驱动接管、没有插线测试；这里改用上游完整支持的源码
- [ ] Wi-Fi（已准备）：255H 仓库有延迟抖动，需测延迟、吞吐、睡眠后重连、7 天长连接；AWDL 已关闭
- [ ] 蓝牙 `0037`（已准备）：255H 仓库固件已加载但控制器仍不可用；这里换用 BE201 专用的成套驱动
- [ ] 扬声器（已准备）：`alcid=18` 无声时依次试 `alcid=100`、`97`、`96`，一次只换一个；再测耳机孔
- [ ] 触控板 `ELAN0676`（已准备）：先测手势，再测离手和电池供电时指针是否漂移；有漂移再做中断支持
- [ ] 内置摄像头 `30C9:00EC`
- [ ] 电池、热键、YogaSMC（ThinkVPC）、充电阈值
- [ ] USB 定制映射：`tools/usbmap_macos.py` 已写好，需在 T14p 的 macOS 里运行

## 阶段 3：图形加速

重点阶段。T14p 与 ThinkBook 14 G7+ 同为 225H、`8086:7D51`、3072×1920，每行 12288 字节正好按 256 对齐，不会遇到 HONOR 3120 宽屏的行距问题。

- [x] 唯一 `dist/EFI` 在首次启动保留 UEFIGraphicsFB，完整 SIP，预置 5 个关闭的 XeGfx 驱动。基础配置及内存中派生的实验配置均通过 ocvalidate。
- [x] ThinkBook v2026.12.29 和 HONOR v1.1.0 组合已离线打包，自带 Python。临时目录实测解包 1228 个文件、配置回读及回退，未执行 macOS 专用命令。
- [ ] 真机先验收基础桌面，再用独立引导 U 盘试验。须检查五个 kext 直接注入、固件加载、插件签名、图形接管时序和首次失败回退。参考机使用 AuxKC，不足以证明 EFI 注入可用。
- [ ] 上游未解决的问题：长时间大量磁盘读取后可能死机（I-116），必须专项压测
- [ ] 60 Hz 桌面合成 → 120 Hz → 亮度 → 外接显示
- 代价：该驱动栈需要放宽 AMFI 和 SIP。只有在助手内明确启用实验后才更改同一份配置

## 阶段 4：性能与睡眠

- [ ] HWP 满频（可选 `hwp`）：上游只在 285H 上验证过，先看 `sysctl debug.arlhwp.status` 的核心类型和倍频是否合理，再跑编译压测
- [ ] S0ix 合盖睡眠与唤醒：（可选 `sleep`）已按 T14p 的 DSDT 写成 `SSDT-SLEEP-T14P`，开盖唤醒用 EC 的 GPE `0x6E`；没有使用与机型绑定的 `ThinkBookECWake`。需测唤醒来源、误唤醒和耗电
- [ ] 内置麦克风（可选 `mic`）：上游写死 PDM0，T14p 接在 PDM1，已改为读取本机 NHLT；需测录音、音量和边放边录
- [ ] 视频硬解

## 阶段 5：自研驱动

前面的阶段稳定后再实测。程序都独立运行，不影响启动。

| 硬件 | 开源基础 | 在 macOS 上的目标 | 做不到的部分 |
|---|---|---|---|
| 指纹 Synaptics `06CB:00F9` | libfprint 的 `synaptics` 驱动（LGPL-2.1+）已列出这个 ID，比对在芯片内完成 | 用户态程序录入和识别，再通过 PAM 模块用于 `sudo` | 系统 Touch ID、Apple Pay、钥匙串：依赖 Apple 的安全隔区 |
| 红外摄像头 `30C9:00EC` 接口 2 | Windows 显示为独立的摄像头接口，是否符合标准 UVC 需在 macOS 下读取描述符确认 | 取得红外画面，本地识别后用于 `sudo` | 系统 Face ID。防照片欺骗能力弱于 Windows Hello，默认不用于登录 |
| NPU `8086:7D1D` | Linux `ivpu` 内核驱动（GPL-2.0）支持这个 ID，另需固件和用户态编译器 | 移植内核驱动，让自己编译的推理程序能调用 | Core ML 和 Apple 智能不会使用它：没有公开的接入接口。工作量最大 |

- [x] 指纹：程序与 PAM 模块已写好，离线测试通过
- [ ] 指纹：在 T14p 上依次测 `info`、`enroll`、`verify`，最后才打开 `sudo`
- [x] 红外摄像头：诊断、采集、补光灯工具已写好
- [ ] 红外摄像头：运行 `info` 和 `capture`，确认 macOS 是否接管接口 2；没有接管就需要自己写 UVC 读取程序
- [ ] 人脸识别：有红外画面后再做

### NPU 移植步骤

Linux 的 `ivpu` 约 45 个文件，依赖 Linux 的显存管理（DRM/GEM）和进程页表，不能直接编译到 macOS。按下面的顺序推进，每步都能单独验证：

- [x] 1. 只读探测驱动 `T14pNPU`：读取版本、熔丝和状态寄存器
- [ ] 2. 上电：设置工作频率、退出 D0i3、解除复位（对应 `ivpu_hw_btrs.c`、`ivpu_hw_ip.c`）
- [ ] 3. NPU 内部 MMU 与连续内存分配
- [ ] 4. 加载 Intel 固件 `vpu_37xx_v1.bin` 并完成启动握手
- [ ] 5. IPC 通道与任务提交，跑通固件自带的空任务
- [ ] 6. 用户态接口，运行由 OpenVINO 离线编译好的模型

## 预期做不到

“嘿 Siri”，以及上表列出的 Touch ID、Face ID 和 Core ML 集成。隔空类功能按机主要求不做。

USB4 / 雷电隧道目前没有可用方案，但不放弃，状态见[硬件清单](HARDWARE.md)。
