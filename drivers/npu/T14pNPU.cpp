// T14p NPU（Intel AI Boost，8086:7D1D）只读探测驱动，是移植 Linux ivpu 的第一步。默认不启用。
//
// 目的：在 macOS 下确认 NPU 的寄存器能访问、硬件单元完好、频率范围正常，再决定后续移植。
// 只读取状态寄存器，不上电、不加载固件、不开启 DMA 和中断；读完就释放设备，把结果留在 IORegistry：
//     ioreg -rn <NPU 设备> -w0 | grep T14pNPU      或      ioreg -l -w0 | grep T14pNPU
//
// 寄存器定义来自 Linux v6.18 drivers/accel/ivpu/ivpu_hw_btrs_mtl_reg.h（GPL-2.0-only），本文件同样采用 GPL-2.0-only。
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/pci/IOPCIDevice.h>

class T14pNPU : public IOService {
    OSDeclareDefaultStructors(T14pNPU)
public:
    bool start(IOService *provider) override;
};
OSDefineMetaClassAndStructors(T14pNPU, IOService)

// 控制寄存器在 BAR4（配置空间偏移 0x20），BAR0 是 NPU 内部寄存器，未上电时不能访问，所以这里不碰。
static const struct { const char *name; UInt32 offset; } kRegs[] = {
    {"CurrentPLL", 0x1C}, {"FminFuse", 0x24}, {"FmaxFuse", 0x28}, {"TileFuse", 0x2C},
    {"PLLStatus", 0x40}, {"VPUStatus", 0x44}, {"D0i3Control", 0x60},
};

bool T14pNPU::start(IOService *provider) {
    IOPCIDevice *pci = OSDynamicCast(IOPCIDevice, provider);
    if (!pci || !IOService::start(provider)) return false;
    OSDictionary *out = OSDictionary::withCapacity(16);
    const bool wasEnabled = pci->setMemoryEnable(true);
    IOMemoryMap *map = pci->mapDeviceMemoryWithRegister(kIOPCIConfigBaseAddress4);
    if (out && map && map->getLength() >= 0x100) {
        auto regs = reinterpret_cast<volatile UInt32 *>(map->getVirtualAddress());
        auto put = [out](const char *name, UInt32 value) {
            if (OSNumber *n = OSNumber::withNumber(value, 32)) { out->setObject(name, n); n->release(); }
        };
        UInt32 v[sizeof(kRegs) / sizeof(kRegs[0])];
        bool alive = false;
        for (size_t i = 0; i < sizeof(kRegs) / sizeof(kRegs[0]); i++) {
            v[i] = OSReadLittleInt32(regs, kRegs[i].offset);
            put(kRegs[i].name, v[i]);
            alive |= v[i] != 0xFFFFFFFF;                 // 全 1 表示设备断电或没有响应
        }
        out->setObject("Responding", alive ? kOSBooleanTrue : kOSBooleanFalse);
        if (alive) {
            // 熔丝：FminFuse[7:0] 最低倍频，[15:8] 能效倍频；FmaxFuse[7:0] 最高倍频；TileFuse 位 0 有效，[3:2] 型号
            put("MinRatio", v[1] & 0xFF);
            put("EfficientRatio", v[1] >> 8 & 0xFF);
            put("MaxRatio", v[2] & 0xFF);
            put("SKU", v[3] >> 2 & 3);
        }
        IOLog("T14pNPU: responding=%d status=0x%08x tile=0x%08x\n", alive, v[5], v[3]);
    } else {
        IOLog("T14pNPU: BAR4 unavailable\n");
    }
    if (map) map->release();
    pci->setMemoryEnable(wasEnabled);
    if (out) { pci->setProperty("T14pNPU", out); out->release(); }
    IOService::stop(provider);
    return false;      // 不占用设备：睡眠时仍可由 S0ixStandby 让它断电
}
