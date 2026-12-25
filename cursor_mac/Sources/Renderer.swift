import Cocoa
import Metal
import QuartzCore

typealias Vector = SIMD4<Float>
let cyan = Vector(64,232,236,0) / 255
let amber = Vector(255,184,71,0) / 255
let rose = Vector(255,93,127,0) / 255
let rgb = CGColorSpace(name: CGColorSpace.sRGB)!

struct Scene {
    var size: CGSize
    var data: [Vector]

    init(_ kind: Float, _ size: CGSize, _ origin: CGPoint, _ time: Double, _ params: Vector,
         _ tint: Vector = cyan, alpha: Float = 1) {
        self.size = size
        data = [Vector(Float(size.width), Float(size.height), Float(time), kind),
                Vector(Float(origin.x), Float(origin.y), 1, alpha), params, tint]
    }

    static func orb(_ time: Double, think: Float, speak: Float, level: Float, precession: Float = 0, alpha: Float = 1) -> Scene {
        Scene(0, CGSize(width: 240, height: 240), CGPoint(x: 120, y: 120), time,
              Vector(think, speak, level, precession), alpha: alpha)
    }

    static func pointer(_ time: Double, size: CGSize, tip: CGPoint, detail: Float,
                        color: Vector, pulse: Vector, path: [Vector], alpha: Float = 1) -> Scene {
        var scene = Scene(1, size, tip, time, Vector(detail,0,0,0), color, alpha: alpha)
        scene.data[3].w = Float(max(0, path.count - 1))
        scene.data.append(pulse)
        var bounds = CGRect(x: -52,y: -52,width: 104,height: 104)
        for p in path {
            bounds = bounds.union(CGRect(x: CGFloat(p.x)-19,y: CGFloat(p.y)-19,width: 38,height: 38))
        }
        if pulse.z < 1 {
            bounds = bounds.union(CGRect(x: CGFloat(pulse.x)-51,y: CGFloat(pulse.y)-51,width: 102,height: 102))
        }
        scene.data.append(Vector(Float(bounds.minX),Float(bounds.minY),Float(bounds.maxX),Float(bounds.maxY)))
        scene.data += path
        return scene
    }

    static func target(_ time: Double, rect: CGRect, bounds: CGRect, progress: CGFloat, scan: Float,
                       color: Vector, alpha: Float) -> Scene {
        let inset = 3 + (1 - progress) * 14
        return Scene(2, bounds.size, CGPoint(x: rect.midX - bounds.minX, y: rect.midY - bounds.minY),
                     time, Vector(Float(rect.width/2 + inset), Float(rect.height/2 + inset), Float(progress), scan),
                     color, alpha: alpha)
    }
}

enum RenderError: Error { case pipeline, texture, command, image }
final class Renderer {
    let device: MTLDevice
    private let queue: MTLCommandQueue
    private let pipeline: MTLRenderPipelineState

    private let dust: MTLRenderPipelineState

    init(_ device: MTLDevice) throws {
        self.device = device
        let library = try device.makeLibrary(source: glassSource, options: nil)
        let descriptor = MTLRenderPipelineDescriptor()
        descriptor.vertexFunction = library.makeFunction(name: "cover")
        descriptor.fragmentFunction = library.makeFunction(name: "drawGlass")
        descriptor.colorAttachments[0].pixelFormat = .bgra8Unorm
        guard let queue = device.makeCommandQueue() else { throw RenderError.pipeline }
        self.queue = queue
        pipeline = try device.makeRenderPipelineState(descriptor: descriptor)
        descriptor.vertexFunction = library.makeFunction(name: "points")
        descriptor.fragmentFunction = library.makeFunction(name: "dust")
        let color = descriptor.colorAttachments[0]!
        color.isBlendingEnabled = true
        color.sourceRGBBlendFactor = .one
        color.sourceAlphaBlendFactor = .one
        color.destinationRGBBlendFactor = .oneMinusSourceAlpha
        color.destinationAlphaBlendFactor = .oneMinusSourceAlpha
        dust = try device.makeRenderPipelineState(descriptor: descriptor)
    }

    private func encode(_ scene: Scene, to texture: MTLTexture, scale: CGFloat) throws -> MTLCommandBuffer {
        let pass = MTLRenderPassDescriptor()
        pass.colorAttachments[0].texture = texture
        pass.colorAttachments[0].loadAction = .dontCare
        pass.colorAttachments[0].storeAction = .store
        guard let command = queue.makeCommandBuffer(),
              let encoder = command.makeRenderCommandEncoder(descriptor: pass) else { throw RenderError.command }
        var buffer = scene.data
        buffer[1].z = Float(scale)
        encoder.setRenderPipelineState(pipeline)
        buffer.withUnsafeBytes { encoder.setFragmentBytes($0.baseAddress!, length: $0.count, index: 0) }
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)
        if buffer[0].w == 0 {
            encoder.setRenderPipelineState(dust)
            buffer.withUnsafeBytes { encoder.setVertexBytes($0.baseAddress!,length: $0.count,index: 0) }
            encoder.drawPrimitives(type: .point, vertexStart: 0, vertexCount: 22880 + 4*3072)
        }
        encoder.endEncoding()
        return command
    }

    @discardableResult
    func display(_ scene: Scene, on layer: CAMetalLayer) -> Bool {
        guard let drawable = layer.nextDrawable(),
              let command = try? encode(scene, to: drawable.texture, scale: layer.contentsScale) else { return false }
        command.present(drawable)
        command.commit()
        return true
    }

    func snapshot(_ scene: Scene, scale: CGFloat) throws -> CGImage {
        let w = Int(scene.size.width * scale), h = Int(scene.size.height * scale)
        let spec = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm,
                                                           width: w, height: h, mipmapped: false)
        spec.storageMode = .shared
        spec.usage = .renderTarget
        guard let texture = device.makeTexture(descriptor: spec) else { throw RenderError.texture }
        let command = try encode(scene, to: texture, scale: scale)
        command.commit()
        command.waitUntilCompleted()
        if let error = command.error { throw error }
        let flags = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        guard let context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8,
                                      bytesPerRow: 4*w, space: rgb, bitmapInfo: flags) else { throw RenderError.image }
        texture.getBytes(context.data!, bytesPerRow: 4*w, from: MTLRegionMake2D(0,0,w,h), mipmapLevel: 0)
        guard let image = context.makeImage() else { throw RenderError.image }
        return image
    }
}
