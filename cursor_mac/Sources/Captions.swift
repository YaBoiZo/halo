import Cocoa
import CoreText

struct Word {
    let text: String
    let start, end: Double
}

// Prefer a complete clause, up to nine words. Avoid a lone word at a break.
func captionBatches(_ words: [String]) -> [Range<Int>] {
    let count = words.count
    if count == 0 { return [] }
    if count <= 9 { return [0..<count] }
    let punctuation = CharacterSet(charactersIn: ".,!?:;\u{2026}\u{3002}\u{ff01}\u{ff1f}\u{ff0c}")
    let quotes = CharacterSet(charactersIn: "\"')]\u{2019}\u{201d}")
    var cost = Array(repeating: Int.max, count: count + 1)
    var next = Array(repeating: count, count: count)
    cost[count] = 0
    for i in (0..<count).reversed() {
        for length in (2...9).reversed() where i + length <= count {
            let j = i + length
            guard cost[j] < Int.max else { continue }
            let last = words[j-1].trimmingCharacters(in: quotes).unicodeScalars.last
            let pause = last.map(punctuation.contains) ?? false
            let short = max(0, 7-length)
            let score = cost[j] + short*short + (pause || j == count ? 0 : 15) + 3
            if score < cost[i] { cost[i] = score; next[i] = j }
        }
    }
    var groups: [Range<Int>] = []
    var i = 0
    while i < count {
        groups.append(i..<next[i])
        i = next[i]
    }
    return groups
}

struct Sentence {
    let words: [Word]
    let groups: [Range<Int>]
    let start: Double

    init(_ words: [Word], at time: Double) {
        self.words = words
        groups = captionBatches(words.map(\.text))
        start = time
    }

    func showing(at time: Double) -> (Range<Int>, Int?)? {
        let elapsed = time - start
        guard let last = words.last, elapsed < last.end + 0.28 else { return nil }
        var low = 0, high = words.count
        while low < high {
            let mid = (low + high) / 2
            if words[mid].start <= elapsed { low = mid + 1 } else { high = mid }
        }
        let i = max(0,low-1)
        guard let group = groups.first(where: { $0.contains(i) }) else { return nil }
        return (group, low > 0 ? i : nil)
    }
}

func bitmap(_ size: CGSize, scale: CGFloat) -> CGContext {
    let w = Int(ceil(size.width*scale)), h = Int(ceil(size.height*scale))
    let context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 4*w,
                            space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    context.scaleBy(x: scale, y: scale)
    return context
}

private func textLine(_ text: String, font: NSFont, tracking: CGFloat) -> CTLine {
    let attributes: [NSAttributedString.Key:Any] = [
        .font: font, .kern: tracking,
        NSAttributedString.Key(kCTForegroundColorFromContextAttributeName as String): true
    ]
    return CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes))
}

private func color(_ v: Vector, _ alpha: CGFloat = 1) -> CGColor {
    CGColor(srgbRed: CGFloat(v.x), green: CGFloat(v.y), blue: CGFloat(v.z), alpha: alpha)
}

struct Lettering {
    let base: CGImage
    let size: CGSize

    static func label(_ text: String, tint: Vector, scale: CGFloat, width: CGFloat) -> Lettering {
        let line = textLine(text,font: .monospacedSystemFont(ofSize: 11,weight: .medium),tracking: 1.1)
        let w = max(1,CGFloat(CTLineGetTypographicBounds(line,nil,nil,nil)))
        let fit = min(1,(width-28)/w)
        let size = CGSize(width: ceil(w*fit)+28,height: 28)
        let c = bitmap(size,scale: scale)
        c.setFillColor(CGColor(srgbRed: 0.014,green: 0.043,blue: 0.07,alpha: 0.86))
        c.addPath(CGPath(roundedRect: CGRect(origin: .zero,size: size).insetBy(dx: 2,dy: 2),
                         cornerWidth: 3,cornerHeight: 3,transform: nil))
        c.fillPath()
        c.setFillColor(color(tint))
        c.fill(CGRect(x: 8,y: 8,width: 1,height: 12))
        c.translateBy(x: 16,y: 14-3.8*fit)
        c.scaleBy(x: fit,y: fit)
        c.setFillColor(CGColor(gray: 0.96,alpha: 1))
        c.textPosition = .zero
        CTLineDraw(line,c)
        return Lettering(base: c.makeImage()!,size: size)
    }
}

