import Cocoa
import ImageIO
import UniformTypeIdentifiers

private func writePNG(_ image: CGImage, _ url: URL) throws {
    guard let writer = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil)
    else { throw RenderError.image }
    CGImageDestinationAddImage(writer,image,nil)
    if !CGImageDestinationFinalize(writer) { throw RenderError.image }
}

func previews(in folder: URL, snapshot: (Scene,CGFloat) throws -> CGImage) throws {
    try FileManager.default.createDirectory(at: folder,withIntermediateDirectories: true)
    try writePNG(captionOptions(),folder.appendingPathComponent("captions-options.png"))
    let names = ["orb-listen","orb-think","orb-speak-low","orb-speak-high",
                 "cursor-flying","cursor-click","cursor-confirm","target","captions",
                 "orb-appear-1","orb-appear-2","orb-appear-3",
                 "cursor-lock","captions-1","captions-2","captions-3"]
    func isOrb(_ i: Int) -> Bool { i < 4 || (9...11).contains(i) }
    let gradient = CGGradient(colorsSpace: rgb, colors: [
        CGColor(srgbRed: 0.16,green: 0.08,blue: 0.47,alpha: 1),
        CGColor(srgbRed: 0.64,green: 0.22,blue: 0.71,alpha: 1),
        CGColor(srgbRed: 1,green: 0.54,blue: 0.33,alpha: 1)
    ] as CFArray,locations: nil)!
    let tile: CGFloat = 1024
    let height = tile*CGFloat(names.count+names.indices.filter(isOrb).count)/2
    let grid = bitmap(CGSize(width: tile*3,height: height),scale: 1)
    grid.interpolationQuality = .high

    func sample(_ index: Int) throws -> CGImage {
        if index < 4 {
            let scene = Scene.orb([2.3,3.8,1.5,4.2][index], think: index == 1 ? 1 : 0,
                                  speak: index >= 2 ? 1 : 0, level: [0.26,0,0.13,0.94][index])
            return try snapshot(scene,5)
        }
        if (9...11).contains(index) {
            let age = [0.08,0.23,0.36][index-9]
            return try snapshot(Scene.orb(age,think: 0,speak: 0,level: 0.12,alpha: smooth(age/0.5)),5)
        }
        if index == 8 || index >= 13 {
            let sample = "Here's what I have for you today. Your first meeting starts at ten this morning. I'll bring up the notes for you."
            let words = sample.split(separator: " ").enumerated().map {
                Word(text: String($0.element),start: Double($0.offset)*0.3,end: Double($0.offset+1)*0.3)
            }
            let sentence = Sentence(words,at: 0)
            let time = index == 8 ? 3.79 : [2.59,3.38,4.41][index-13]
            guard let (group,_) = sentence.showing(at: time) else { throw RenderError.image }
            let batch = CaptionBatch(words: Array(words[group]),width: 504,scale: 4)
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            batch.update(time)
            let c = bitmap(CGSize(width: 504,height: 252),scale: 4)
            c.translateBy(x: 0,y: 39)
            batch.layer.render(in: c)
            CATransaction.commit()
            return c.makeImage()!
        }
        let size = CGSize(width: 216,height: 108)
        let scale: CGFloat = 6
        if index == 7 || index == 12 {
            let scene = Scene.target(0.29,rect: CGRect(x: 41,y: 34,width: 134,height: 40),
                                     bounds: CGRect(origin: .zero,size: size),progress: index == 7 ? 1 : 0.5,
                                     scan: index == 7 ? 1 : smooth(0.105/0.32),color: cyan,alpha: 1)
            return try snapshot(scene,scale)
        }
        let tint = index == 6 ? amber : cyan
        let tip = index == 4 ? CGPoint(x: 124,y: 37) : CGPoint(x: 51,y: 48)
        let path: [Vector] = index == 4 ? (0...28).map {
            let f = Float($0)/28
            return Vector(-102*f, 29*sin(f*4.3)+16*f, 1-f, 0)
        } : []
        let scene = Scene.pointer(2.3,size: size,tip: tip,
                                  detail: 0,
                                  color: tint,pulse: Vector(0,0,index == 5 ? 0.25 : 2,0),path: path)
        let c = bitmap(size,scale: scale)
        c.draw(try snapshot(scene,scale),in: CGRect(origin: .zero,size: size))
        if index != 4 {
            let label = Lettering.label(index == 5 ? "Click Equals" : "Confirm",tint: tint,scale: scale,width: 128)
            c.draw(label.base,in: CGRect(origin: CGPoint(x: 84,y: 25),size: label.size))
        }
        return c.makeImage()!
    }

    var top = height
    for (i,name) in names.enumerated() {
        try autoreleasepool {
            let image = try sample(i)
            try writePNG(image,folder.appendingPathComponent(name+".png"))
            let h = isOrb(i) ? tile : tile/2
            top -= h
            for column in 0..<3 {
                let rect = CGRect(x: CGFloat(column)*tile,y: top,width: tile,height: h)
                grid.saveGState()
                grid.clip(to: rect)
                if column < 2 {
                    grid.setFillColor(gray: column == 0 ? 1 : 0,alpha: 1)
                    grid.fill(rect)
                } else {
                    grid.drawLinearGradient(gradient,start: CGPoint(x: rect.minX,y: rect.maxY),
                                            end: CGPoint(x: rect.maxX,y: rect.minY),options: [])
                }
                grid.draw(image,in: rect)
                grid.restoreGState()
            }
        }
    }
    try writePNG(grid.makeImage()!,folder.appendingPathComponent("sheet.png"))
}

