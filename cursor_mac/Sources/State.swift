import Foundation

enum Mode: String { case listen, think, speak, hide }
enum Cursor: String {
    case flying, typing, thinking, confirm, done, stopped, error, hide
    var tint: Vector {
        switch self {
        case .confirm: return amber
        case .stopped,.error: return rose
        default: return cyan
        }
    }
    var label: String {
        switch self {
        case .typing: return "Typing"
        case .thinking: return "Thinking"
        case .confirm: return "Confirm"
        case .done: return "Done"
        case .stopped: return "Stopped"
        case .error: return "Error"
        default: return ""
        }
    }
}

// Exact critically damped step for a held input. Keep velocity across packets.
private struct Response {
    var value = 0.0
    var velocity = 0.0

    mutating func advance(to target: Double, rate: Double, dt: Double) {
        let offset = value-target
        let slope = velocity+rate*offset
        let decay = exp(-rate*dt)
        value = target+(offset+slope*dt)*decay
        velocity = (velocity-rate*slope*dt)*decay
    }
}

struct State {
    var mode = Mode.hide
    var status = ""
    var sentence: Sentence?
    var revision = 0
    var input: Float = 0
    var lastLevel = -Double.infinity
    private var amplitude = Response()
    private var thought = Response()
    private var speech = Response()
    var level: Float { Float(amplitude.value) }
    var think: Float { Float(thought.value) }
    var speak: Float { Float(speech.value) }
    var opacity: Float = 0
    // Keep the round 3 pointer clock independent of the orb's new response.
    private var pointerLevel: Float = 0
    private var pointerThink: Float = 0
    private var pointerSpeak: Float = 0
    var clock = 0.0
    var orbClock = 0.0
    private var orbRate: Double {
        0.82 + thought.value*0.36 + amplitude.value*(0.3+speech.value*0.48)
    }
    var precession: Float = 0
    var cursor = Cursor.hide
    var appearance = Cursor.flying
    var cursorOpacity: Float = 0
    var cursorText = ""
    var hideAt = Double.infinity
    var clickAt = -Double.infinity
    var clickPoint = CGPoint.zero
    var targetAt = -Double.infinity
    var target: CGRect?
    var follow = Follow()

    var idle: Bool { mode == .hide && opacity == 0 && cursor == .hide && cursorOpacity == 0 }

    mutating func take(_ message: [String:Any], at time: Double, mouse: @autoclosure () -> CGPoint) {
        if let name = message["orb"] as? String, let new = Mode(rawValue: name), mode != new {
            mode = new
            status = ""
            if new != .speak { sentence = nil }
            if new == .hide { input = 0 }
            revision &+= 1
        }
        if let value = message["level"] as? Double, value.isFinite {
            input = Float(min(1,max(0,value)))
            lastLevel = time
        }
        if let value = message["status"] as? String {
            if mode != .speak && value != status { revision &+= 1 }
            status = value
        }
        if let entries = message["words"] as? [[Any]] {
            var words: [Word] = []
            for item in entries {
                guard item.count == 3,let text = item[0] as? String,
                      let start = item[1] as? Double,let end = item[2] as? Double,
                      start.isFinite,end.isFinite,start >= (words.last?.start ?? 0),end >= start else { continue }
                let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
                if !clean.isEmpty { words.append(Word(text: clean,start: start,end: end)) }
            }
            sentence = Sentence(words,at: time)
            revision &+= 1
        }
        guard let name = message["cursor"] as? String, let new = Cursor(rawValue: name) else { return }
        if cursor == .hide {
            follow = Follow()
            clickAt = -.infinity
            target = nil
        }
        cursor = new
        hideAt = (message["hide_in"] as? Double).map { time + max(0,$0) } ?? .infinity
        if new == .hide { return }
        appearance = new
        cursorText = message["text"] as? String ?? new.label
        if message["click"] as? Bool == true {
            clickAt = time
            clickPoint = mouse()
        }
        if let edges = message["target"] as? [Double], edges.count == 4,
           edges.allSatisfy({ $0.isFinite && abs($0) < 1e7 }),
           edges[2] > edges[0],edges[3] > edges[1] {
            target = CGRect(x: edges[0],y: edges[1],width: edges[2]-edges[0],height: edges[3]-edges[1])
            targetAt = time
        } else if new != .flying { target = nil }
    }

    mutating func advance(at time: Double, dt: Double, orbDelta: Double? = nil) {
        if time >= hideAt { cursor = .hide }
        if time-lastLevel > 0.22 { input = 0 }
        let tau = input > pointerLevel ? 0.034 : 0.19
        pointerLevel += (input-pointerLevel)*Float(1-exp(-dt/tau))
        let blend = Float(1-exp(-dt/0.16))
        if mode != .hide {
            pointerThink += ((mode == .think ? 1 : 0)-pointerThink)*blend
            pointerSpeak += ((mode == .speak ? 1 : 0)-pointerSpeak)*blend
        }
        clock += dt*(0.91+Double(pointerThink)*0.61+Double(pointerLevel)*(0.55+Double(pointerSpeak)*1.35))
        cursorOpacity = min(1,max(0,cursorOpacity+Float(dt)*(cursor == .hide ? -8 : 10)))
        advanceOrb(dt: orbDelta ?? dt)
    }

    private mutating func advanceOrb(dt: Double) {
        let oldRate = orbRate
        let oldThink = think
        amplitude.advance(to: Double(input),rate: 30,dt: dt)
        if mode != .hide {
            thought.advance(to: mode == .think ? 1 : 0,rate: 15,dt: dt)
            speech.advance(to: mode == .speak ? 1 : 0,rate: 15,dt: dt)
        }
        opacity = min(1,max(0,opacity+Float(dt)*(mode == .hide ? -3.4 : 2)))
        precession += Float(dt)*(oldThink+think)*0.93
        orbClock += dt*(oldRate+orbRate)*0.5
    }
}
