// 指纹传感器的命令流程：发命令 -> 收响应 -> 未完成则等中断、取下一条消息。
// 与 libfprint 的 synaptics.c 相同，但改成同步写法，并对比对结果做更严格的检查。
#include "fp.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define CMD_ACE 167          // 把 bmkt 消息包在固件命令里发送
#define CMD_ASYNC_READ 168   // 取一条排队的消息
#define REPLY_HEADER 2       // 每个响应前面有 2 字节固件状态

static int64_t now_ms(void) { return (int64_t)(clock_gettime_nsec_np(CLOCK_MONOTONIC) / 1000000); }

static int send_msg(struct fp_dev *d, uint8_t id, const uint8_t *payload, size_t len) {
    uint8_t buf[1 + BMKT_MESSAGE_HEADER_LEN + 255] = {CMD_ACE};
    int n = sizeof(buf) - 1;
    d->seq = d->seq == 255 ? 1 : d->seq + 1;          // 0 保留给传感器主动上报的消息
    if (len > 255 || bmkt_compose_message(buf + 1, &n, id, d->seq, (uint8_t)len, payload) != BMKT_SUCCESS) return FP_PROTO;
    return d->io.send(d->io.ctx, buf, (size_t)n + 1);
}

// 收一条消息。返回 FP_OK 时 *mine 表示它是否为当前命令的响应。
static int recv_msg(struct fp_dev *d, bmkt_response_t *resp, bool *mine) {
    uint8_t buf[266];
    size_t len = 0;
    bmkt_msg_resp_t m;
    *mine = false;
    int rc = d->io.recv(d->io.ctx, buf, sizeof(buf), &len);
    if (rc) return rc;
    if (len < REPLY_HEADER || bmkt_parse_message_header(buf + REPLY_HEADER, (int)len - REPLY_HEADER, &m) != BMKT_SUCCESS) return FP_PROTO;
    if (m.seq_num == 0 && m.msg_id == BMKT_RSP_GENERAL_ERROR) {
        d->last_error = m.payload_len >= 2 ? m.payload[0] << 8 | m.payload[1] : 0;
        return FP_SENSOR;
    }
    if (bmkt_parse_message_payload(&m, resp) != BMKT_SUCCESS) return FP_PROTO;
    // 上游遇到序号不符只打印警告。这里直接忽略，防止上一次操作残留的“匹配成功”被当成本次结果。
    *mine = m.seq_num == d->seq && m.msg_id != BMKT_EVT_FINGER_REPORT;
    return FP_OK;
}

// 超时后取消当前操作，让传感器回到空闲，否则下一次操作会得到“忙”。
static void cancel(struct fp_dev *d) {
    bmkt_response_t r;
    bool mine;
    if (send_msg(d, BMKT_CMD_CANCEL_OP, NULL, 0)) return;
    for (int i = 0; i < 4; i++) {
        if (recv_msg(d, &r, &mine)) return;
        if (r.response_id == BMKT_RSP_CANCEL_OP_OK || r.response_id == BMKT_RSP_CANCEL_OP_FAIL) return;
    }
}

// 执行一条命令直到完成；step 在每个属于本命令的响应上调用。
static int run(struct fp_dev *d, uint8_t id, const uint8_t *payload, size_t len, int timeout_s,
               void (*step)(void *, const bmkt_response_t *), void *ctx, bmkt_response_t *last) {
    const int64_t deadline = now_ms() + timeout_s * 1000LL;
    const uint8_t next = CMD_ASYNC_READ;
    d->last_error = 0;
    int rc = send_msg(d, id, payload, len);
    while (!rc) {
        bool mine;
        if ((rc = recv_msg(d, last, &mine))) break;
        if (mine) {
            if (step) step(ctx, last);
            if (last->complete) { d->last_error = last->result; return FP_OK; }
        }
        int64_t left = deadline - now_ms();
        rc = left > 0 ? d->io.wait(d->io.ctx, (int)left) : FP_TIMEOUT;
        if (rc == FP_TIMEOUT) { cancel(d); return rc; }
        if (!rc) rc = d->io.send(d->io.ctx, &next, 1);
    }
    return rc;
}

