// t14p-ircam：T14p 摄像头（30C9:00EC）的诊断与红外画面采集工具。
//
//   t14p-ircam info                列出 USB 描述符中的全部画面格式、扩展单元，以及 macOS 识别到的摄像头
//   t14p-ircam capture <目录>      从每个 T14p 摄像头各拍 5 张图，并报告平均亮度；用来确认红外画面能否读出
//   t14p-ircam emitter on|off      通过微软定义的标准控制项开关红外补光灯（先运行 info 确认支持）
//
// 第一步只解决“能不能读出红外画面”。人脸识别与解锁要等实测有画面之后再做。图片只存本机，不要提交到仓库。
#import <AVFoundation/AVFoundation.h>
#import <CoreImage/CoreImage.h>
#import <ImageIO/ImageIO.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/usb/IOUSBLib.h>
#include "uvc_desc.h"

static IOUSBDeviceInterface500 **openCamera(void) {
    NSMutableDictionary *m = CFBridgingRelease(IOServiceMatching("IOUSBHostDevice"));
    m[@"idVendor"] = @0x30C9; m[@"idProduct"] = @0x00EC;
    io_service_t s = IOServiceGetMatchingService(kIOMainPortDefault, (CFDictionaryRef)CFBridgingRetain(m));
    if (!s) return NULL;
    IOCFPlugInInterface **p = NULL;
    SInt32 score;
    IOUSBDeviceInterface500 **dev = NULL;
    if (!IOCreatePlugInInterfaceForService(s, kIOUSBDeviceUserClientTypeID, kIOCFPlugInInterfaceID, &p, &score) && p) {
        (*p)->QueryInterface(p, CFUUIDGetUUIDBytes(kIOUSBDeviceInterfaceID500), (LPVOID *)&dev);
        (*p)->Release(p);
    }
    IOObjectRelease(s);
    return dev;
}

static struct uvc_xu describe(IOUSBDeviceInterface500 **dev, FILE *out) {
    IOUSBConfigurationDescriptorPtr c;
    if ((*dev)->GetConfigurationDescriptorPtr(dev, 0, &c)) return (struct uvc_xu){0};
    return uvc_parse((const uint8_t *)c, USBToHostWord(c->wTotalLength), out);
}

// UVC 扩展单元的类请求。不需要独占设备，系统自带的摄像头驱动可以继续工作。
static IOReturn xuRequest(IOUSBDeviceInterface500 **dev, struct uvc_xu xu, UInt8 request, void *data, UInt16 len) {
    IOUSBDevRequestTO r = {
        .bmRequestType = USBmakebmRequestType(request & 0x80 ? kUSBIn : kUSBOut, kUSBClass, kUSBInterface),
        .bRequest = request, .wValue = MS_XU_FACE_AUTH << 8, .wIndex = (UInt16)(xu.unit << 8 | xu.intf),
        .wLength = len, .pData = data, .noDataTimeout = 1000, .completionTimeout = 1000};
    return (*dev)->DeviceRequestTO(dev, &r);
}

