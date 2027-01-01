// nhlt_dmic.h - 从 ACPI NHLT 表取出本机数字麦克风（PDM）的厂商配置。T14p 项目新增。
//
// 背景：上游把麦克风写死为 ThinkBook 的 PDM0 + 3.84 MHz。T14p Gen 3 的麦克风接在 PDM1，时钟 2.4 MHz，
// 照搬会录到静音。NHLT 里的配置块由厂商按本机电路标定，Windows 和 Linux SOF 都直接把它交给 DSP 固件，这里同样处理。
// 本文件只做解析、不碰硬件，因此可以用采集到的 nhlt.dat 离线测试（见 tools/test_nhlt_dmic.c）。
#ifndef NHLT_DMIC_H
#define NHLT_DMIC_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

struct NhltDmic {
    const uint8_t *blob;   // 指向传入表内的配置块，调用方要保证表在使用期间有效
    uint32_t       len;    // 配置块字节数，一定是 4 的倍数
    uint32_t       pdm;    // 第一路麦克风所在的 PDM 控制器编号（T14p 为 1）
};

static inline uint16_t nhltRd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static inline uint32_t nhltRd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

// 查找 48 kHz、双声道、32 位容器的 PDM 采集格式。所有长度都来自固件，逐个检查边界，不合法就返回 false。
static inline bool nhltFindDmic(const uint8_t *t, uint32_t size, struct NhltDmic *out) {
    if (!t || size < 37 || memcmp(t, "NHLT", 4) != 0) return false;
    uint32_t total = nhltRd32(t + 4);
    if (total < 37 || total > size) return false;

    uint32_t ep = 37;                                    // 36 字节表头 + 1 字节端点数量
    for (uint32_t i = 0; i < t[36]; i++) {
        if (total - ep < 23) return false;
        uint32_t epLen = nhltRd32(t + ep);               // 端点长度，包含自身
        if (epLen < 24 || epLen > total - ep) return false;
        const uint32_t end = ep + epLen;
        // link type 2 = PDM；direction（偏移 17）1 = 采集
        if (t[ep + 4] == 2 && t[ep + 17] == 1) {
            uint32_t capLen = nhltRd32(t + ep + 19);
            if (capLen >= end - (ep + 23)) return false;
            uint32_t p = ep + 23 + capLen;
            uint32_t formats = t[p++];
            for (uint32_t f = 0; f < formats; f++) {
                if (end - p < 44) return false;          // 40 字节 WAVEFORMATEXTENSIBLE + 4 字节配置长度
                uint16_t channels = nhltRd16(t + p + 2), bits = nhltRd16(t + p + 14);
                uint32_t rate = nhltRd32(t + p + 4), len = nhltRd32(t + p + 40);
                const uint8_t *b = t + p + 44;
                if (len > end - p - 44) return false;
                if (channels == 2 && rate == 48000 && bits == 32 && len >= 44 && (len & 3) == 0) {
                    // 配置块：24 字节网关头，接着是启用的 FIFO 掩码，再按掩码中 1 的个数排列 OUTCONTROL。
                    uint32_t fifos = nhltRd32(b + 24) & 0xFF;
                    uint32_t outctl = nhltRd32(b + 28);
                    bool s32 = ((outctl >> 18) & 3) == 2, one = ((outctl >> 15) & 7) == 1, stereo = (outctl >> 6) & 1;
                    // 本驱动只读 FIFO0，并按 32 位双声道取数；不符合就不用它，交给调用方处理。
                    if ((fifos & 1) && s32 && one && stereo) {
                        out->blob = b;
                        out->len = len;
                        out->pdm = (outctl >> 13) & 3;
                        return true;
                    }
                }
                p += 44 + len;
            }
        }
        ep = end;
    }
    return false;
}

#endif