int fp_init(struct fp_dev *d) {
    bmkt_response_t r;
    for (int i = 0; i < 2; i++) {
        int rc = run(d, BMKT_CMD_FPS_INIT, NULL, 0, 5, NULL, NULL, &r);
        if (rc) return rc;
        // OPERATION_DENIED 表示已经初始化过，可以直接使用
        if (r.result == BMKT_SUCCESS || r.result == BMKT_OPERATION_DENIED) return FP_OK;
        if (r.result != BMKT_FP_SYSTEM_BUSY) break;
        cancel(d);                                   // 上次异常退出时操作仍在进行，取消后重试一次
    }
    return FP_SENSOR;
}

int fp_shutdown(struct fp_dev *d) {
    bmkt_response_t r;
    return run(d, BMKT_CMD_POWER_DOWN_NOTIFY, NULL, 0, 2, NULL, NULL, &r);
}

int fp_capacity(struct fp_dev *d, int *total, int *empty) {
    bmkt_response_t r;
    int rc = run(d, BMKT_CMD_GET_DATABASE_CAPACITY, NULL, 0, 5, NULL, NULL, &r);
    if (rc) return rc;
    if (r.response_id != BMKT_RSP_DATABASE_CAPACITY_REPORT) return FP_SENSOR;
    *total = r.response.db_cap_resp.total;
    *empty = r.response.db_cap_resp.empty;
    return FP_OK;
}

struct enroll_ctx { fp_progress cb; void *ctx; };
static void enroll_step(void *p, const bmkt_response_t *r) {
    struct enroll_ctx *e = p;
    if (!e->cb) return;
    if (r->response_id == BMKT_RSP_ENROLL_READY) e->cb(e->ctx, 0);
    if (r->response_id == BMKT_RSP_ENROLL_REPORT) e->cb(e->ctx, r->response.enroll_resp.progress);
}

int fp_enroll(struct fp_dev *d, const char *user_id, int timeout_s, fp_progress cb, void *ctx) {
    uint8_t p[2 + BMKT_MAX_USER_ID_LEN] = {0, 1};    // 备份选项 0，手指编号固定为 1，与 libfprint 一致
    size_t n = strlen(user_id);
    if (!n || n > BMKT_MAX_USER_ID_LEN) return FP_PROTO;
    memcpy(p + 2, user_id, n);
    struct enroll_ctx e = {cb, ctx};
    bmkt_response_t r;
    int rc = run(d, BMKT_CMD_ENROLL_USER, p, n + 2, timeout_s, enroll_step, &e, &r);
    if (rc) return rc;
    return r.response_id == BMKT_RSP_ENROLL_OK ? FP_OK : FP_SENSOR;
}

int fp_identify(struct fp_dev *d, int timeout_s, char user_id[BMKT_MAX_USER_ID_LEN + 1]) {
    bmkt_response_t r;
    user_id[0] = 0;
    int rc = run(d, BMKT_CMD_ID_USER, NULL, 0, timeout_s, NULL, NULL, &r);
    if (rc) return rc;
    if (r.response_id == BMKT_RSP_ID_OK) {
        memcpy(user_id, r.response.id_resp.user_id, BMKT_MAX_USER_ID_LEN);
        user_id[BMKT_MAX_USER_ID_LEN] = 0;
        return FP_OK;
    }
    if (r.response_id != BMKT_RSP_ID_FAIL) return FP_PROTO;
    switch (r.result) {
    case BMKT_FP_NO_MATCH: case BMKT_FP_DATABASE_EMPTY: case BMKT_FP_DATABASE_NO_RECORD_EXISTS: return FP_NO_MATCH;
    case BMKT_SENSOR_STIMULUS_ERROR: case BMKT_INVALID_FP_IMAGE: case BMKT_FEATURE_EXTRACT_FAIL: return FP_RETRY;
    default: return FP_SENSOR;
    }
}

int fp_delete(struct fp_dev *d, const char *user_id) {
    uint8_t p[1 + BMKT_MAX_USER_ID_LEN] = {1};
    size_t n = strlen(user_id);
    if (!n || n > BMKT_MAX_USER_ID_LEN) return FP_PROTO;
    memcpy(p + 1, user_id, n);
    bmkt_response_t r;
    int rc = run(d, BMKT_CMD_DEL_USER_FP, p, n + 1, 10, NULL, NULL, &r);
    if (rc) return rc;
    if (r.response_id == BMKT_RSP_DEL_USER_FP_OK || r.result == BMKT_FP_DATABASE_NO_RECORD_EXISTS ||
        r.result == BMKT_FP_DATABASE_EMPTY) return FP_OK;     // 传感器里本来就没有，视为已删除
    return FP_SENSOR;
}

