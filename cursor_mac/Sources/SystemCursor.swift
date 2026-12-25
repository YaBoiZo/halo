import Cocoa

// One successful hide owns exactly one show, on the same display.
final class SystemCursor {
    static let shared = SystemCursor()
    private var hiddenOn: CGDirectDisplayID?
    private var replacing = false
    private var retryPending = false
    private let enable: () -> Bool
    private let hide: (CGDirectDisplayID) -> CGError
    private let show: (CGDirectDisplayID) -> CGError
    private lazy var allowed = enable()
    private var signals: [DispatchSourceSignal] = []

    init(enable: @escaping () -> Bool = SystemCursor.enableBackground,
         hide: @escaping (CGDirectDisplayID) -> CGError = CGDisplayHideCursor,
         show: @escaping (CGDirectDisplayID) -> CGError = CGDisplayShowCursor) {
        self.enable = enable
        self.hide = hide
        self.show = show
    }

    private static func enableBackground() -> Bool {
        let path = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        guard let library = dlopen(path, RTLD_LAZY) else { return false }
        defer { dlclose(library) }
        guard let main = dlsym(library, "CGSMainConnectionID"),
              let property = dlsym(library, "CGSSetConnectionProperty") else { return false }
        typealias Connection = @convention(c) () -> Int32
        typealias SetProperty = @convention(c) (Int32, Int32, CFString, CFTypeRef) -> Int32
        let c = unsafeBitCast(main, to: Connection.self)()
        let set = unsafeBitCast(property, to: SetProperty.self)
        return c != 0 && set(c, c, "SetsCursorInBackground" as CFString, kCFBooleanTrue) == 0
    }

    func replace(on display: @autoclosure () -> CGDirectDisplayID) {
        guard !replacing else { return }
        replacing = true
        guard hiddenOn == nil, allowed else { return }
        let id = display()
        if hide(id) == .success { hiddenOn = id }
    }

    func restore() {
        replacing = false
        guard let display = hiddenOn else { return }
        if show(display) == .success {
            hiddenOn = nil
        } else if !retryPending {
            // The display link can already be idle after a transient display error.
            retryPending = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { [weak self] in
                self?.retryPending = false
                if self?.replacing == false { self?.restore() }
            }
        }
    }

    func watchSignals(terminate: @escaping () -> Void) {
        // Keep Core Graphics and AppKit on the main queue, outside signal handlers.
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler(handler: terminate)
            signals.append(source)
            source.resume()
        }
    }
}
