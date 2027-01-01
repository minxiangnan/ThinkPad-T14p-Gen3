// PAM 模块：让 sudo 可以用指纹代替密码。以 “auth sufficient” 方式配置在 /etc/pam.d/sudo_local。
//
// 安全原则：只有“本机按下的、属于当前用户的、由 t14p-fp 录入的指纹”才返回成功；
// 其余任何情况（没有设备、超时、不匹配、通信出错、远程登录）都返回失败，由系统继续要求输入密码。
#include "fp.h"
#include <pwd.h>
#include <security/pam_appl.h>
#include <security/pam_modules.h>
#include <stdlib.h>
#include <unistd.h>

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argc; (void)argv;
    // 不以 root 运行时读不到登记表；远程会话中的用户不在电脑旁，避免旁人误按放行。
    if (geteuid() != 0 || getenv("SSH_CONNECTION") || getenv("SSH_TTY")) return PAM_AUTH_ERR;
    const void *rhost = NULL;
    if (pam_get_item(pamh, PAM_RHOST, &rhost) == PAM_SUCCESS && rhost && *(const char *)rhost) return PAM_AUTH_ERR;
    const char *user = NULL;
    if (pam_get_user(pamh, &user, NULL) != PAM_SUCCESS || !user) return PAM_AUTH_ERR;
    struct passwd *pw = getpwnam(user);
    if (!pw) return PAM_AUTH_ERR;
    uid_t uid = pw->pw_uid;

    struct fp_dev d;
    if (fp_usb_open(&d)) return PAM_AUTH_ERR;
    int result = PAM_AUTH_ERR;
    if (fp_init(&d) == FP_OK) {
        for (int i = 0; i < 3 && result != PAM_SUCCESS; i++) {
            if (!(flags & PAM_SILENT)) {
                const struct pam_conv *conv = NULL;
                if (pam_get_item(pamh, PAM_CONV, (const void **)&conv) == PAM_SUCCESS && conv && conv->conv) {
                    struct pam_message m = {PAM_TEXT_INFO, i ? "请再按一次指纹" : "请按指纹，10 秒后改用密码"};
                    const struct pam_message *mp = &m;
                    struct pam_response *r = NULL;
                    conv->conv(1, &mp, &r, conv->appdata_ptr);
                    free(r);
                }
            }
            char id[BMKT_MAX_USER_ID_LEN + 1];
            int rc = fp_identify(&d, 10, id);
            if (rc == FP_OK && fp_store_match(FP_STORE, uid, id)) result = PAM_SUCCESS;
            else if (rc != FP_OK && rc != FP_NO_MATCH && rc != FP_RETRY) break;     // 超时或故障：直接改用密码
        }
        fp_shutdown(&d);
    }
    fp_usb_close(&d);
    return result;
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh; (void)flags; (void)argc; (void)argv;
    return PAM_SUCCESS;
}