// ---- 登记表 ----

// 打开登记表。测试以外必须是 root 所有、其他人不可读写的普通文件，否则拒绝使用。
static FILE *store_open(const char *path) {
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    struct stat st;
    if (fd < 0) return NULL;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || (st.st_mode & 077) || st.st_uid != geteuid()) { close(fd); return NULL; }
    return fdopen(fd, "r");
}

// 逐行读取某个用户的记录，cb 返回 true 时停止。
static bool store_each(const char *path, uid_t uid, bool (*cb)(void *, const char *id, const char *label), void *ctx) {
    FILE *f = store_open(path);
    if (!f) return false;
    char line[256], id[BMKT_MAX_USER_ID_LEN + 1], label[65];
    unsigned u;
    bool hit = false;
    while (!hit && fgets(line, sizeof(line), f))
        if (sscanf(line, "%u %100s %64[^\n]", &u, id, label) == 3 && u == uid) hit = cb(ctx, id, label);
    fclose(f);
    return hit;
}

static bool same_id(void *ctx, const char *id, const char *label) { (void)label; return strcmp(ctx, id) == 0; }
bool fp_store_match(const char *path, uid_t uid, const char *user_id) {
    return user_id[0] && store_each(path, uid, same_id, (void *)(uintptr_t)user_id);
}

struct find { const char *label; char *out; };
static bool by_label(void *ctx, const char *id, const char *label) {
    struct find *f = ctx;
    if (strcmp(f->label, label)) return false;
    strlcpy(f->out, id, BMKT_MAX_USER_ID_LEN + 1);
    return true;
}
int fp_store_find(const char *path, uid_t uid, const char *label, char user_id[BMKT_MAX_USER_ID_LEN + 1]) {
    struct find f = {label, user_id};
    return store_each(path, uid, by_label, &f) ? 0 : -1;
}

static bool print_label(void *ctx, const char *id, const char *label) {
    (void)id; (*(void (**)(const char *))ctx)(label); return false;
}
int fp_store_list(const char *path, uid_t uid, void (*cb)(const char *)) { store_each(path, uid, print_label, &cb); return 0; }

// 写入新文件再改名替换，断电时不会留下半份登记表。drop 不为空时跳过该名称，add 不为空时追加一行。
static int store_rewrite(const char *path, uid_t uid, const char *drop, const char *add) {
    char tmp[1024];
    if (snprintf(tmp, sizeof(tmp), "%s.XXXXXX", path) >= (int)sizeof(tmp)) return -1;
    FILE *in = store_open(path);
    if (!in && access(path, F_OK) == 0) return -1;     // 文件存在但权限不对，不覆盖
    int fd = mkstemp(tmp);                             // mkstemp 创建的文件权限为 0600
    FILE *out = fd < 0 ? NULL : fdopen(fd, "w");
    if (!out) { if (in) fclose(in); return -1; }
    char line[256], label[65];
    unsigned u;
    while (in && fgets(line, sizeof(line), in))
        if (!(drop && sscanf(line, "%u %*100s %64[^\n]", &u, label) == 2 && u == uid && !strcmp(label, drop))) fputs(line, out);
    if (in) fclose(in);
    if (add) fputs(add, out);
    bool ok = fflush(out) == 0 && fsync(fd) == 0;
    ok = fclose(out) == 0 && ok;
    if (ok && rename(tmp, path) == 0) return 0;
    unlink(tmp);
    return -1;
}

int fp_store_add(const char *path, uid_t uid, const char *user_id, const char *label) {
    char line[256];
    size_t n = strlen(label);
    if (!n || n > 64 || strpbrk(label, "\n\r") || label[0] == ' ') return -1;
    snprintf(line, sizeof(line), "%u %s %s\n", uid, user_id, label);
    return store_rewrite(path, uid, NULL, line);
}
int fp_store_remove(const char *path, uid_t uid, const char *label) { return store_rewrite(path, uid, label, NULL); }
