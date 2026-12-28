import Cocoa
import SafariServices

@main
final class AppDelegate: NSObject, NSApplicationDelegate {
    static func main() {
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["--revoke-all"] {
            guard let bridge = Bridge.current() else { print("team-build-required"); exit(2) }
            do { try SiteAccess(bridge: bridge).revokeAll() }
            catch { print("bridge-storage-unavailable"); exit(1) }
            print("revoked")
            return
        }
        if args == ["--bridge-check"] || args == ["--profile-check"] {
            checkBridge(requireProfile: args[0] == "--profile-check")
            return
        }
        if args.first == "--site-status" || args.first == "--open-search" {
            guard args.count == 2, let airline = Airline(rawValue: args[1]) else { print("invalid-site"); exit(2) }
            checkBridge(airline, openPage: args[0] == "--open-search")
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

    private static func checkBridge(_ airline: Airline? = nil, openPage: Bool = false, requireProfile: Bool = false) {
        guard let bridge = Bridge.current() else { print("team-build-required"); exit(2) }
        let access = SiteAccess(bridge: bridge)
        let id = UUID()
        func cleanup() {
            if let airline { try? access.cancel(id, airline: airline) }
            bridge.clear(id)
        }
        do {
            if let airline {
                let result = try access.begin(id, airline: airline, open: openPage)
                guard result == "pending" else { print(result); exit(2) }
            }
            try bridge.begin(id, siteRequest: airline != nil)
        } catch { cleanup(); print("bridge-storage-unavailable"); exit(1) }
        let fd = open(bridge.file(id, "pending").path, O_EVTONLY)
        guard fd >= 0 else { cleanup(); print("bridge-watch-unavailable"); exit(1) }
        let watcher = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .rename, queue: .main)
        watcher.setEventHandler {
            let answered = FileManager.default.fileExists(atPath: bridge.file(id, "answered").path)
            let result = try? String(contentsOf: bridge.file(id, "result"), encoding: .utf8)
            cleanup()
            guard answered else { print("unconfirmed"); exit(1) }
            if requireProfile {
                if result == "profile-available" { print("profile-available"); exit(0) }
                print("profile-unavailable")
                exit(2)
            }
            if airline == nil { print("connected"); exit(0) }
            if result == (openPage ? "opened" : "enrolled") { print(openPage ? "opened" : "enrolled"); exit(0) }
            if result == "permission-missing" { print("permission-missing"); exit(2) }
            print("failed")
            exit(1)
        }
        watcher.resume()
        // A cold extension may attach after Safari reports no recipient. Its
        // startup handshake picks up this same probe without a second dispatch.
        SFSafariApplication.dispatchMessage(withName: "flight-bridge-check", toExtensionWithIdentifier: "com.flights.concierge.Extension", userInfo: ["id": id.uuidString], completionHandler: nil)
        withExtendedLifetime(watcher) { RunLoop.main.run(until: Date().addingTimeInterval(10)) }
        cleanup()
        print("no-extension-reply")
        exit(1)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
