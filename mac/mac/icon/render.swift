// Original Command Center icon. Coordinates run top to bottom on a 1024 pt grid.
import Foundation
import CoreGraphics
import ImageIO

let space = CGColorSpace(name: CGColorSpace.sRGB)!
func color(_ rgb: Int, _ alpha: CGFloat = 1) -> CGColor {
    let values = [16, 8, 0].map { CGFloat((rgb >> $0) & 255) / 255 }
    return CGColor(colorSpace: space, components: values + [alpha])!
}

let dark = color(0x030524)
let center = CGPoint(x: 512, y: 512)
let rotation = -CGFloat.pi / 15

func gradient(_ colors: [CGColor]) -> CGGradient {
    CGGradient(colorsSpace: space, colors: colors as CFArray, locations: nil)!
}
func fill(_ ctx: CGContext, _ colors: [CGColor], _ start: CGPoint, _ end: CGPoint) {
    ctx.drawLinearGradient(gradient(colors), start: start, end: end,
                           options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
}
func glow(_ ctx: CGContext, at p: CGPoint, radius: CGFloat, _ colors: [CGColor]) {
    ctx.drawRadialGradient(gradient(colors), startCenter: p, startRadius: 0,
                           endCenter: p, endRadius: radius, options: [])
}
func roundedTile() -> CGPath {
    let tile = CGMutablePath()
    // Smooth transition from long planar edges to the rounded corners.
    tile.move(to: CGPoint(x: 0, y: -412))
    for i in 0..<4 {
        let t = CGAffineTransform(rotationAngle: CGFloat(i) * .pi / 2)
        func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            CGPoint(x: x, y: y).applying(t)
        }
        tile.addLine(to: p(130, -412))
        tile.addCurve(to: p(354, -354), control1: p(246, -412), control2: p(303, -405))
        tile.addCurve(to: p(412, -130), control1: p(405, -303), control2: p(412, -246))
        tile.addLine(to: p(412, 0))
    }
    tile.closeSubpath()
    var move = CGAffineTransform(translationX: 512, y: 512)
    return tile.copy(using: &move)!
}

func drawTile(_ ctx: CGContext) {
    let tile = roundedTile()
    ctx.saveGState()
    let scale = ctx.ctm.a
    ctx.setShadow(offset: CGSize(width: 0, height: -18 * scale), blur: 32 * scale, color: color(0x00001a, 0.44))
    ctx.setFillColor(dark)
    ctx.addPath(tile)
    ctx.fillPath()
    ctx.restoreGState()
    ctx.saveGState()
    ctx.addPath(tile)
    ctx.clip()
    fill(ctx, [color(0x1d4284), color(0x111b4c), color(0x080c29)],
         CGPoint(x: 354, y: 100), CGPoint(x: 670, y: 924))
    glow(ctx, at: CGPoint(x: 200, y: 84), radius: 562,
        [color(0x45efff, 0.37), color(0x1499f0, 0.13), color(0x3085ff, 0)])
    glow(ctx, at: CGPoint(x: 912, y: 701), radius: 555,
        [color(0x6058ff, 0.36), color(0x7537ff, 0.08), color(0x6861ff, 0)])
    glow(ctx, at: center, radius: 433,
        [color(0x28dcff, 0.35), color(0x1414fa, 0.12), color(0x010724, 0)])
    // Recessed inner edge and a narrow cool reflected rim.
    ctx.addPath(tile)
    ctx.setLineWidth(24)
    ctx.setStrokeColor(color(0x030826, 0.20))
    ctx.strokePath()
    ctx.addPath(tile)
    ctx.replacePathWithStrokedPath()
    ctx.clip()
    fill(ctx, [color(0xd2fbff, 0.82), color(0x649ffe, 0.08), color(0x8899ff, 0.40)],
         CGPoint(x: 416, y: 100), CGPoint(x: 608, y: 924))
    ctx.restoreGState()
}

func ball(_ ctx: CGContext, _ p: CGPoint, _ radius: CGFloat, colors: [CGColor]) {
    ctx.saveGState()
    ctx.addEllipse(in: CGRect(x: p.x - radius, y: p.y - radius,
                              width: 2 * radius, height: 2 * radius))
    ctx.clip()
    let light = CGPoint(x: p.x - radius * 0.36, y: p.y - radius * 0.42)
    glow(ctx, at: light, radius: radius * 1.65, colors)
    ctx.restoreGState()
}

