# 日志与排错

保留 OpenCore 1.0.9 DEBUG 二进制。日常启动关闭屏幕调试、逐行写盘、AppleDebug、SysReport 和 `-v`，保留 ApplePanic、`keepsyms=1` 与 `debug=0x100`。原版详细日志见[实机基线](../t14p-dump/tahoe-25G450-20270102.md)。

## 原版调试记录（当前仅保留崩溃记录）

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

- 安全版显示恢复镜像和工具，等待手动选择。用方向键选安装项，按回车。已安装系统时选择 Tahoe，不要选带 dmg 的恢复入口。
- 看到 `Already started` 时检查 `EFI/BOOT/.contentVisibility`。它应为 8 字节的 `Disabled`，复制时漏掉隐藏文件会让 OpenCore 菜单列出自身。
- 资源缺失时会自动退回文字菜单，不影响启动。

## 唯一完整 EFI

仓库只维护一个 `dist/EFI`，图形、网络、输入和已启用功能都合并在同一份配置中。
实体 EFI 改动前在 `EFI_Backups` 留下经过验证的独立物理盘快照。本机 U 盘可从 Windows 使用[实测引导盘恢复入口](INSTALL.md#本机已经安装好-tahoe)。25G450 的 XeGfx 仍须通过真机日志和 Metal 探针验收。
