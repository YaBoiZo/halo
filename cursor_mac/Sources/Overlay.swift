import Cocoa
import QuartzCore

final class Overlay: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    let surface: CALayer

    init(renderer: Renderer? = nil) {
        if let renderer {
            let metal = CAMetalLayer()
            metal.device = renderer.device
            metal.pixelFormat = .bgra8Unorm
            metal.colorspace = rgb
            metal.maximumDrawableCount = 2
            metal.framebufferOnly = true
            metal.isOpaque = false
            surface = metal
        } else {
            surface = CALayer()
        }
        super.init(contentRect: CGRect(x: 0,y: 0,width: 1,height: 1),
                   styleMask: [.borderless,.nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        hasShadow = false
        backgroundColor = .clear
        ignoresMouseEvents = true
        hidesOnDeactivate = false
        isMovable = false
        animationBehavior = .none
        level = .screenSaver
        collectionBehavior = [.canJoinAllSpaces,.fullScreenAuxiliary,.stationary,.ignoresCycle]
        if ProcessInfo.processInfo.environment["HALO_CAPTURE"] != "1" { sharingType = .none }
        let host = NSView(frame: frame)
        host.layer = surface
        host.wantsLayer = true
        contentView = host
    }

    func place(_ rect: CGRect) {
        if frame.size != rect.size { setFrame(rect,display: false) }
        else if frame.origin != rect.origin { setFrameOrigin(rect.origin) }
        if !isVisible { orderFrontRegardless() }
    }

    @discardableResult
    func show(_ scene: Scene, at rect: CGRect, with renderer: Renderer, scale: CGFloat) -> Bool {
        place(rect)
        guard let layer = surface as? CAMetalLayer else { return false }
        let pixels = CGSize(width: ceil(rect.width*scale),height: ceil(rect.height*scale))
        if layer.contentsScale != scale { layer.contentsScale = scale }
        if layer.drawableSize != pixels { layer.drawableSize = pixels }
        return renderer.display(scene,on: layer)
    }

    func hide() {
        if isVisible { orderOut(nil) }
    }
}

func clamp(_ x: CGFloat, _ lo: CGFloat, _ hi: CGFloat) -> CGFloat {
    max(lo,min(x,hi))
}

func smooth(_ x: Double) -> Float {
    let f = Float(max(0,min(1,x)))
    return f*f*(3-2*f)
}

struct Follow {
    var samples: [(CGPoint,Double)] = []

    mutating func sample(_ p: CGPoint, at time: Double) -> [Vector] {
        samples.insert((p,time),at: 0)
        if samples.count > 16 { samples.removeLast() }
        var path = [Vector(0,0,1,0)]
        var distance: CGFloat = 0
        var prior = p
        for (point,stamp) in samples.dropFirst() {
            let segment = hypot(prior.x-point.x,prior.y-point.y)
            if segment < 0.01 {
                path[path.count-1].z = min(path.last!.z,Float(max(0,1-(time-stamp)/0.21)))
                continue
            }
            if time-stamp > 0.23 { break }
            let fraction = min(1,(124-distance)/segment)
            let x = prior.x+(point.x-prior.x)*fraction
            let y = prior.y+(point.y-prior.y)*fraction
            distance += segment
            let weight = max(0,1-max((time-stamp)/0.21,distance/124))
            path.append(Vector(Float(x-p.x),Float(p.y-y),Float(weight),0))
            if weight <= 0 { break }
            prior = point
        }
        return path
    }
}
