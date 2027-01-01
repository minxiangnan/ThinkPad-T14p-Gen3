// t14p-fp：录入、验证、删除指纹的命令行工具。录入和删除需要 sudo（即先验证过密码）。
#include "fp.h"
#include <pwd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *why(struct fp_dev *d, int rc) {
    static char b[64];
    switch (rc) {
    case FP_TIMEOUT: return "等待手指超时";
    case FP_IO: return "USB 通信失败";
    case FP_PROTO: return "传感器返回了无法识别的数据";
    case FP_NO_MATCH: return "指纹不匹配";
    case FP_RETRY: return "没有采集清楚，请重试";
    default: snprintf(b, sizeof(b), "传感器错误 %d", d->last_error); return b;
    }
}

static void progress(void *ctx, int pct) { (void)ctx; printf(pct ? "已完成 %d%%，抬起后再按\n" : "请反复按压同一根手指\n", pct); fflush(stdout); }
static void show(const char *label) { printf("  %s\n", label); }

int main(int argc, char **argv) {
    const char *cmd = argc > 1 ? argv[1] : "";
    const char *label = argc > 2 ? argv[2] : "";
    bool needs_label = !strcmp(cmd, "enroll") || !strcmp(cmd, "delete");
    if ((strcmp(cmd, "info") && strcmp(cmd, "verify") && strcmp(cmd, "list") && !needs_label) || (needs_label && !label[0])) {
        fputs("用法：t14p-fp info\n      sudo t14p-fp enroll <名称> | verify | list | delete <名称>\n", stderr);
        return 2;
    }
    if (strcmp(cmd, "info") && geteuid() != 0) { fputs("请使用 sudo 运行\n", stderr); return 1; }
    // 通过 sudo 运行时，指纹归属于发起 sudo 的用户
    const char *su = getenv("SUDO_UID");
    uid_t uid = su ? (uid_t)strtoul(su, NULL, 10) : getuid();
    char id[BMKT_MAX_USER_ID_LEN + 1];

    if (!strcmp(cmd, "list")) { puts("已录入："); return fp_store_list(FP_STORE, uid, show); }
    bool exists = needs_label && fp_store_find(FP_STORE, uid, label, id) == 0;
    if (!strcmp(cmd, "enroll") && exists) { fputs("这个名称已经录入过\n", stderr); return 1; }
    if (!strcmp(cmd, "delete") && !exists) { fputs("没有这个名称\n", stderr); return 1; }

    struct fp_dev d;
    if (fp_usb_open(&d)) { fputs("没有找到 06CB:00F9 指纹传感器，或它正被占用\n", stderr); return 1; }
    int rc = fp_init(&d);
    if (!rc && !strcmp(cmd, "info")) {
        int total = 0, empty = 0;
        if (!(rc = fp_capacity(&d, &total, &empty))) printf("传感器正常，共 %d 个位置，剩余 %d 个\n", total, empty);
    } else if (!rc && !strcmp(cmd, "enroll")) {
        uint8_t rnd[16];
        arc4random_buf(rnd, sizeof(rnd));
        strcpy(id, "T14P");
        for (int i = 0; i < 16; i++) snprintf(id + 4 + i * 2, 3, "%02x", rnd[i]);
        rc = fp_enroll(&d, id, 90, progress, NULL);
        if (!rc) {
            mkdir("/Library/T14pFingerprint", 0755);
            if (fp_store_add(FP_STORE, uid, id, label)) {
                fputs("登记表写入失败，正在撤销录入\n", stderr);
                fp_delete(&d, id);
                rc = FP_IO;
            } else puts("录入完成");
        }
    } else if (!rc && !strcmp(cmd, "verify")) {
        puts("请按指纹（15 秒内）");
        rc = fp_identify(&d, 15, id);
        if (!rc && !fp_store_match(FP_STORE, uid, id)) rc = FP_NO_MATCH;   // 其他用户或 Windows 中录入的指纹
        if (!rc) puts("验证通过");
    } else if (!rc) {
        rc = fp_delete(&d, id);
        if (!rc && fp_store_remove(FP_STORE, uid, label)) { fputs("登记表更新失败\n", stderr); rc = FP_IO; }
        if (!rc) puts("已删除");
    }
    if (rc) fprintf(stderr, "失败：%s\n", why(&d, rc));
    fp_shutdown(&d);
    fp_usb_close(&d);
    return rc ? 1 : 0;
}
