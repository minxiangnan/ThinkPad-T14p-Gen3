// 用 T14p 实际采集的 NHLT 离线检查麦克风配置解析，并用截断和改坏的表检查边界。
// 编译与运行由 tools/build_mic.sh 自动完成；也可手动：clang -fsanitize=address,undefined ... && ./test t14p-dump/acpi/nhlt.dat
#include "nhlt_dmic.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *f = fopen(argv[1], "rb");
    assert(f);
    static uint8_t t[65536];
    uint32_t n = (uint32_t)fread(t, 1, sizeof(t), f);
    fclose(f);

    struct NhltDmic c;
    assert(nhltFindDmic(t, n, &c));
    assert(c.pdm == 1 && c.len == 1544);   // 本机：PDM1，配置块 1544 字节

    // 每个截断长度都放进大小刚好的堆内存，越界读取会被 AddressSanitizer 抓住。
    for (uint32_t k = 0; k < n; k++) {
        uint8_t *h = malloc(k ? k : 1);
        memcpy(h, t, k);
        assert(!nhltFindDmic(h, k, &c));
        free(h);
    }
    // 随机改坏字节：结果可以成功也可以失败，但返回的区间必须在表内。
    srand(1);
    for (int i = 0; i < 200000; i++) {
        uint8_t *h = malloc(n);
        memcpy(h, t, n);
        for (int j = 0; j < 4; j++) h[4 + rand() % (i % 2 ? 120 : n - 4)] = (uint8_t)rand();
        if (nhltFindDmic(h, n, &c)) assert(c.blob >= h && c.blob + c.len <= h + n && c.pdm < 4);
        free(h);
    }
    puts("nhlt_dmic: ok (PDM1, 1544 bytes)");
    return 0;
}
