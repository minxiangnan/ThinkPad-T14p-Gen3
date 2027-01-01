# 路线图

一次只改一项；每项要有实测证据（日志、`ioreg` 或 `kextstat` 输出）才标记完成。

## 阶段 0：采集（现在）

- [ ] 在 T14p 运行 `collect_windows.ps1`
- [ ] 确认 MADT 是否只有 x2APIC 条目
- [ ] 确认 DSDT 是否用 `PCHS` 等模块级条件隐藏 XHCI / I2C
- [ ] 取得 PCI ID：核显（预期 `8086:7D51`）、BE201（预期 `8086:7740`）、I219-V、声卡
- [ ] 取得编解码器 ID、触控板 HID、蓝牙 USB ID

## 阶段 1：能启动、能安装

- [ ] OpenCore 菜单出现
- [ ] 14 个核心全部启动
- [ ] 进入恢复界面，键盘、小红点、USB 可用
- [ ] 装到外置盘并进入桌面（此时界面卡顿是正常的）

## 阶段 2：日用硬件

- [ ] 有线网络
- [ ] BE201：v1.0.0 只含 FM 射频固件。若日志出现 `ADVANCED_SYSASSERT 0x201013F1`，说明是 GF 射频，需从 AirportBZ 主分支自行编译
- [ ] 蓝牙
- [ ] 声卡：按编解码器 ID 选 layout，Tahoe 加 SimpleHDA
- [ ] 触控板手势
- [ ] 电池、热键、YogaSMC（ThinkVPC）、充电阈值
- [ ] USB 定制映射

## 阶段 3：图形加速

- [ ] 阶段 1、2 稳定后，用 WTLIntelGfx 替换 UEFIGraphicsFB
- [ ] 先部署自动回滚看门狗，再换图形组件
- [ ] 60 Hz 桌面合成 → 120 Hz → 亮度 → 外接显示
- 代价：该驱动栈需要放宽 AMFI 和 SIP。基础 EFI 保持 SIP 完整，图形配置届时单独提供

## 阶段 4：性能与睡眠

- [ ] HWP 满频（参考 HONOR 的 `CpuTopologyRebuild` 发现）
- [ ] S0ix 合盖睡眠与唤醒
- [ ] 内置麦克风（ArlDmic）、视频硬解

## 预期做不到

AirDrop / 随航（驱动无 AWDL）、NPU、USB4 / 雷电、“嘿 Siri”。Wi-Fi 在当前驱动下没有 6 GHz、320 MHz 和 WPA3。
