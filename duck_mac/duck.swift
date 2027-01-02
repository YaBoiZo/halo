// Turns down everything the Mac is playing except Halo, for as long as it listens or talks.
// Reads "down" / "up" on stdin. Nothing is saved or changed in any app: the sound is routed through here while it is
// down, so when this program ends for any reason, macOS puts everything back by itself.
import AudioToolbox
import CoreAudio
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)
let level = Float(CommandLine.arguments[1])!
let haloPID = pid_t(CommandLine.arguments[2])!
let queue = DispatchQueue(label: "duck")

final class Shared {        // read by the sound thread
    var gain: Float = 1, target: Float = 1, rate: Float = 48000, heard = false
}

func read<T>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector, _ value: inout T) -> OSStatus {
    var address = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                             mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<T>.size)
    return withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0) }
}

func processObject(_ pid: pid_t) -> AudioObjectID? {
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
                                             mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var pid = pid, object = AudioObjectID(kAudioObjectUnknown), size = UInt32(MemoryLayout<AudioObjectID>.size)
    let error = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address,
                                           UInt32(MemoryLayout<pid_t>.size), &pid, &size, &object)
    return error == noErr && object != kAudioObjectUnknown ? object : nil
}

func somethingElsePlays(_ ours: [AudioObjectID]) -> Bool {
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
                                             mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    let system = AudioObjectID(kAudioObjectSystemObject)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr, size > 0 else { return false }
    var list = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &address, 0, nil, &size, &list) == noErr else { return false }
    return list.contains { object in
        var running: UInt32 = 0
        return !ours.contains(object) && read(object, kAudioProcessPropertyIsRunningOutput, &running) == noErr && running != 0
    }
}

final class Dip {
    let shared = Shared()
    var tap = AudioObjectID(kAudioObjectUnknown), device = AudioObjectID(kAudioObjectUnknown)
    var proc: AudioDeviceIOProcID?
    var output = AudioDeviceID(kAudioObjectUnknown)

    init?(_ ours: [AudioObjectID]) {
        let about = CATapDescription(stereoGlobalTapButExcludeProcesses: ours)
        about.name = "Halo turning the room down"
        about.isPrivate = true
        about.muteBehavior = .mutedWhenTapped
        var error = AudioHardwareCreateProcessTap(about, &tap)
        guard error == noErr else { print("error tap \(error)"); return nil }
        var uid: CFString = "" as CFString
        guard read(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice, &output) == noErr,
              read(output, kAudioDevicePropertyDeviceUID, &uid) == noErr else { print("error output"); close(); return nil }
        let both: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Halo dip", kAudioAggregateDeviceUIDKey: UUID().uuidString,
            kAudioAggregateDeviceMainSubDeviceKey: uid, kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,      // never "tapautostart": that waits seconds to begin
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: uid]],
            kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: about.uuid.uuidString,
                                               kAudioSubTapDriftCompensationKey: true]],
        ]
        error = AudioHardwareCreateAggregateDevice(both as CFDictionary, &device)
        guard error == noErr else { print("error device \(error)"); close(); return nil }
        var rate: Float64 = 48000
        if read(device, kAudioDevicePropertyNominalSampleRate, &rate) == noErr, rate > 0 { shared.rate = Float(rate) }
        let shared = self.shared
        error = AudioDeviceCreateIOProcIDWithBlock(&proc, device, nil) { _, input, _, output, _ in
            let out = UnsafeMutableAudioBufferListPointer(output)
            for buffer in out { if let data = buffer.mData { memset(data, 0, Int(buffer.mDataByteSize)) } }
            // a speaker with its own mic lists that first; the tap is always last
            guard let source = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input)).last,
                  let from = source.mData?.assumingMemoryBound(to: Float.self), source.mNumberChannels > 0 else { return }
            let channels = Int(source.mNumberChannels)
            let frames = Int(source.mDataByteSize) / MemoryLayout<Float>.size / channels
            let step = 1 / (shared.rate * (shared.target < shared.gain ? 0.12 : 0.5))
            let start = shared.gain
            var end = start, position = 0
            for buffer in out {
                guard let to = buffer.mData?.assumingMemoryBound(to: Float.self) else { continue }
                let wide = Int(buffer.mNumberChannels)
                let count = min(frames, Int(buffer.mDataByteSize) / MemoryLayout<Float>.size / max(wide, 1))
                var gain = start
                for frame in 0..<count {
                    gain = gain > shared.target ? max(shared.target, gain - step) : min(shared.target, gain + step)
                    for channel in 0..<wide where position + channel < 2 {
                        let sample = from[frame * channels + min(position + channel, channels - 1)]
                        if sample != 0 { shared.heard = true }
                        to[frame * wide + channel] = sample * gain
                    }
                }
                end = gain
                position += wide
            }
            shared.gain = end
        }
        guard error == noErr else { print("error start \(error)"); close(); return nil }
    }

    var running = false

    func start() -> Bool {      // other apps are only muted while this runs
        shared.gain = 1; shared.heard = false
        running = AudioDeviceStart(device, proc) == noErr
        return running
    }

    func stop() {
        if running { AudioDeviceStop(device, proc) }
        running = false
    }

    func close() {
        stop()
        if let proc { AudioDeviceDestroyIOProcID(device, proc) }
        if device != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(device) }
        if tap != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tap) }
    }
}

var wanted = false, gaveUp = false
var dip: Dip?           // made ahead of time, so lowering is only a start
var ours: [AudioObjectID] = []
var since = Date(), closing: Date?

func prepare() {
    guard dip == nil, let halo = processObject(haloPID), let me = processObject(getpid()) else { return }
    ours = [halo, me]
    dip = Dip(ours)
    if dip == nil { gaveUp = true }
}

func step() {
    if let now = dip {
        var current = AudioDeviceID(kAudioObjectUnknown)
        if read(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice, &current) == noErr,
           current != now.output {
            now.close(); dip = nil; closing = nil; print("speaker changed")
        } else if now.running, !now.shared.heard, Date().timeIntervalSince(since) > 1 {
            // only silence comes through: macOS isn't letting us hear it, and holding on would mute his music
            now.stop(); gaveUp = true; print("silent")
        } else if let end = closing, Date() > end {
            now.stop(); closing = nil; print("restored")
        }
    }
    if dip == nil, !gaveUp { prepare() }
    if wanted, !gaveUp, let now = dip, !now.running, somethingElsePlays(ours) {
        let began = Date()
        since = began; closing = nil
        now.shared.target = level
        gaveUp = !now.start()
        print(gaveUp ? "error start" : "lowered \(Int(Date().timeIntervalSince(began) * 1000)) ms")
    }
}

let timer = DispatchSource.makeTimerSource(queue: queue)
timer.schedule(deadline: .now(), repeating: 0.2)
var ticks = 0
timer.setEventHandler {
    ticks += 1
    if wanted || dip?.running == true || ticks % 10 == 0 { step() }     // idle: a look every 2 s for a new speaker
}
timer.resume()
print("ready")
while let line = readLine() {
    queue.sync {
        switch line {
        case "down": wanted = true; gaveUp = false; closing = nil; dip?.shared.target = level; step()
        case "up":
            wanted = false; gaveUp = false; dip?.shared.target = 1
            if dip?.running == true { closing = Date().addingTimeInterval(0.6) }
        default: break
        }
    }
}
queue.sync { dip?.close() }
