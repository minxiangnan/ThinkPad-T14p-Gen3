# Windows 物理采集与 WSL2 离线验证

执行 `python -B -m unittest discover -s tests -p test_windows_offline.py -v`。实机数据用例在临时目录操作快照，不修改真实状态。需先执行 按 `docs/INSTALL.md` 在本机完成 G0 并构建私人安全版；无快照的机器不能将跳过当作通过。

## CPU-01 物理拓扑
<!-- he-test-case:CPU-01 -->
前置：模拟混合 MADT。步骤：同时提供启用、禁用、仅热插拔和截断记录。预期：只计 Flags bit 0，拒绝短表。`tests/test_windows_offline.py`：通过。

## HOST-01 宿主与虚拟机隔离
<!-- he-test-case:HOST-01 -->
前置：本机 Windows 采集与编译产物。步骤：换成虚拟 CPU、删除集线器协议信息、移走触控板，交换原表中的 APIC 编号并重算摘要；尝试参数覆盖。预期：全部拒绝。`tests/test_windows_offline.py`：通过。

## BUILD-01 候选与快照绑定
<!-- he-test-case:BUILD-01 -->
前置：未晋升的隔离状态库、Windows 原始采集和 WSL 编译候选。步骤：分别在晋升前、晋升后和破坏 G0 归档副本或暂存 USBX 后运行预检。预期：仅完整且已晋升的副本通过。`tests/test_windows_offline.py`：通过。
