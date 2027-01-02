// t14p-displayprobe: prints the online displays, their current mode and all advertised modes as JSON.
// Used by tools/verify.py to prove resolution (3072x1920) and 120 Hz instead of guessing from text.
//
// Usage: t14p-displayprobe [--json]
// Exit 0 when at least one online display was read, 1 otherwise.
import CoreGraphics
import Foundation

@main
struct DisplayProbe {
    static func emit(_ obj: [String: Any], _ code: Int32) -> Never {
        if let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]),
           let text = String(data: data, encoding: .utf8) {
            print(text)
        } else {
            print("{\"ok\":false,\"detail\":\"json encoding failed\"}")
        }
        exit(code)
    }

    static func modeInfo(_ mode: CGDisplayMode) -> [String: Any] {
        let logicalWidth = max(Int(mode.width), 1)
        let logicalHeight = max(Int(mode.height), 1)
        let pixelWidth = Int(mode.pixelWidth)
        let pixelHeight = Int(mode.pixelHeight)
        return [
            "width": logicalWidth,
            "height": logicalHeight,
            "pixel_width": pixelWidth,
            "pixel_height": pixelHeight,
            "scale_x": Double(pixelWidth) / Double(logicalWidth),
            "scale_y": Double(pixelHeight) / Double(logicalHeight),
            "hidpi": pixelWidth > logicalWidth && pixelHeight > logicalHeight,
            "refresh_hz": Double(mode.refreshRate),
        ]
    }

    static func main() {
        var online = [CGDirectDisplayID](repeating: 0, count: 16)
        var count: UInt32 = 0
        let err = CGGetOnlineDisplayList(UInt32(online.count), &online, &count)
        guard err == .success, count > 0 else {
            emit(["ok": false, "displays": [], "detail": "CGGetOnlineDisplayList error \(err.rawValue)"], 1)
        }
        let mainID = CGMainDisplayID()
        var displays: [[String: Any]] = []
        for i in 0..<Int(count) {
            let id = online[i]
            // 外接屏成为主屏后，仍按物理内置属性识别本机面板，不能按显示器枚举顺序猜测。
            var info: [String: Any] = ["id": Int(id), "is_main": id == mainID,
                                       "is_builtin": CGDisplayIsBuiltin(id) != 0]
            if let current = CGDisplayCopyDisplayMode(id) {
                info["current"] = modeInfo(current)
            }
            var modes: [[String: Any]] = []
            let opts = [kCGDisplayShowDuplicateLowResolutionModes: kCFBooleanTrue] as CFDictionary
            if let list = CGDisplayCopyAllDisplayModes(id, opts) as? [CGDisplayMode] {
                for mode in list {
                    modes.append(modeInfo(mode))
                }
            }
            info["modes"] = modes
            displays.append(info)
        }
        emit(["ok": true, "main_display": Int(mainID), "displays": displays], 0)
    }
}
