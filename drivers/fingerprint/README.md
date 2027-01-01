# T14p 指纹传感器（Synaptics `06CB:00F9`）

全部是用户态程序，不加载内核扩展。协议流程移植自 [libfprint](../../third_party/libfprint-synaptics)，消息解析直接编译其原文件；许可证 LGPL-2.1-or-later。**尚未在 T14p 上实测。**

## 能做什么

- `t14p-fp`：查看传感器、录入、验证、删除指纹。
- `pam_t14p_fp.so.2`：让终端里的 `sudo` 接受指纹，密码始终可用。

不能做的：登录窗口、锁屏解锁、App Store 和网页密码填充。这些功能使用 Apple 的 Touch ID 接口，它依赖 Apple 的安全芯片，第三方传感器接不进去。

## 使用

```bash
sudo bash tools/fingerprint_macos.sh install
```

按提示依次运行 `info`、`enroll`、`verify`，都正常后再打开 `sudo` 支持：

```bash
sudo bash tools/fingerprint_macos.sh sudo-on
```

## 安全设计

- 指纹模板存在传感器芯片里，电脑上只有 `/Library/T14pFingerprint/users`，仅 root 可读，不进仓库。
- 每枚指纹对应一个 128 位随机编号。传感器报告匹配后，编号还必须属于当前用户才算通过；Windows 里录的指纹、其他用户的指纹、冒充同型号的 USB 设备都通不过。
- SSH 登录时不使用指纹，避免旁人在电脑前误按放行远程的 `sudo`。
- 超时、设备缺失、通信出错都按失败处理，继续要求输入密码。
- 传感器与电脑之间的 USB 数据没有加密；能拆机监听内部 USB 线路的人可能取得编号。对安全要求更高时请不要打开 `sudo-on`。

## 测试

`tools/build_fingerprint.sh` 每次编译前都会用模拟传感器检查：只有正确匹配才会通过，序号不符、数据损坏、超时等情况都不会通过。