private struct Token {
    let start: Double
    let ink, shadow: CALayer

    func reveal(at time: Double) {
        let age = time-start
        let opacity = smooth(age/0.16)
        for layer in [shadow,ink] {
            layer.isHidden = age < 0
            layer.opacity = opacity
        }
    }
}

final class CaptionBatch {
    let layer = CALayer()
    private var tokens = [Token]()
    private var lastTime = -Double.infinity

    init(words: [Word], width: CGFloat, scale: CGFloat, quiet: Bool = false) {
        layer.frame = CGRect(x: 0,y: 0,width: width,height: 140)
        let font = NSFont.systemFont(ofSize: quiet ? 15 : 16,weight: .regular)
        func line(_ text: String) -> CTLine { textLine(text,font: font,tracking: 0) }
        func advance(_ line: CTLine) -> CGFloat { CGFloat(CTLineGetTypographicBounds(line,nil,nil,nil)) }
        let lines = words.map { line($0.text) }
        let gap = advance(line(" "))
        // Include glyph overhangs and fallback fonts in the fit, including unbroken URLs.
        let bounds = lines.map { item -> CGRect in
            let box = CTLineGetBoundsWithOptions(item,.useGlyphPathBounds)
            return box.union(CGRect(x: 0,y: font.descender,width: advance(item),height: font.ascender-font.descender))
        }
        func span(_ range: Range<Int>) -> CGFloat {
            bounds[range].reduce(0) { $0+$1.width } + CGFloat(range.count-1)*gap
        }
        let n = words.count
        let available = max(1,width-56)
        var breaks = [0..<n]
        if n > 1 && span(0..<n) > available {
            let split = (1..<n).min { a,b in
                max(span(0..<a),span(a..<n)) < max(span(0..<b),span(b..<n))
            }!
            breaks = [0..<split,split..<n]
        }
        let longest = breaks.map(span).max() ?? 0
        let extent = bounds.reduce(CGFloat(1)) { max($0,$1.maxY/17,-$1.minY/6) }
        let fit = min(1/extent,available/max(1,longest))
        for (r,row) in breaks.enumerated() {
            var x = (width-span(row)*fit)/2
            let baseline = 87-CGFloat(r)*22
            for i in row {
                let w = bounds[i].width*fit
                let frame = CGRect(x: x.rounded()-24,y: baseline-30,width: ceil(w)+48,height: 70)
                let c = bitmap(frame.size,scale: scale)
                c.translateBy(x: 24-bounds[i].minX*fit,y: 30)
                c.scaleBy(x: fit,y: fit)
                c.setFillColor(CGColor(gray: quiet ? 0.91 : 0.974,alpha: 1))
                c.textPosition = .zero
                CTLineDraw(lines[i],c)
                let glyph = c.makeImage()!
                let ink = CALayer()
                ink.frame = frame
                ink.contents = glyph
                let shadow = CALayer()
                shadow.frame = frame
                // Cache only this word's shadow. All shadows sit below both rows of ink.
                let shade = bitmap(frame.size,scale: 1)
                for (blur,alpha,count) in [(11.0,0.78,4),(4.0,0.90,3)] {
                    shade.setShadow(offset: CGSize(width: 0,height: 80),blur: blur,
                                    color: CGColor(gray: 0.018,alpha: alpha))
                    for _ in 0..<count { shade.draw(glyph,in: CGRect(x: 0,y: -80,width: frame.width,height: frame.height)) }
                }
                shadow.contents = shade.makeImage()
                layer.addSublayer(shadow)
                tokens.append(Token(start: words[i].start,ink: ink,shadow: shadow))
                x += w+gap*fit
            }
        }
        for token in tokens { layer.addSublayer(token.ink) }
    }

    func update(_ time: Double) {
        if lastTime == time { return }
        for token in tokens where lastTime.isInfinite || time < lastTime ||
            (time >= token.start && lastTime < token.start+0.16) {
            token.reveal(at: time)
        }
        lastTime = time
    }
}
