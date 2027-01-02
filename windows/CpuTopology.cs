// 只在 Windows 宿主运行。逐个固定当前线程，不改系统调度策略；最后恢复原亲和性。
using System;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;

class CpuTopology {
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentThread();
    [DllImport("kernel32.dll")] static extern uint GetCurrentProcessorNumber();
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern UIntPtr SetThreadAffinityMask(IntPtr thread, UIntPtr mask);

    static void Main() {
        if (!X86Base.IsSupported || !Environment.Is64BitProcess || Environment.ProcessorCount != 14)
            throw new InvalidOperationException("Expected unrestricted x64 host with 14 logical CPUs");
        int maxLeaf = X86Base.CpuId(0, 0).Item1;
        if (maxLeaf < 0x1A) throw new InvalidOperationException("Hybrid CPUID unavailable");
        int leaf = maxLeaf >= 0x1F && X86Base.CpuId(0x1F, 0).Item2 != 0 ? 0x1F : 0xB;
        IntPtr thread = GetCurrentThread();
        for (int cpu = 0; cpu < 14; cpu++) {
            UIntPtr old = SetThreadAffinityMask(thread, new UIntPtr(1UL << cpu));
            if (old == UIntPtr.Zero) throw new InvalidOperationException("Cannot pin host thread");
            try {
                var topo = X86Base.CpuId(leaf, 0);
                int kind = (X86Base.CpuId(0x1A, 0).Item1 >> 24) & 255;
                if (GetCurrentProcessorNumber() != cpu || topo.Item2 == 0)
                    throw new InvalidOperationException("CPU affinity or topology unavailable");
                // 输出逻辑编号、x2APIC ID、Intel 混合核心类型，调用方核对 MADT。
                Console.WriteLine("{0} {1} {2}", cpu, topo.Item4, kind);
            } finally {
                if (SetThreadAffinityMask(thread, old) == UIntPtr.Zero)
                    throw new InvalidOperationException("Cannot restore thread affinity");
            }
        }
    }
}