func captionOptions() -> CGImage {
    let width = 432, height = 86
    let c = bitmap(CGSize(width: width*3,height: height*5+32),scale: 1)
    let live = CGImageSourceCreateWithURL(URL(fileURLWithPath:"live-round2.png") as CFURL,nil)
        .flatMap { CGImageSourceCreateImageAtIndex($0,0,nil) }
    let sf = NSFont.systemFont(ofSize: 16,weight: .regular)
    let serif = NSFont(descriptor: sf.fontDescriptor.withDesign(.serif)!,size:17)!
    let mono = NSFont.monospacedSystemFont(ofSize:15,weight:.regular)
    let url = URL(fileURLWithPath:"/System/Library/Fonts/SFCompact.ttf")
    let compact = (CTFontManagerCreateFontDescriptorsFromURL(url as CFURL) as? [CTFontDescriptor])?.first(where: { (CTFontDescriptorCopyAttribute($0,kCTFontNameAttribute) as? String)?.hasSuffix("-Regular") == true }).map { CTFontCreateWithFontDescriptor($0,16,nil) as NSFont }
    let variants = [("A    SF Pro Text    16",sf),("B    New York    17",serif),("C    SF Mono    15",mono),
                    (compact == nil ? "D    Compact unavailable" : "D    SF Compact    16",compact ?? sf),
                    ("E    Helvetica Neue    16",NSFont(name:"HelveticaNeue",size:16)!)]
    func draw(_ string:String, _ font:NSFont, _ tracking:CGFloat, _ x:CGFloat, _ y:CGFloat, _ gray:CGFloat) {
        let line = CTLineCreateWithAttributedString(NSAttributedString(string:string,attributes:[.font:font,.kern:tracking,.foregroundColor:NSColor(white:gray,alpha:1)]))
        c.textPosition=CGPoint(x:x-CGFloat(CTLineGetTypographicBounds(line,nil,nil,nil))/2,y:y)
        CTLineDraw(line,c)
    }
    let phrase = "Your first meeting starts at ten today."
    for col in 0..<3 {
        c.saveGState()
        c.translateBy(x:CGFloat(width*col),y:0)
        c.setFillColor(gray:0.11,alpha:1)
        c.fill(CGRect(x:0,y:0,width:width,height:height*5+32))
        draw(["DESKTOP   /   1x","WHITE   /   1x","BLACK   /   1x"][col],.systemFont(ofSize:11,weight:.medium),1,216,442,0.88)
        for (row,pair) in variants.enumerated() {
            c.saveGState()
            c.translateBy(x:0,y:CGFloat(height*(4-row)))
            let rect=CGRect(x:0,y:0,width:width,height:62)
            c.setFillColor(gray:col==1 ? 1 : 0,alpha:1)
            c.fill(rect)
            if col==0 {
                if let live, let trees=live.cropping(to:CGRect(x:0,y:179,width:width,height:35)),
                   let tools=live.cropping(to:CGRect(x:0,y:275,width:width,height:27)) {
                    c.draw(trees,in:CGRect(x:0,y:27,width:width,height:35))
                    c.draw(tools,in:CGRect(x:0,y:0,width:width,height:27))
                } else {
                    c.setFillColor(red:0.1,green:0.36,blue:0.4,alpha:1)
                    c.fill(rect)
                    for i in 0..<3 { draw("File    Edit    View    Window      Help      100%      12:30",sf,0,216,CGFloat(5+i*20),0.7) }
                }
            }
            draw(pair.0,.systemFont(ofSize:12,weight:.medium),0,216,69,0.86)
            if row==3 && compact==nil { c.restoreGState();continue }
            if row==0 {
                let words=phrase.split(separator:" ").map { Word(text:String($0),start:0,end:1) }
                let batch=CaptionBatch(words:words,width:432,scale:2)
                batch.update(1)
                c.translateBy(x:0,y:-57)
                batch.layer.render(in:c)
                c.restoreGState()
                continue
            }
            let track:CGFloat=[0,0.15,0,0.35,0.1][row]
            let shadows:[(CGFloat,CGFloat,Int)]=[[(13,0.82,5),(5,0.94,4)],[(11,0.8,6),(3,0.8,2)],[(2,1,3)],[(5,0.92,5)],[(9,0.94,5),(1,0.75,1)]][row]
            for (blur,alpha,count) in shadows {
                c.saveGState()
                c.setShadow(offset:CGSize(width:0,height:100),blur:blur,color:CGColor(gray:0.018,alpha:alpha))
                for _ in 0..<count { draw(phrase,pair.1,track,216,-70,0) }
                c.restoreGState()
            }
            draw(phrase,pair.1,track,216,30,row==1 ? 1 : 0.974)
            c.restoreGState()
        }
        c.restoreGState()
    }
    return c.makeImage()!
}

