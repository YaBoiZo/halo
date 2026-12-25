import Cocoa
import Metal
import QuartzCore

struct CaptionKey: Equatable {
    var revision: Int
    var range: Range<Int>?
    var width, scale: CGFloat
}

final class HaloCursor: NSObject {
    let renderer: Renderer
    let orb, pointer: Overlay
    let captions = Overlay(), label = Overlay()
    var borders: [Overlay] = []
    var state = State()
    var link: CADisplayLink?
    var previous = 0.0
    var previousFrame = 0.0
    var captionKey: CaptionKey?
    var labelKey = ""
    var labelTint = Vector.zero
    var labelScale: CGFloat = 0
    var labelSize = CGSize.zero
    var batch: CaptionBatch?
    var outgoing: CALayer?
    var fadeStart = 0.0

    init(_ renderer: Renderer) {
        self.renderer = renderer
        orb = Overlay(renderer: renderer)
        pointer = Overlay(renderer: renderer)
    }

    func take(_ data: Data, at stamp: Double) {
        guard let message = try? JSONSerialization.jsonObject(with: data) as? [String:Any] else { return }
        state.take(message,at: stamp,mouse: NSEvent.mouseLocation)
        if !state.idle, link == nil, let screen = NSScreen.screens.first {
            previous = CACurrentMediaTime()
            previousFrame = previous
            let display = screen.displayLink(target: self,selector: #selector(tick(_:)))
            // the screen's own rate (165 Hz here): a fixed 60 landed on 55 and looked less smooth
            let rate = Float(max(60,screen.maximumFramesPerSecond))
            display.preferredFrameRateRange = CAFrameRateRange(minimum: 60,maximum: rate,preferred: rate)
            display.add(to: .main,forMode: .common)
            link = display
        }
    }

    @objc func tick(_ sender: CADisplayLink) {
        let time = CACurrentMediaTime()
        let frameTime = sender.targetTimestamp
        let dt = min(0.08,max(0.001,time-previous))
        previous = time
        let orbDelta = min(0.08,max(0,frameTime-previousFrame))
        previousFrame = frameTime
        state.advance(at: time,dt: dt,orbDelta: orbDelta)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let screens = NSScreen.screens
        guard let main = screens.first else { hidePointer(); return }
        if state.opacity > 0 {
            drawOrb(main,time)
        } else {
            orb.hide()
            captions.hide()
            batch?.layer.removeFromSuperlayer()
            outgoing?.removeFromSuperlayer()
            batch = nil
            outgoing = nil
            captionKey = nil
        }
        if state.cursorOpacity > 0 {
            drawTarget(screens,main.frame.maxY,time)
            let point = NSEvent.mouseLocation
            let screen = screens.first { $0.frame.contains(point) } ?? main
            drawPointer(screen,point,time)
        } else {
            hidePointer()
        }
        if state.idle {
            link?.invalidate()
            link = nil
        }
    }

    func drawOrb(_ screen: NSScreen, _ time: Double) {
        let alpha = smooth(Double(state.opacity))
        let scale = screen.backingScaleFactor
        let scene = Scene.orb(state.orbClock,think: state.think,speak: state.speak,level: state.level,
                              precession: state.precession,alpha: alpha)
        let rect = CGRect(x: screen.frame.midX-120,y: screen.frame.maxY-240,width: 240,height: 240)
        orb.show(scene,at: rect,with: renderer,scale: scale)
        let width = min(680,screen.frame.width-40)
        let sentence = state.mode == .speak ? state.sentence : nil
        let showing = sentence?.showing(at: time)
        let key = CaptionKey(revision: state.revision,range: showing?.0,width: width,scale: scale)
        if state.mode != .hide && key != captionKey {
            outgoing?.removeFromSuperlayer()
            outgoing = batch?.layer
            fadeStart = time
            captionKey = key
            if let (range,_) = showing, let sentence {
                batch = CaptionBatch(words: Array(sentence.words[range]),width: width,scale: 2*scale)
            } else if state.mode != .speak {
                let fallback = state.mode == .listen ? "Listening..." : "Thinking..."
                let status = state.status.isEmpty ? fallback : state.status
                let words = status.split(whereSeparator: { $0.isWhitespace }).map {
                    Word(text: String($0),start: 0,end: .infinity)
                }
                batch = CaptionBatch(words: words,
                                     width: width,scale: 2*scale,quiet: true)
            } else {
                batch = nil
            }
            if let batch { captions.surface.addSublayer(batch.layer) }
        }
        if let old = outgoing {
            old.opacity = 1-smooth((time-fadeStart)/0.15)
            if old.opacity == 0 { old.removeFromSuperlayer(); outgoing = nil }
        }
        if batch == nil && outgoing == nil { captions.hide(); return }
        if state.mode != .hide { batch?.update(sentence.map { time-$0.start } ?? (time-fadeStart)) }
        captions.surface.opacity = state.mode == .speak ? 1 : alpha
        captions.place(CGRect(x: round(rect.midX-width/2),y: rect.maxY-297,width: width,height: 140))
    }

    func hidePointer() {
        SystemCursor.shared.restore()
        pointer.hide()
        label.hide()
        for panel in borders { panel.hide() }
    }

    func terminate() {
        link?.invalidate()
        link = nil
        hidePointer()
        NSApp.terminate(nil)
    }

    func drawPointer(_ screen: NSScreen, _ point: CGPoint, _ time: Double) {
        let path = state.follow.sample(point,at: time)
        let color = state.appearance.tint
        let alpha = smooth(Double(state.cursorOpacity))
        let scale = screen.backingScaleFactor
        let detail: Float
        switch state.appearance {
        case .thinking: detail = 1
        case .typing: detail = 2
        case .done, .stopped, .error: detail = 3
        default: detail = 0
        }
        let elapsed = Float(min(1,(time-state.clickAt)/0.36))
        let dx = Float(state.clickPoint.x-point.x), dy = Float(point.y-state.clickPoint.y)
        let pulse = Vector(dx,dy,elapsed,0)
        let half: CGFloat = 144
        let rect = CGRect(x: floor(point.x)-half,y: floor(point.y)-half,width: 2*half,height: 2*half)
        let tip = CGPoint(x: point.x-rect.minX,y: rect.maxY-point.y)
        let scene = Scene.pointer(state.clock,size: rect.size,tip: tip,detail: detail,
                                  color: color,pulse: pulse,path: path,alpha: alpha)
        guard pointer.show(scene,at: rect,with: renderer,scale: scale), pointer.isVisible else {
            hidePointer()
            return
        }
        SystemCursor.shared.replace(on: CGMainDisplayID())
        if state.cursorText.isEmpty { label.hide(); return }
        if labelKey != state.cursorText || labelTint != color || labelScale != scale {
            labelKey = state.cursorText
            labelTint = color
            labelScale = scale
            let plate = Lettering.label(labelKey,tint: color,scale: 2*scale,width: min(300,screen.frame.width-20))
            labelSize = plate.size
            label.surface.contents = plate.base
        }
        let x = point.x+34+labelSize.width < screen.frame.maxX ? point.x+34 : point.x-12-labelSize.width
        let y = clamp(point.y-39,screen.frame.minY,screen.frame.maxY-labelSize.height)
        label.surface.opacity = alpha
        label.place(CGRect(origin: CGPoint(x: round(x),y: round(y)),size: labelSize))
    }

    func drawTarget(_ screens: [NSScreen], _ top: CGFloat, _ time: Double) {
        var used = 0
        defer { for panel in borders.dropFirst(used) { panel.hide() } }
        let age = time-state.targetAt
        guard let rect = state.target, age < 1.25 else { return }
        let progress = smooth(age/0.21)
        let alpha = smooth(age/0.12)*smooth((1.25-age)/0.24)*smooth(Double(state.cursorOpacity))
        let box = rect.insetBy(dx: -24,dy: -24).integral
        // Large controls use four narrow surfaces, including across display boundaries.
        var strips = [box]
        if box.width*box.height > 150000 && box.height > 80 && box.width > 80 {
            let (a,rest) = box.divided(atDistance: 40,from: .minYEdge)
            let (b,middle) = rest.divided(atDistance: 40,from: .maxYEdge)
            strips = [a,b,middle.divided(atDistance: 40,from: .minXEdge).slice,
                      middle.divided(atDistance: 40,from: .maxXEdge).slice]
        }
        for screen in screens {
            let region = CGRect(x: screen.frame.minX,y: top-screen.frame.maxY,
                                width: screen.frame.width,height: screen.frame.height)
            for strip in strips {
                let bounds = strip.intersection(region)
                if bounds.isEmpty { continue }
                let scene = Scene.target(state.clock,rect: rect,bounds: bounds,progress: CGFloat(progress),scan: smooth(age/0.32),
                                         color: state.appearance.tint,alpha: alpha)
                if used == borders.count { borders.append(Overlay(renderer: renderer)) }
                let frame = CGRect(x: bounds.minX,y: top-bounds.maxY,width: bounds.width,height: bounds.height)
                borders[used].show(scene,at: frame,with: renderer,scale: screen.backingScaleFactor)
                used += 1
            }
        }
    }
}

func fail(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write(Data(("halo-cursor: "+message+"\n").utf8))
    exit(code)
}

guard let gpu = MTLCreateSystemDefaultDevice() else { fail("Metal unavailable",3) }
do {
    let renderer = try Renderer(gpu)
    let args = CommandLine.arguments
    if args.count == 3 && args[1] == "--preview" {
        try previews(in: URL(fileURLWithPath: args[2],isDirectory: true),snapshot: renderer.snapshot)
    } else if args.count == 1 {
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        let pointer = HaloCursor(renderer)
        atexit { SystemCursor.shared.restore() }
        SystemCursor.shared.watchSignals { pointer.terminate() }
        DispatchQueue.global(qos: .userInitiated).async {
            while let line = readLine() {
                let data = Data(line.utf8)
                let stamp = CACurrentMediaTime()
                DispatchQueue.main.async { pointer.take(data,at: stamp) }
            }
            DispatchQueue.main.async { pointer.terminate() }
        }
        app.run()
        SystemCursor.shared.restore()
    } else { fail("usage: halo-cursor [--preview folder]",2) }
} catch { fail(String(describing: error),1) }
