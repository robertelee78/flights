import Cocoa
import SafariServices

@main
final class AppDelegate: NSObject, NSApplicationDelegate {
    static func main() {
        if CommandLine.arguments.dropFirst() == ["--bridge-check"] {
            checkBridge()
            return
        }
        guard CommandLine.arguments.dropFirst() == ["--extension-status"] else {
            _ = NSApplicationMain(CommandLine.argc, CommandLine.unsafeArgv)
            return
        }
        // Safari resolves the extension relative to its signed containing app.
        // A standalone interpreter can report 'not found' even when it is enabled.
        SFSafariExtensionManager.getStateOfSafariExtension(withIdentifier: "com.flights.concierge.Extension") { state, error in
            if let state, error == nil {
                print(state.isEnabled ? "enabled" : "disabled")
                exit(state.isEnabled ? 0 : 2)
            }
            print("unknown")
            exit(1)
        }
        RunLoop.main.run(until: Date().addingTimeInterval(5))
        print("unknown")
        exit(1)
    }

    private static func checkBridge() {
        guard let bridge = Bridge.current() else { print("team-build-required"); exit(2) }
        let id = UUID()
        do { try bridge.begin(id) } catch { print("bridge-storage-unavailable"); exit(1) }
        let fd = open(bridge.file(id, "pending").path, O_EVTONLY)
        guard fd >= 0 else { bridge.clear(id); print("bridge-watch-unavailable"); exit(1) }
        let watcher = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .rename, queue: .main)
        watcher.setEventHandler {
            let answered = FileManager.default.fileExists(atPath: bridge.file(id, "answered").path)
            bridge.clear(id)
            print(answered ? "connected" : "unconfirmed")
            exit(answered ? 0 : 1)
        }
        watcher.resume()
        // A cold extension may attach after Safari reports no recipient. Its
        // startup handshake picks up this same probe without a second dispatch.
        SFSafariApplication.dispatchMessage(withName: "flight-bridge-check", toExtensionWithIdentifier: "com.flights.concierge.Extension", userInfo: ["id": id.uuidString], completionHandler: nil)
        withExtendedLifetime(watcher) { RunLoop.main.run(until: Date().addingTimeInterval(10)) }
        bridge.clear(id)
        print("no-extension-reply")
        exit(1)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
