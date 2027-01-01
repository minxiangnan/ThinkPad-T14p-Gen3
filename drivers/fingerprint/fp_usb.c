// 通过 IOKit 访问 06CB:00F9。全部在用户态完成，不需要内核扩展，出错最多是本程序退出，不影响系统稳定。
#include "fp.h"
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/usb/IOUSBLib.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

struct usb { IOUSBDeviceInterface500 **dev; IOUSBInterfaceInterface500 **intf; UInt8 out, in, irq; CFRunLoopSourceRef src; bool dev_open; };

static void *plugin(io_service_t s, CFUUIDRef type, CFUUIDRef iid) {
    IOCFPlugInInterface **p = NULL;
    SInt32 score;
    void *out = NULL;
    if (IOCreatePlugInInterfaceForService(s, type, kIOCFPlugInInterfaceID, &p, &score) || !p) return NULL;
    (*p)->QueryInterface(p, CFUUIDGetUUIDBytes(iid), (LPVOID *)&out);
    (*p)->Release(p);
    return out;
}

static int usb_send(void *c, const uint8_t *data, size_t len) {
    struct usb *u = c;
    IOReturn r = (*u->intf)->WritePipeTO(u->intf, u->out, (void *)(uintptr_t)data, (UInt32)len, 1000, 1000);
    return r == kIOReturnSuccess ? FP_OK : FP_IO;
}

static int usb_recv(void *c, uint8_t *buf, size_t cap, size_t *len) {
    struct usb *u = c;
    UInt32 n = (UInt32)cap;
    IOReturn r = (*u->intf)->ReadPipeTO(u->intf, u->in, buf, &n, 5000, 5000);
    if (r != kIOReturnSuccess) { (*u->intf)->ClearPipeStallBothEnds(u->intf, u->in); return FP_IO; }
    *len = n;
    return FP_OK;
}

struct async { bool done; IOReturn rc; UInt32 n; };
static void irq_done(void *ctx, IOReturn rc, void *arg0) {
    struct async *a = ctx;
    a->done = true; a->rc = rc; a->n = (UInt32)(uintptr_t)arg0;
}

// 中断端点不支持带超时的同步读取，因此用异步读取加运行循环；超时后中止，并等回调返回才释放缓冲区。
static int usb_wait(void *c, int timeout_ms) {
    struct usb *u = c;
    CFAbsoluteTime end = CFAbsoluteTimeGetCurrent() + timeout_ms / 1000.0;
    for (;;) {
        uint8_t b[8] = {0};
        struct async a = {0};
        if ((*u->intf)->ReadPipeAsync(u->intf, u->irq, b, 7, irq_done, &a) != kIOReturnSuccess) return FP_IO;
        while (!a.done) {
            double left = end - CFAbsoluteTimeGetCurrent();
            if (left <= 0) {
                (*u->intf)->AbortPipe(u->intf, u->irq);
                while (!a.done) CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.1, true);
                if (a.rc == kIOReturnSuccess && a.n && (b[0] & 4)) return FP_OK;   // 中止前刚好到达
                return FP_TIMEOUT;
            }
            CFRunLoopRunInMode(kCFRunLoopDefaultMode, left, true);
        }
        if (a.rc != kIOReturnSuccess) return FP_IO;
        if (a.n && (b[0] & 4)) return FP_OK;       // 位 2：有消息等待读取
    }
}

static io_service_t find_interface(IOUSBDeviceInterface500 **dev) {
    IOUSBFindInterfaceRequest q = {kIOUSBFindInterfaceDontCare, kIOUSBFindInterfaceDontCare, kIOUSBFindInterfaceDontCare, kIOUSBFindInterfaceDontCare};
    io_iterator_t it = 0;
    if ((*dev)->CreateInterfaceIterator(dev, &q, &it)) return 0;
    io_service_t s = IOIteratorNext(it);
    IOObjectRelease(it);
    return s;
}

int fp_usb_open(struct fp_dev *d) {
    *d = (struct fp_dev){0};
    CFMutableDictionaryRef m = IOServiceMatching("IOUSBHostDevice");
    int vid = 0x06CB, pid = 0x00F9;
    CFNumberRef v = CFNumberCreate(NULL, kCFNumberIntType, &vid), p = CFNumberCreate(NULL, kCFNumberIntType, &pid);
    CFDictionarySetValue(m, CFSTR("idVendor"), v);
    CFDictionarySetValue(m, CFSTR("idProduct"), p);
    CFRelease(v); CFRelease(p);
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, m);
    if (!s) return FP_IO;

    struct usb *u = calloc(1, sizeof(*u));
    if (!u) { IOObjectRelease(s); return FP_IO; }
    d->io = (struct fp_io){u, usb_send, usb_recv, usb_wait};
    u->dev = plugin(s, kIOUSBDeviceUserClientTypeID, kIOUSBDeviceInterfaceID500);
    IOObjectRelease(s);
    if (!u->dev) goto fail;

    // 厂商自定义类设备没有系统驱动，macOS 可能不会替它选择配置，此时要自己设置，接口才会出现。
    UInt8 cfg = 0;
    (*u->dev)->GetConfiguration(u->dev, &cfg);
    if (!cfg) {
        IOUSBConfigurationDescriptorPtr desc;
        if ((*u->dev)->USBDeviceOpen(u->dev)) goto fail;
        u->dev_open = true;
        if ((*u->dev)->GetConfigurationDescriptorPtr(u->dev, 0, &desc) ||
            (*u->dev)->SetConfiguration(u->dev, desc->bConfigurationValue)) goto fail;
    }
    io_service_t is = 0;
    for (int i = 0; i < 20 && !(is = find_interface(u->dev)); i++) usleep(50000);
    if (!is) goto fail;
    u->intf = plugin(is, kIOUSBInterfaceUserClientTypeID, kIOUSBInterfaceInterfaceID500);
    IOObjectRelease(is);
    if (!u->intf) goto fail;
    if ((*u->intf)->USBInterfaceOpen(u->intf)) {          // 独占打开：另一个程序正在使用时失败
        (*u->intf)->Release(u->intf);
        u->intf = NULL;
        goto fail;
    }
    UInt8 n = 0;
    (*u->intf)->GetNumEndpoints(u->intf, &n);
    for (UInt8 i = 1; i <= n; i++) {
        UInt8 dir, num, type, interval;
        UInt16 max;
        if ((*u->intf)->GetPipeProperties(u->intf, i, &dir, &num, &type, &max, &interval)) continue;
        if (num == 1 && type == kUSBBulk) *(dir == kUSBOut ? &u->out : &u->in) = i;
        if (num == 3 && type == kUSBInterrupt) u->irq = i;
    }
    if (!u->out || !u->in || !u->irq || (*u->intf)->CreateInterfaceAsyncEventSource(u->intf, &u->src)) goto fail;
    CFRunLoopAddSource(CFRunLoopGetCurrent(), u->src, kCFRunLoopDefaultMode);
    return FP_OK;
fail:
    fp_usb_close(d);
    return FP_IO;
}

void fp_usb_close(struct fp_dev *d) {
    struct usb *u = d->io.ctx;
    if (!u) return;
    if (u->src) CFRunLoopRemoveSource(CFRunLoopGetCurrent(), u->src, kCFRunLoopDefaultMode);
    if (u->intf) { (*u->intf)->USBInterfaceClose(u->intf); (*u->intf)->Release(u->intf); }
    if (u->dev) { if (u->dev_open) (*u->dev)->USBDeviceClose(u->dev); (*u->dev)->Release(u->dev); }
    free(u);
    d->io.ctx = NULL;
}