static int emitter(bool on) {
    IOUSBDeviceInterface500 **dev = openCamera();
    if (!dev) { puts("没有找到 30C9:00EC 摄像头"); return 1; }
    int result = 1;
    struct uvc_xu xu = describe(dev, NULL);
    uint8_t lenb[2] = {0}, max[64] = {0}, def[64] = {0}, now[64] = {0};
    if (!xu.found || !(xu.controls >> (MS_XU_FACE_AUTH - 1) & 1)) {
        puts("固件没有声明标准的红外补光控制项，不发送任何命令");
    } else if (xuRequest(dev, xu, 0x85, lenb, 2)) {             // GET_LEN
        puts("读取控制项长度失败");
    } else {
        UInt16 n = lenb[0] | lenb[1] << 8;
        // 格式：1 字节条目数，随后每条为 1 字节接口号 + 2 字节模式。模式 1 = 关闭，2 = 交替补光，4 = 背景相减。
        if (n < 4 || n > sizeof(max) || xuRequest(dev, xu, 0x83, max, n) || xuRequest(dev, xu, 0x87, def, n) || max[0] < 1) {
            puts("控制项的内容与标准不符，不发送任何命令");
        } else {
            uint8_t set[64];
            memcpy(set, def, sizeof(set));
            uint8_t modes = max[2], mode = on ? (modes & 2 ? 2 : modes & 4) : modes & 1;
            set[0] = 1; set[1] = max[1]; set[2] = mode; set[3] = 0;
            if (!mode) puts("固件不支持这个模式");
            else if (xuRequest(dev, xu, 0x01, set, n)) puts("设置失败");
            else {
                xuRequest(dev, xu, 0x81, now, n);
                printf("接口 %u：模式已设为 %u，读回 %u\n", set[1], mode, now[2]);
                result = now[2] == mode ? 0 : 1;
            }
        }
    }
    (*dev)->Release(dev);
    return result;
}

static NSArray<AVCaptureDevice *> *cameras(void) {
    NSMutableArray *types = [@[AVCaptureDeviceTypeBuiltInWideAngleCamera] mutableCopy];
    if (@available(macOS 14.0, *)) [types addObject:AVCaptureDeviceTypeExternal];
    return [AVCaptureDeviceDiscoverySession discoverySessionWithDeviceTypes:types mediaType:AVMediaTypeVideo
                                                                  position:AVCaptureDevicePositionUnspecified].devices;
}

static int info(void) {
    IOUSBDeviceInterface500 **dev = openCamera();
    if (dev) { puts("== USB 描述符"); describe(dev, stdout); (*dev)->Release(dev); }
    else puts("没有找到 30C9:00EC 摄像头");
    puts("== macOS 识别到的摄像头");
    for (AVCaptureDevice *c in cameras()) {
        printf("%s（%s）\n", c.localizedName.UTF8String, c.modelID.UTF8String);
        for (AVCaptureDeviceFormat *f in c.formats) {
            CMVideoDimensions s = CMVideoFormatDescriptionGetDimensions(f.formatDescription);
            FourCharCode t = CFSwapInt32HostToBig(CMFormatDescriptionGetMediaSubType(f.formatDescription));
            printf("  %dx%d %.4s 最高 %.0f 帧/秒\n", s.width, s.height, (char *)&t, f.videoSupportedFrameRateRanges.firstObject.maxFrameRate);
        }
    }
    return dev ? 0 : 1;
}

@interface Grabber : NSObject <AVCaptureVideoDataOutputSampleBufferDelegate>
@property NSString *prefix;
@property int seen, saved;
@property dispatch_semaphore_t done;
@end
@implementation Grabber
- (void)captureOutput:(AVCaptureOutput *)o didOutputSampleBuffer:(CMSampleBufferRef)b fromConnection:(AVCaptureConnection *)c {
    // 跳过最初 10 帧，等自动曝光稳定；之后每隔 3 帧存一张，这样能看出补光灯是否在交替闪烁
    self.seen++;
    if (self.seen <= 10 || self.seen % 3 || self.saved >= 5) return;
    CVPixelBufferRef p = CMSampleBufferGetImageBuffer(b);
    if (!p) return;
    CVPixelBufferLockBaseAddress(p, kCVPixelBufferLock_ReadOnly);
    const uint8_t *px = CVPixelBufferGetBaseAddress(p);
    size_t w = CVPixelBufferGetWidth(p), h = CVPixelBufferGetHeight(p), stride = CVPixelBufferGetBytesPerRow(p);
    uint64_t sum = 0, cnt = 0;
    for (size_t y = 0; y < h; y += 4) for (size_t x = 0; x < w; x += 4, cnt++) sum += px[y * stride + x * 4 + 1];
    CVPixelBufferUnlockBaseAddress(p, kCVPixelBufferLock_ReadOnly);
    NSString *path = [NSString stringWithFormat:@"%@-%d.png", self.prefix, ++_saved];
    CIImage *img = [CIImage imageWithCVPixelBuffer:p];
    CGColorSpaceRef cs = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    NSError *err = nil;
    [[CIContext context] writePNGRepresentationOfImage:img toURL:[NSURL fileURLWithPath:path] format:kCIFormatRGBA8 colorSpace:cs options:@{} error:&err];
    CGColorSpaceRelease(cs);
    printf("  %zux%zu，平均亮度 %llu/255 -> %s\n", w, h, cnt ? sum / cnt : 0, err ? err.localizedDescription.UTF8String : path.UTF8String);
    if (self.saved == 5) dispatch_semaphore_signal(self.done);
}
@end