func drawAtom(_ ctx: CGContext, pixels: Int, template: Bool) {
    let small = pixels < 64
    let r: CGFloat = template ? 467 : (small ? 307 : 316)
    let b: CGFloat = template ? 183 : 129
    let thickness: CGFloat = template ? 69 : (pixels <= 16 ? 60 : (small ? 43 : 34))
    let rings: [[CGColor]] = [
        [color(0xe1ffff), color(0x68faf0), color(0x0bc9d1)],
        [color(0xcafaff), color(0x55cbff), color(0x2070fc)],
        [color(0x9bbdff), color(0x8781ff), color(0x5e57f3)]
    ]
    let ellipse = CGRect(x: -r, y: -b, width: r * 2, height: b * 2)
    let orbits = (0..<3).map { i in
        CGAffineTransform(translationX: 512, y: 512).rotated(by: rotation + CGFloat(i) * 2 * .pi / 3)
    }
    for i in [2, 1, 0] {
        var t = orbits[i]
        let path = CGPath(ellipseIn: ellipse, transform: &t)
        ctx.saveGState()
        ctx.addPath(path)
        ctx.setLineWidth(thickness)
        if template {
            ctx.setStrokeColor(color(0x000000))
            ctx.strokePath()
        } else {
            ctx.setShadow(offset: .zero, blur: 32 * ctx.ctm.a, color: rings[i][1].copy(alpha: 0.68))
            ctx.setStrokeColor(rings[i][2])
            ctx.strokePath()
        }
        ctx.restoreGState()
        if !template {
            ctx.saveGState()
            ctx.addPath(path)
            ctx.setLineWidth(thickness)
            ctx.replacePathWithStrokedPath()
            ctx.clip()
            fill(ctx, rings[i], CGPoint(x: 308, y: 265), CGPoint(x: 682, y: 778))
            ctx.restoreGState()
        }
    }
    if template {
        ctx.setFillColor(color(0))
        ctx.fillEllipse(in: CGRect(x: 425, y: 425, width: 174, height: 174))
        return
    }
    for i in 0..<3 {
        let p = CGPoint(x: r, y: 0).applying(orbits[i])
        let colors = rings[i]
        let radius: CGFloat = small ? 46 : 41
        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: -6 * ctx.ctm.a), blur: 17 * ctx.ctm.a, color: color(0x030423, 0.66))
        ctx.setFillColor(colors[2])
        ctx.fillEllipse(in: CGRect(x: p.x - radius, y: p.y - radius, width: 2 * radius, height: 2 * radius))
        ctx.restoreGState()
        ball(ctx, p, radius, colors: [color(0xffffff), colors[0], colors[1], colors[2], colors[1]])
    }
    glow(ctx, at: center, radius: 168,
         [color(0xffedac), color(0xffcb7e, 0.28), color(0xffd698, 0)])
    ball(ctx, center, small ? 71 : 67,
         colors: [color(0xffffff), color(0xfffffe), color(0xfff7d8), color(0xffdd94), color(0xfffcee)])
}

func render(size: Int, template: Bool = false) throws -> Data {
    let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8,
                        bytesPerRow: 0, space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    let scale = CGFloat(size) / 1024
    ctx.translateBy(x: 0, y: CGFloat(size))
    ctx.scaleBy(x: scale, y: -scale)
    if !template { drawTile(ctx) }
    drawAtom(ctx, pixels: size, template: template)
    let output = NSMutableData()
    let destination = CGImageDestinationCreateWithData(output, "public.png" as CFString, 1, nil)!
    CGImageDestinationAddImage(destination, ctx.makeImage()!, nil)
    guard CGImageDestinationFinalize(destination) else { throw CocoaError(.fileWriteUnknown) }
    return output as Data
}

// Modern icns embeds PNG images in four-character chunks, with a big-endian
// length including the header. Packaging here also works in a headless build.
func chunk(_ tag: String, _ payload: Data) -> Data {
    var data = Data(tag.utf8)
    var length = UInt32(payload.count + 8).bigEndian
    withUnsafeBytes(of: &length) { data.append(contentsOf: $0) }
    data.append(payload)
    return data
}

let resources = URL(fileURLWithPath: CommandLine.arguments[1])
let formats = [(16, "icp4", "ic11"), (32, "icp5", "ic12"), (128, "ic07", "ic13"),
               (256, "ic08", "ic14"), (512, "ic09", "ic10")]
var body = Data()
for (size, standard, retina) in formats {
    body.append(chunk(standard, try render(size: size)))
    let highRes = try render(size: size * 2)
    body.append(chunk(retina, highRes))
    if size == 512 && CommandLine.arguments.count > 2 {
        try highRes.write(to: URL(fileURLWithPath: CommandLine.arguments[2]), options: .atomic)
    }
}
try chunk("icns", body).write(to: resources.appendingPathComponent("CommandCenter.icns"), options: .atomic)
for (size, filename) in [(18, "StatusTemplate.png"), (36, "StatusTemplate@2x.png")] {
    try render(size: size, template: true).write(to: resources.appendingPathComponent(filename), options: .atomic)
}
