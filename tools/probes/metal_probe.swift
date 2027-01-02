// t14p-metalprobe: creates the default Metal device, clears a 64x64 BGRA texture to red through a
// render pass, copies it to a shared buffer and checks every pixel on the CPU.  No third-party
// dependency; compiles with the macOS command line tools (`swiftc -O metal_probe.swift`).
//
// Usage: t14p-metalprobe [--json] [--stress]
//   --stress   run 240 command buffers instead of 1 (used by the stability loop)
// Exit: 0 when device + render + readback all pass, 1 otherwise.  Always prints one JSON line.
import Foundation
import Metal

@main
struct MetalProbe {
    static func emit(_ obj: [String: Any], _ code: Int32) -> Never {
        if let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]),
           let text = String(data: data, encoding: .utf8) {
            print(text)
        } else {
            print("{\"ok\":false,\"detail\":\"json encoding failed\"}")
        }
        exit(code)
    }

    static func main() {
        let args = CommandLine.arguments
        let stress = args.contains("--stress")
        let iterations = stress ? 240 : 1

        guard let device = MTLCreateSystemDefaultDevice() else {
            emit(["ok": false, "device_name": "", "readback_ok": false, "iterations": iterations,
                  "detail": "MTLCreateSystemDefaultDevice returned nil"], 1)
        }
        guard let queue = device.makeCommandQueue() else {
            emit(["ok": false, "device_name": device.name, "readback_ok": false, "iterations": iterations,
                  "detail": "makeCommandQueue failed"], 1)
        }

        let width = 64
        let height = 64
        let rowBytes = width * 4
        let desc = MTLTextureDescriptor.texture2DDescriptor(
            pixelFormat: .bgra8Unorm, width: width, height: height, mipmapped: false)
        desc.usage = [.renderTarget, .shaderRead]
        desc.storageMode = device.hasUnifiedMemory ? .shared : .managed
        guard let texture = device.makeTexture(descriptor: desc) else {
            emit(["ok": false, "device_name": device.name, "readback_ok": false, "iterations": iterations,
                  "detail": "makeTexture failed"], 1)
        }
        guard let readback = device.makeBuffer(length: rowBytes * height, options: .storageModeShared) else {
            emit(["ok": false, "device_name": device.name, "readback_ok": false, "iterations": iterations,
                  "detail": "makeBuffer failed"], 1)
        }

        func renderOnce() -> String? {
            guard let cmd = queue.makeCommandBuffer() else { return "makeCommandBuffer failed" }
            let rpd = MTLRenderPassDescriptor()
            rpd.colorAttachments[0].texture = texture
            rpd.colorAttachments[0].loadAction = .clear
            rpd.colorAttachments[0].storeAction = .store
            rpd.colorAttachments[0].clearColor = MTLClearColor(red: 1.0, green: 0.0, blue: 0.0, alpha: 1.0)
            guard let enc = cmd.makeRenderCommandEncoder(descriptor: rpd) else {
                return "makeRenderCommandEncoder failed"
            }
            enc.endEncoding()
            guard let blit = cmd.makeBlitCommandEncoder() else { return "makeBlitCommandEncoder failed" }
            blit.copy(from: texture,
                      sourceSlice: 0, sourceLevel: 0,
                      sourceOrigin: MTLOrigin(x: 0, y: 0, z: 0),
                      sourceSize: MTLSize(width: width, height: height, depth: 1),
                      to: readback, destinationOffset: 0,
                      destinationBytesPerRow: rowBytes, destinationBytesPerImage: rowBytes * height)
            if texture.storageMode == .managed {
                blit.synchronize(resource: texture)
            }
            blit.endEncoding()
            cmd.commit()
            cmd.waitUntilCompleted()
            if let err = cmd.error {
                return "command buffer error: \(err)"
            }
            return nil
        }

        var failure: String? = nil
        for _ in 0..<iterations {
            if let err = renderOnce() {
                failure = err
                break
            }
        }
        if let err = failure {
            emit(["ok": false, "device_name": device.name, "metal3": device.supportsFamily(.metal3),
                  "low_power": device.isLowPower, "headless": device.isHeadless,
                  "readback_ok": false, "iterations": iterations, "detail": err], 1)
        }

        let ptr = readback.contents().bindMemory(to: UInt8.self, capacity: rowBytes * height)
        var bad = 0
        for i in 0..<(width * height) {
            let o = i * 4
            // BGRA8: red = B 0, G 0, R 255, A 255 (allow small tolerance for format rounding)
            if ptr[o] > 8 || ptr[o + 1] > 8 || ptr[o + 2] < 247 || ptr[o + 3] < 247 {
                bad += 1
            }
        }
        let readbackOK = bad == 0
        let result: [String: Any] = [
            "ok": readbackOK,
            "device_name": device.name,
            "metal3": device.supportsFamily(.metal3),
            "low_power": device.isLowPower,
            "headless": device.isHeadless,
            "readback_ok": readbackOK,
            "bad_pixels": bad,
            "iterations": iterations,
            "detail": readbackOK ? "render + readback OK" : "render readback mismatch",
        ]
        emit(result, readbackOK ? 0 : 1)
    }
}
