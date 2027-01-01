// T14p 指纹传感器（Synaptics 06CB:00F9）macOS 用户态驱动的公共接口。
// 许可证：LGPL-2.1-or-later（协议与流程来自 libfprint 的 synaptics 驱动，见 third_party/libfprint-synaptics）。
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#include "bmkt_response.h"
#include "bmkt_message.h"

// 与传感器通信的三个操作。真实设备由 fp_usb.c 实现，测试由 test_fp.c 中的模拟传感器实现。
// 返回值：0 成功；FP_TIMEOUT 超时；其他负数为通信失败。
struct fp_io {
    void *ctx;
    int (*send)(void *ctx, const uint8_t *data, size_t len);             // 批量端点 0x01
    int (*recv)(void *ctx, uint8_t *buf, size_t cap, size_t *len);       // 批量端点 0x81，5 秒超时
    int (*wait)(void *ctx, int timeout_ms);                              // 中断端点 0x83：等到有新消息
};

enum {
    FP_OK = 0, FP_TIMEOUT = -1, FP_IO = -2, FP_PROTO = -3,
    FP_NO_MATCH = -4,      // 手指不匹配
    FP_RETRY = -5,         // 图像质量不够，需要重按
    FP_SENSOR = -6,        // 传感器报告其他错误，代码在 fp_dev.last_error
};

struct fp_dev {
    struct fp_io io;
    uint8_t seq;
    int last_error;
};

typedef void (*fp_progress)(void *ctx, int percent);

int fp_init(struct fp_dev *d);
int fp_shutdown(struct fp_dev *d);
int fp_capacity(struct fp_dev *d, int *total, int *empty);
int fp_enroll(struct fp_dev *d, const char *user_id, int timeout_s, fp_progress cb, void *ctx);
// 成功时 user_id 写入传感器中匹配模板的编号（以 0 结尾）；调用者必须再用 fp_store_match 核对归属。
int fp_identify(struct fp_dev *d, int timeout_s, char user_id[BMKT_MAX_USER_ID_LEN + 1]);
int fp_delete(struct fp_dev *d, const char *user_id);

int fp_usb_open(struct fp_dev *d);
void fp_usb_close(struct fp_dev *d);

// 指纹登记表：每行“uid 随机编号 名称”。只有 root 能读写；随机编号相当于共享密钥，不打印、不写日志。
#define FP_STORE "/Library/T14pFingerprint/users"
bool fp_store_match(const char *path, uid_t uid, const char *user_id);
int fp_store_add(const char *path, uid_t uid, const char *user_id, const char *label);
int fp_store_remove(const char *path, uid_t uid, const char *label);
int fp_store_find(const char *path, uid_t uid, const char *label, char user_id[BMKT_MAX_USER_ID_LEN + 1]);
int fp_store_list(const char *path, uid_t uid, void (*cb)(const char *label));
