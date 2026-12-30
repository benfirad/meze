import AppKit
import Foundation

// Generates a 1024x1024 minimal KAREN Fox macOS App Icon PNG.
let args = CommandLine.arguments
let outPath = args.count > 1 ? args[1] : "AppIcon-1024.png"
let size: CGFloat = 1024

guard let rep = NSBitmapImageRep(
    bitmapDataPlanes: nil,
    pixelsWide: Int(size),
    pixelsHigh: Int(size),
    bitsPerSample: 8,
    samplesPerPixel: 4,
    hasAlpha: true,
    isPlanar: false,
    colorSpaceName: .deviceRGB,
    bytesPerRow: 0,
    bitsPerPixel: 0
) else {
    fputs("Failed to allocate bitmap\n", stderr)
    exit(1)
}

NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
guard let ctx = NSGraphicsContext.current?.cgContext else { exit(1) }

let rect = CGRect(x: 0, y: 0, width: size, height: size)
let pad: CGFloat = 92
let squircle = rect.insetBy(dx: pad, dy: pad)
let bgPath = CGPath(roundedRect: squircle, cornerWidth: 192, cornerHeight: 192, transform: nil)

// Clean warm charcoal background
ctx.addPath(bgPath)
ctx.setFillColor(CGColor(red: 0.095, green: 0.086, blue: 0.082, alpha: 1.0))
ctx.fillPath()

ctx.addPath(bgPath)
ctx.setStrokeColor(CGColor(red: 0.91, green: 0.42, blue: 0.17, alpha: 0.30))
ctx.setLineWidth(5)
ctx.strokePath()

// Map 64x64 SVG coordinates (top-left origin) into 1024x1024 (bottom-left Cocoa origin)
let scale: CGFloat = 11.4
let ox: CGFloat = (size - 64 * scale) / 2
let oy: CGFloat = (size - 64 * scale) / 2
func pt(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
    CGPoint(x: ox + x * scale, y: size - (oy + y * scale))
}
func fillPoly(_ pts: [(CGFloat, CGFloat)], color: CGColor) {
    ctx.setFillColor(color)
    ctx.beginPath()
    for (idx, p) in pts.enumerated() {
        if idx == 0 { ctx.move(to: pt(p.0, p.1)) } else { ctx.addLine(to: pt(p.0, p.1)) }
    }
    ctx.closePath()
    ctx.fillPath()
}

let foxOrange = CGColor(red: 0.91, green: 0.416, blue: 0.173, alpha: 1.0)
let foxCream = CGColor(red: 0.969, green: 0.906, blue: 0.827, alpha: 1.0)
let foxDark = CGColor(red: 0.11, green: 0.095, blue: 0.086, alpha: 1.0)

// Ears
fillPoly([(10, 12), (25, 24), (14, 34)], color: foxOrange)
fillPoly([(54, 12), (39, 24), (50, 34)], color: foxOrange)
fillPoly([(14, 17), (22, 24), (16, 29)], color: foxDark)
fillPoly([(50, 17), (42, 24), (48, 29)], color: foxDark)

// Head
fillPoly([(14, 34), (25, 24), (39, 24), (50, 34), (32, 54)], color: foxOrange)

// Cream cheeks
fillPoly([(14, 34), (25, 38), (32, 54)], color: foxCream)
fillPoly([(50, 34), (39, 38), (32, 54)], color: foxCream)

// Eyes
ctx.setFillColor(foxDark)
let leftEye = pt(24.5, 34)
let rightEye = pt(39.5, 34)
let eyeR = 2.2 * scale
ctx.addArc(center: leftEye, radius: eyeR, startAngle: 0, endAngle: .pi * 2, clockwise: false)
ctx.fillPath()
ctx.addArc(center: rightEye, radius: eyeR, startAngle: 0, endAngle: .pi * 2, clockwise: false)
ctx.fillPath()

// Nose
fillPoly([(28.5, 47), (35.5, 47), (32, 52.5)], color: foxDark)

NSGraphicsContext.restoreGraphicsState()

if let pngData = rep.representation(using: .png, properties: [:]) {
    try pngData.write(to: URL(fileURLWithPath: outPath))
} else {
    fputs("Failed to encode PNG\n", stderr)
    exit(1)
}
