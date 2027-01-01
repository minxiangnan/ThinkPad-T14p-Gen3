// 只声明 USB 供电参数（USBX）。
//
// 背景：T14p 固件里的嵌入式控制器已经叫 \_SB.PC00.LPCB.EC（PNP0C09），macOS 可以直接使用，
// 因此不能再用常见的 SSDT-EC-USBX：它会在同一位置再建一个 EC，造成重名。
// 数值沿用 OpenCore 官方示例 SSDT-EC-USBX 的笔记本通用值，单位为毫安。
// 编译：iasl SSDT-USBX-T14P.dsl，生成的 .aml 一并提交，构建时就不需要安装 iasl。
DefinitionBlock ("", "SSDT", 2, "T14P", "USBX", 0x00001000)
{
    Scope (\_SB)
    {
        Device (USBX)
        {
            Name (_ADR, Zero)
            Method (_DSM, 4, NotSerialized)
            {
                // Arg2 为 0 时是能力查询，返回 0x03 表示支持功能 0 和 1。
                If (LEqual (Arg2, Zero))
                {
                    Return (Buffer (One) { 0x03 })
                }

                Return (Package (0x08)
                {
                    "kUSBSleepPowerSupply", 0x13EC,
                    "kUSBSleepPortCurrentLimit", 0x0834,
                    "kUSBWakePowerSupply", 0x13EC,
                    "kUSBWakePortCurrentLimit", 0x0834
                })
            }

            // 仅在 macOS 中出现，其他系统看不到这个设备。
            Method (_STA, 0, NotSerialized)
            {
                If (_OSI ("Darwin"))
                {
                    Return (0x0F)
                }

                Return (Zero)
            }
        }
    }
}
