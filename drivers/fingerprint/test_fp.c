// 用模拟传感器检查命令流程和登记表，不需要真实设备。重点确认：除了正确匹配，任何情况都不会得到“通过”。
#include "fp.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

struct reply { uint8_t id; int seq; uint8_t len; uint8_t data[110]; };   // seq：-1 = 当前命令的序号
static struct { const struct reply *q; int n, pos; uint8_t seq; int cancels; bool raw_bad, never; uint8_t last_cmd; } S;

static int s_send(void *c, const uint8_t *b, size_t n) {
    (void)c;
    if (n == 1) { assert(b[0] == 168); return 0; }
    assert(b[0] == 167 && b[1] == 0xFE && b[4] == n - 5);
    S.seq = b[2]; S.last_cmd = b[3];
    if (b[3] == BMKT_CMD_CANCEL_OP) S.cancels++;
    return 0;
}
static int s_recv(void *c, uint8_t *b, size_t cap, size_t *n) {
    (void)c;
    memset(b, 0, cap);
    if (S.last_cmd == BMKT_CMD_CANCEL_OP) { uint8_t r[] = {0, 0, 0xFE, S.seq, BMKT_RSP_CANCEL_OP_OK, 0}; memcpy(b, r, 6); *n = 6; return 0; }
    if (S.pos >= S.n) return FP_IO;
    const struct reply *r = &S.q[S.pos++];
    b[2] = S.raw_bad ? 0 : 0xFE; b[3] = r->seq < 0 ? S.seq : (uint8_t)r->seq; b[4] = r->id; b[5] = r->len;
    memcpy(b + 6, r->data, r->len);
    *n = 6 + r->len;
    return 0;
}
static int s_wait(void *c, int ms) { (void)c; assert(ms > 0); return S.never ? FP_TIMEOUT : FP_OK; }

static struct fp_dev dev(const struct reply *q, int n) {
    memset(&S, 0, sizeof(S));
    S.q = q; S.n = n;
    return (struct fp_dev){.io = {NULL, s_send, s_recv, s_wait}};
}
#define DEV(q) dev(q, (int)(sizeof(q) / sizeof(q[0])))
static int pct;
static void prog(void *c, int p) { (void)c; pct = p; }

int main(void) {
    char id[101];
    struct fp_dev d;

    // 正常匹配，中间夹杂手指按下事件
    struct reply ok[] = {{BMKT_RSP_ID_READY, -1, 0, {0}}, {BMKT_EVT_FINGER_REPORT, 0, 1, {1}}, {BMKT_RSP_CAPTURE_COMPLETE, -1, 0, {0}},
                         {BMKT_RSP_ID_OK, -1, 8, {99, 0, 1, 'T', '1', '4', 'P', 'x'}}};
    d = DEV(ok);
    assert(fp_identify(&d, 5, id) == FP_OK && !strcmp(id, "T14Px"));
    // 序号不符的“匹配成功”（上一次操作的残留）必须忽略，之后以真正的结果为准
    struct reply stale[] = {{BMKT_RSP_ID_OK, 77, 4, {99, 0, 1, 'A'}}, {BMKT_RSP_ID_FAIL, -1, 2, {BMKT_FP_NO_MATCH >> 8, BMKT_FP_NO_MATCH & 255}}};
    d = DEV(stale);
    assert(fp_identify(&d, 5, id) == FP_NO_MATCH && !id[0]);
    struct reply event[] = {{BMKT_RSP_ID_OK, 0, 4, {99, 0, 1, 'A'}}};
    d = DEV(event);
    assert(fp_identify(&d, 5, id) == FP_IO && !id[0]);
    // 别的命令的成功响应不能当作比对成功
    struct reply other[] = {{BMKT_RSP_DEL_USER_FP_OK, -1, 0, {0}}};
    d = DEV(other);
    assert(fp_identify(&d, 5, id) == FP_PROTO && !id[0]);
    // 采集不清、损坏的数据、设备报告的错误
    struct reply blur[] = {{BMKT_RSP_ID_FAIL, -1, 2, {0, BMKT_SENSOR_STIMULUS_ERROR}}};
    d = DEV(blur);
    assert(fp_identify(&d, 5, id) == FP_RETRY);
    d = DEV(ok); S.raw_bad = true;
    assert(fp_identify(&d, 5, id) == FP_PROTO && !id[0]);
    struct reply general[] = {{BMKT_RSP_GENERAL_ERROR, 0, 2, {0, 114}}};
    d = DEV(general);
    assert(fp_identify(&d, 5, id) == FP_SENSOR && d.last_error == 114);
    // 超时要发送一次取消
    d = DEV(ok); S.never = true;
    assert(fp_identify(&d, 5, id) == FP_TIMEOUT && S.cancels == 1 && !id[0]);
    // 最长编号，结尾必须有 0
    struct reply longid = {BMKT_RSP_ID_OK, -1, 103, {99, 0, 1}};
    memset(longid.data + 3, 'z', 100);
    d = dev(&longid, 1);
    assert(fp_identify(&d, 5, id) == FP_OK && strlen(id) == 100);

    struct reply enroll[] = {{BMKT_RSP_ENROLL_READY, -1, 0, {0}}, {BMKT_RSP_ENROLL_REPORT, -1, 1, {50}}, {BMKT_RSP_ENROLL_OK, -1, 2, {1, 'T'}}};
    d = DEV(enroll);
    assert(fp_enroll(&d, "T14Px", 5, prog, NULL) == FP_OK && pct == 50);
    struct reply busy[] = {{BMKT_RSP_FPS_INIT_FAIL, -1, 2, {0, BMKT_FP_SYSTEM_BUSY}}, {BMKT_RSP_FPS_INIT_OK, -1, 1, {0}}};
    d = DEV(busy);
    assert(fp_init(&d) == FP_OK && S.cancels == 1);
    d = DEV(ok); d.seq = 255;                          // 序号回绕时跳过 0
    assert(fp_identify(&d, 5, id) == FP_OK && S.seq == 1);

    // 登记表：归属、重名、删除、权限
    char dir[] = "/tmp/t14pfp.XXXXXX", path[64];
    assert(mkdtemp(dir));
    snprintf(path, sizeof(path), "%s/users", dir);
    assert(!fp_store_match(path, 501, "T14Px"));
    assert(!fp_store_add(path, 501, "T14Pa", "右手 食指") && !fp_store_add(path, 502, "T14Pb", "右手 食指"));
    assert(fp_store_match(path, 501, "T14Pa") && !fp_store_match(path, 501, "T14Pb") && !fp_store_match(path, 501, "T14P") && !fp_store_match(path, 501, ""));
    assert(fp_store_add(path, 501, "T14Pc", "a\n502 T14Pz b"));   // 名称里的换行不能伪造记录
    assert(!fp_store_remove(path, 501, "右手 食指") && !fp_store_match(path, 501, "T14Pa") && fp_store_match(path, 502, "T14Pb"));
    chmod(path, 0644);
    assert(!fp_store_match(path, 502, "T14Pb") && fp_store_add(path, 502, "T14Pd", "x"));   // 权限被放宽后拒绝使用
    unlink(path); rmdir(dir);
    puts("fingerprint: ok");
    return 0;
}