static int capture(NSString *dir) {
    dispatch_semaphore_t ask = dispatch_semaphore_create(0);
    __block BOOL ok = NO;
    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeVideo completionHandler:^(BOOL g) { ok = g; dispatch_semaphore_signal(ask); }];
    dispatch_semaphore_wait(ask, DISPATCH_TIME_FOREVER);
    if (!ok) { puts("没有摄像头权限：请在“系统设置 → 隐私与安全性 → 摄像头”里允许终端"); return 1; }
    [NSFileManager.defaultManager createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions: @0700} error:nil];
    int got = 0, index = 0;
    for (AVCaptureDevice *c in cameras()) {
        // 型号字符串形如 “UVC Camera VendorID_12489 ProductID_236”，12489 = 0x30C9，236 = 0x00EC
        if (![c.modelID containsString:@"VendorID_12489 ProductID_236"]) continue;
        printf("%s\n", c.localizedName.UTF8String);
        AVCaptureSession *s = [AVCaptureSession new];
        AVCaptureDeviceInput *in = [AVCaptureDeviceInput deviceInputWithDevice:c error:nil];
        AVCaptureVideoDataOutput *out = [AVCaptureVideoDataOutput new];
        out.videoSettings = @{(id)kCVPixelBufferPixelFormatTypeKey: @(kCVPixelFormatType_32BGRA)};
        Grabber *g = [Grabber new];
        g.prefix = [dir stringByAppendingPathComponent:[NSString stringWithFormat:@"camera%d", ++index]];
        g.done = dispatch_semaphore_create(0);
        [out setSampleBufferDelegate:g queue:dispatch_queue_create("t14p.ircam", DISPATCH_QUEUE_SERIAL)];
        if (!in || ![s canAddInput:in] || ![s canAddOutput:out]) { puts("  无法打开"); continue; }
        [s addInput:in]; [s addOutput:out];
        [s startRunning];
        if (dispatch_semaphore_wait(g.done, dispatch_time(DISPATCH_TIME_NOW, 10 * NSEC_PER_SEC))) printf("  10 秒内只收到 %d 帧\n", g.seen);
        else got++;
        [s stopRunning];
    }
    if (!index) puts("macOS 没有识别到 T14p 的摄像头，请运行 info 并保存输出");
    else if (index == 1) puts("只识别到一个摄像头，说明红外接口没有被系统接管，需要改用自行编写的 UVC 读取程序");
    return got ? 0 : 1;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *cmd = argc > 1 ? @(argv[1]) : @"", *arg = argc > 2 ? @(argv[2]) : @"";
        if ([cmd isEqual:@"info"]) return info();
        if ([cmd isEqual:@"capture"] && arg.length) return capture(arg);
        if ([cmd isEqual:@"emitter"] && ([arg isEqual:@"on"] || [arg isEqual:@"off"])) return emitter([arg isEqual:@"on"]);
        fputs("用法：t14p-ircam info | capture <目录> | emitter on|off\n", stderr);
        return 2;
    }
}
