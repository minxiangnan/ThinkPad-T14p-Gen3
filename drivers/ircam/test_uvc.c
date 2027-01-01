// 检查描述符解析：正常数据能找到微软扩展单元，截断或改坏的数据不会越界。
#include "uvc_desc.h"
#include <assert.h>
#include <stdlib.h>
int main(void) {
    uint8_t d[] = {9, 2, 0, 0, 2, 1, 0, 0x80, 50,
        9, 4, 2, 0, 1, 0x0E, 1, 0, 0,
        27, 0x24, 6, 9, 0xDC, 0x95, 0x3F, 0x0F, 0x32, 0x26, 0x4E, 0x4C, 0x92, 0xC9, 0xA0, 0x47, 0x82, 0xF4, 0x3B, 0xC8, 8, 1, 1, 2, 0x20, 0, 0,
        9, 4, 3, 0, 0, 0x0E, 2, 0, 0,
        27, 0x24, 4, 1, 1, 'Y', 'U', 'Y', '2', 0, 0, 0x10, 0, 0x80, 0, 0, 0xAA, 0, 0x38, 0x9B, 0x71, 16, 1, 0, 0, 0, 0,
        30, 0x24, 5, 1, 0, 0x80, 2, 0x68, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x15, 0x16, 5, 0, 1, 0x15, 0x16, 5, 0};
    struct uvc_xu x = uvc_parse(d, sizeof(d), stdout);
    assert(x.found && x.unit == 9 && x.intf == 2 && (x.controls >> 5 & 1));
    FILE *null = fopen("/dev/null", "w");
    for (size_t n = 0; n < sizeof(d); n++) { uint8_t *h = malloc(n + 1); memcpy(h, d, n); uvc_parse(h, n, null); free(h); }
    srand(1);
    for (int i = 0; i < 100000; i++) {
        uint8_t *h = malloc(sizeof(d));
        memcpy(h, d, sizeof(d));
        for (int k = 0; k < 4; k++) h[rand() % sizeof(d)] = (uint8_t)rand();
        uvc_parse(h, sizeof(d), null);
        free(h);
    }
    puts("uvc: ok");
}
