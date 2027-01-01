// 只为编译 libfprint 的 bmkt_message.c 提供它用到的几个 GLib 名称，避免引入整个 GLib。
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define G_N_ELEMENTS(a) (sizeof(a) / sizeof((a)[0]))
#define g_warning(...) (fprintf(stderr, __VA_ARGS__), fputc('\n', stderr))
