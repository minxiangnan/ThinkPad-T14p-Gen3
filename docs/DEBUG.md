# 日志与排错

EFI 使用 OpenCore 1.0.9 DEBUG 版，调试和日志默认全部打开。

## 自动保存的内容

| 文件 | 位置 | 内容 |
|---|---|---|
| `opencore-日期.txt` | 外置盘 EFI 分区根目录 | 每次启动一份：补丁和驱动是否应用、交接给 macOS 之前的全过程 |
| `panic-日期.txt` | 同上 | 内核崩溃后，下一次启动 OpenCore 时写入 |
| `SysReport/` | 启动分区根目录，与 `EFI/` 同级 | 固件、PCI、声卡信息 |
| 屏幕滚动文字 | 屏幕 | `-v` 详细模式；崩溃时停在现场，便于拍照 |

`opencore-*.txt` 只覆盖到进入 macOS 之前。之后的内核日志用下面的脚本收集。

## 能进系统时

```bash
sudo bash tools/collect_macos.sh
```

结果在 `t14p-logs/<时间>/`，包含驱动列表、设备树、内核日志、睡眠记录、崩溃报告和最近 5 份 OpenCore 日志。脚本会隐去为 OpenCore 生成的序列号、UUID、主板号、ROM，以及用户名和电脑名，仍有残留就删除结果并报错。Wi-Fi 名称可能出现在内核日志里，提交前请自己看一遍。

## 进不了系统时

1. 拍下屏幕最后几行，要清晰完整。
2. 把外置盘接到另一台电脑，取出根目录的 `opencore-*.txt` 和 `panic-*.txt`。

本机部署版完整 `config.plist` 及生成的身份按机主授权在 `deploy/21RU/` 公开，排错日志仍按采集流程单独检查，不要混入账号凭据。

## 图形菜单

- 安全版显示恢复镜像和工具，等待手动选择。用方向键选安装项，按回车。过渡版和加速版保留 10 秒倒计时，空格可显示辅助项。
- 看到 `Already started` 时检查 `EFI/BOOT/.contentVisibility`。它应为 8 字节的 `Disabled`，复制时漏掉隐藏文件会让 OpenCore 菜单列出自身。
- 资源缺失时会自动退回文字菜单，不影响启动。

## 唯一 EFI 的逐步阶段

仓库只维护一个 `dist/EFI`，不再生成或切换多个 EFI 目录。每次改变阶段前，先用
`windows/backup-efi.ps1` 把外置 ESP 保存到 `E:\EFI_Backups`；失败时用
`windows/restore-efi.ps1` 恢复上一份快照。

| 阶段 | 生成方式 | 用途 |
|---|---|---|
| safe | 默认构建 | 无显卡加速，SIP 完整；首次安装和排错用它 |
| setup | `--graphics-stage setup` | 同一份 EFI 安装/卸载加速组件；保留普通 framebuffer，但放宽 SIP/AMFI |
| graphics | `--graphics-stage graphics` | 同一份 EFI 的最终加速阶段；关闭 UEFIGraphicsFB，系统防护变弱 |

**不要在组件未安装前进入 graphics 阶段**：它关闭普通显示驱动，组件未就绪时可能黑屏。
