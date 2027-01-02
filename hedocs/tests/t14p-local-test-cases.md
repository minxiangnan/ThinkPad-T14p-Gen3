# T14p 装机前本地回归

在项目根运行 `python -B -m unittest discover -s tests`。所有实验使用临时目录，未操作真实 ESP。以下为本地自动化结果，不是实机通过凭证。

## G0-01 原始采集与内屏
<!-- he-test-case:G0-01 -->
前置：模拟 21RU、双块 EDID 和原始 ACPI。步骤：截断或损坏扩展块，接入模拟外屏，改为其他机型或仅保留生成表。预期：相应必检项失败；有效样本通过。`tests/test_verify.py`：通过。

## EFI-01 候选与暂存一致性
<!-- he-test-case:EFI-01 -->
前置：本机已生成安全版与 G0 证据，另备隔离状态库。步骤：构建并运行 ocvalidate，先拒绝未晋升的数据，晋升后验证暂存副本，再改坏驱动或配置。预期：仅完整副本通过，旧目录不被覆盖。`tests/test_windows_offline.py`、`tools/test_ethernet.py`：通过。

## LOOP-01 报告与回滚
<!-- he-test-case:LOOP-01 -->
前置：临时状态库及模拟报告。步骤：提交旧报告、空报告、修改采纳报告，损坏快照末尾文件。预期：均拒绝；工作文件和活动实验保留。完好快照正常恢复。`tests/test_loop.py`：通过。

## GUARD-01 磁盘与启动会话
<!-- he-test-case:GUARD-01 -->
前置：Windows PowerShell 和 Git Bash；使用模拟磁盘、临时启动标记。步骤：指定内部盘、系统盘、多个 ESP、错误同步方向以及旧会话。预期：全部阻止，当前会话可读取。`tests/test_local_guards.py`：通过。

## TAHOE-01 机载网口、显示与持续运行
<!-- he-test-case:TAHOE-01 -->
前置：模拟 Darwin 命令及临时压力报告。分别提供错误驱动名、错误出口、非零但冻结的帧计数、外屏 120 Hz、内屏 100 Hz、72 小时记录和探针失败。预期：对应必检项不通过；完整七天记录只通过压力子项。`tests/test_verify.py`，不代表 Tahoe 实测。
