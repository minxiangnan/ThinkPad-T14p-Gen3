/*
 * SSDT-SLEEP-T14P：T14p Gen 3 的睡眠与唤醒支持，配合 S0ixStandby.kext 使用。默认不启用。
 *
 * 由 S0ixStandby 0.13.1 的 SSDT-DEEPIDLE、SSDT-PEPFWD、SSDT-LID-PRW0（BSD-3-Clause）和
 * ThinkBook 14 G7+ 的 GPRW 表合并而成，路径和 GPE 编号都按本机固件核对过。合成一张表是为了整体启用、整体撤回。
 *
 * 使用前提：OpenCore 同时启用 “GPRW -> T4RW” 改名补丁（见 tools/dsdt_patches.py 的 SLEEP_PATCH），
 * 否则这里的 GPRW 会与固件里的重名，整张表加载失败。
 * 每个方法都先判断 Darwin，从 OpenCore 启动 Windows 时行为不变。
 */
DefinitionBlock ("", "SSDT", 2, "T14P", "SLEEP", 0x00000001)
{
    External (\T4RW, MethodObj)                 // 固件原来的 GPRW，改名后仍可调用
    External (\_SB.LID, DeviceObj)
    External (\_SB.PEPD, DeviceObj)
    External (\_SB.PEPD._STA, MethodObj)
    External (\_SB.PEPD._DSM, MethodObj)

    // 这两个方法让 AppleACPIPlatform 声明支持 Deep Idle（在 S0 下睡眠）。本机固件没有可用的 S3。
    Scope (\_SB)
    {
        Method (LPS0, 0, NotSerialized) { If (_OSI ("Darwin")) { Return (One) } Return (Zero) }
    }
    Scope (\_GPE)
    {
        Method (LXEN, 0, NotSerialized) { If (_OSI ("Darwin")) { Return (One) } Return (Zero) }
    }

    // 开盖唤醒：固件给 LID 声明的是 GPE 0x17，macOS 在 Deep Idle 中不会启用它；
    // 开盖实际由 EC 的 GPE 0x6E 上报。PRW0 是 macOS 用于 S0 唤醒的属性。
    // 代价：电池、充电等其他 EC 事件也可能唤醒电脑，需要实测观察。
    Scope (\_SB.LID)
    {
        Name (PRW0, Package (0x02) { 0x6E, 0x03 })
    }

    // 固件的低功耗设备 PEPD 只有在 S0ID == 1 时才可见。被隐藏时提供一个转发设备，让 S0ixStandby 能匹配。
    Scope (\_SB)
    {
        Device (PEPX)
        {
            Name (_HID, "PNP0D80")
            Name (_UID, "T14P-FWD")
            Method (_STA, 0, NotSerialized)
            {
                If (_OSI ("Darwin"))
                {
                    If (!\_SB.PEPD._STA ()) { Return (0x0F) }
                }
                Return (Zero)
            }
            Method (_DSM, 4, NotSerialized)
            {
                Return (\_SB.PEPD._DSM (Arg0, Arg1, Arg2, Arg3))
            }
        }
    }

    // 屏蔽 USB、声卡、网卡、USB-C 和雷电控制器的唤醒，避免刚睡着就被唤醒。
    // 0x6D、0x72 为芯片组设备，0x85、0x86、0x8A、0x8C、0x8E 为各设备的专用编号（见 DSDT 各 _PRW）。
    // 代价：USB 键鼠和网络不能唤醒。开盖、电源键不走这里，不受影响。
    Method (\GPRW, 2, Serialized)
    {
        Name (NWAK, Package (0x02) { Zero, Zero })   // 唤醒级别为 0，表示不可唤醒
        If (_OSI ("Darwin"))
        {
            Switch (ToInteger (Arg0))
            {
                Case (Package () { 0x6D, 0x72, 0x85, 0x86, 0x8A, 0x8C, 0x8E })
                {
                    NWAK [Zero] = Arg0
                    Return (NWAK)
                }
            }
        }
        Return (T4RW (Arg0, Arg1))
    }
}
