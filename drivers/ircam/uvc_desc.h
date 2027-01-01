// 解析 USB 摄像头（UVC）的配置描述符：列出每个接口的画面格式和扩展单元。只读数据，不访问硬件，可以离线测试。
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

// 微软扩展单元 0F3F95DC-2632-4C4E-92C9-A04782F43BC8。Windows Hello 摄像头用其中的 6 号控制项打开红外补光灯。
static const uint8_t kMsXu[16] = {0xDC, 0x95, 0x3F, 0x0F, 0x32, 0x26, 0x4E, 0x4C, 0x92, 0xC9, 0xA0, 0x47, 0x82, 0xF4, 0x3B, 0xC8};
#define MS_XU_FACE_AUTH 6

struct uvc_xu { bool found; uint8_t unit, intf; uint32_t controls; };   // controls：位 n-1 表示支持控制项 n

// out 为空时不打印。返回微软扩展单元的位置；有多个时取支持人脸认证控制项的那一个。
static inline struct uvc_xu uvc_parse(const uint8_t *d, size_t len, FILE *out) {
    struct uvc_xu xu = {0};
    uint8_t intf = 0, cls = 0, sub = 0;
    for (size_t i = 0; i + 2 <= len && d[i] >= 2 && i + d[i] <= len; i += d[i]) {
        const uint8_t *p = d + i, n = p[0];
        if (p[1] == 4 && n >= 9) {                            // 接口描述符
            intf = p[2]; cls = p[5]; sub = p[6];
            if (out && p[3] == 0) fprintf(out, "接口 %u：类别 %02x/%02x，端点 %u 个\n", intf, cls, sub, p[4]);
        } else if (p[1] == 0x24 && cls == 0x0E && sub == 1 && n >= 23 && p[2] == 6) {   // 视频控制接口的扩展单元
            uint32_t pins = p[21], size = 22 + pins < n ? p[22 + pins] : 0, ctl = 0;
            if (23 + pins + size > n) continue;               // 长度字段互相矛盾，跳过
            for (uint32_t k = 0; k < size && k < 4; k++) ctl |= (uint32_t)p[23 + pins + k] << (8 * k);
            bool ms = memcmp(p + 4, kMsXu, 16) == 0;
            if (out) {
                fprintf(out, "  扩展单元 %u%s，支持的控制项掩码 0x%08x，标识 ", p[3], ms ? "（微软）" : "", ctl);
                for (int k = 0; k < 16; k++) fprintf(out, "%02x", p[4 + k]);
                fputc('\n', out);
            }
            if (ms && (!xu.found || (ctl >> (MS_XU_FACE_AUTH - 1) & 1))) xu = (struct uvc_xu){true, p[3], intf, ctl};
        } else if (p[1] == 0x24 && cls == 0x0E && sub == 2 && out && n >= 3) {          // 视频流接口
            if (p[2] == 4 && n >= 22) fprintf(out, "  未压缩格式 %.4s（GUID 首字节 %02x%02x%02x%02x），每像素 %u 位\n", (const char *)p + 5, p[5], p[6], p[7], p[8], p[21]);
            else if (p[2] == 6) fputs("  MJPEG 格式\n", out);
            else if (p[2] == 0x10 && n >= 22) fprintf(out, "  帧格式（H.264 等）%.4s\n", (const char *)p + 5);
            else if ((p[2] == 5 || p[2] == 7) && n >= 26) {
                uint32_t iv = p[21] | p[22] << 8 | p[23] << 16 | (uint32_t)p[24] << 24;
                fprintf(out, "    %ux%u，默认 %.1f 帧/秒\n", p[5] | p[6] << 8, p[7] | p[8] << 8, iv ? 1e7 / iv : 0.0);
            }
        }
    }
    return xu;
}
