// Make the app icons from the settings page's icon (asd/web_static/icon.svg):
//   mac/Resources/AppIcon.icns     the Mac app
//   windows/icon.ico               the Windows installer and tray (PNG images inside an .ico)
//
//     swift mac/tools/make_icon.swift      (from the app folder; needs macOS 14 or later to read SVG)

import AppKit

let root = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ".")
let svg = root.appendingPathComponent("asd/web_static/icon.svg")
guard let image = NSImage(contentsOf: svg) else { fatalError("can't read \(svg.path)") }

func png(_ side: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    NSGraphicsContext.current?.imageInterpolation = .high
    // Mac icons sit inside a margin (Apple's grid: 824 of 1024); the Windows ones fill the square.
    image.draw(in: NSRect(x: 0, y: 0, width: side, height: side))
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

func macPng(_ side: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                               bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    NSGraphicsContext.current?.imageInterpolation = .high
    let inset = CGFloat(side) * 100 / 1024
    image.draw(in: NSRect(x: inset, y: inset, width: CGFloat(side) - 2 * inset, height: CGFloat(side) - 2 * inset))
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

// Mac: an iconset, then iconutil.
let fm = FileManager.default
let iconset = fm.temporaryDirectory.appendingPathComponent("AppIcon.iconset")
try? fm.removeItem(at: iconset)
try fm.createDirectory(at: iconset, withIntermediateDirectories: true)
for side in [16, 32, 128, 256, 512] {
    try macPng(side).write(to: iconset.appendingPathComponent("icon_\(side)x\(side).png"))
    try macPng(side * 2).write(to: iconset.appendingPathComponent("icon_\(side)x\(side)@2x.png"))
}
let icns = root.appendingPathComponent("mac/Resources/AppIcon.icns")
let p = Process()
p.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
p.arguments = ["-c", "icns", iconset.path, "-o", icns.path]
try p.run()
p.waitUntilExit()
guard p.terminationStatus == 0 else { fatalError("iconutil failed") }
print("wrote \(icns.path)")

// Windows: an .ico holding PNGs (Windows Vista and later read these).
let sides = [16, 24, 32, 48, 64, 128, 256]
let images = sides.map(png)
var ico = Data()
func u16(_ v: Int) { var x = UInt16(v).littleEndian; ico.append(Data(bytes: &x, count: 2)) }
func u32(_ v: Int) { var x = UInt32(v).littleEndian; ico.append(Data(bytes: &x, count: 4)) }
u16(0); u16(1); u16(sides.count)
var offset = 6 + 16 * sides.count
for (side, data) in zip(sides, images) {
    ico.append(UInt8(side >= 256 ? 0 : side)); ico.append(UInt8(side >= 256 ? 0 : side))
    ico.append(0); ico.append(0)
    u16(1); u16(32); u32(data.count); u32(offset)
    offset += data.count
}
for data in images { ico.append(data) }
let icoURL = root.appendingPathComponent("windows/icon.ico")
try fm.createDirectory(at: icoURL.deletingLastPathComponent(), withIntermediateDirectories: true)
try ico.write(to: icoURL)
print("wrote \(icoURL.path)")
