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
        let operations: [String: SiteOperation] = ["--site-status": .status, "--open-search": .open,
                                                   "--check-control": .inspect, "--match-account": .match]
        if let flag = args.first, let operation = operations[flag] {
            guard args.count == 2, let airline = Airline(rawValue: args[1]) else { print("invalid-site"); exit(2) }
            checkBridge(airline, operation: operation)
            return
        }
        if args.count == 2, args[0] == "--research" {
            guard let airline = Airline(rawValue: args[1]) else { print("invalid-site"); exit(2) }
            research(airline)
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

    private static func checkBridge(_ airline: Airline? = nil, operation: SiteOperation = .status, requireProfile: Bool = false) {
        guard let bridge = Bridge.current() else { print("team-build-required"); exit(2) }
        let access = SiteAccess(bridge: bridge)
        let id = UUID()
        func cleanup() {
            if let airline { try? access.cancel(id, airline: airline) }
            bridge.clear(id)
        }
        do {
            if let airline {
                let result = try access.begin(id, airline: airline, operation: operation)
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
            let expected: String
            switch operation {
            case .status: expected = "enrolled"
            case .open: expected = "opened"
            case .inspect: expected = "control-visible"
            case .match: expected = "matched"
            case .research: expected = "researched"
            }
            if result == expected { print(expected); exit(0) }
            if let result, ["permission-missing", "unbound", "mismatch", "auth-required", "ambiguous", "off-origin", "unavailable-control"].contains(result) {
                print(result)
                exit(2)
            }
            print("failed")
            exit(1)
        }
        watcher.resume()
        // A cold extension may attach after Safari reports no recipient. Its
        // startup handshake picks up this same probe without a second dispatch.
        SFSafariApplication.dispatchMessage(withName: "flight-bridge-check", toExtensionWithIdentifier: "com.flights.concierge.Extension", userInfo: ["id": id.uuidString], completionHandler: nil)
        let timeout: TimeInterval = operation == .match || operation == .inspect ? 40 : 10
        withExtendedLifetime(watcher) { RunLoop.main.run(until: Date().addingTimeInterval(timeout)) }
        cleanup()
        print("no-extension-reply")
        exit(1)
    }

    // One bounded, attended read-only inquiry. The inquiry arrives as JSON on
    // stdin (never page text or an approval flag); stdout carries a status word
    // or the validated, sanitized evidence record. Nothing else is printed.
    private static func research(_ airline: Airline) {
        guard let bridge = Bridge.current() else { print("team-build-required"); exit(2) }
        let input = FileHandle.standardInput.readDataToEndOfFile()
        guard input.count <= 16384,
              let inquiry = try? JSONDecoder().decode(ResearchInquiry.self, from: input),
              inquiry.valid else { print("invalid-inquiry"); exit(2) }
        let access = SiteAccess(bridge: bridge)
        let id = UUID()
        func cleanup() {
            try? access.cancel(id, airline: airline)
            bridge.clear(id)
        }
        do {
            let result = try access.beginResearch(id, airline: airline, inquiry: inquiry)
            guard result == "pending" else { print(result); exit(2) }
            try bridge.begin(id, siteRequest: true)
        } catch { cleanup(); print("bridge-storage-unavailable"); exit(1) }
        let fd = open(bridge.file(id, "pending").path, O_EVTONLY)
        guard fd >= 0 else { cleanup(); print("bridge-watch-unavailable"); exit(1) }
        let watcher = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: .rename, queue: .main)
        watcher.setEventHandler {
            let answered = FileManager.default.fileExists(atPath: bridge.file(id, "answered").path)
            let result = try? String(contentsOf: bridge.file(id, "result"), encoding: .utf8)
            cleanup()
            guard answered else { print("unconfirmed"); exit(1) }
            if let result, result.hasPrefix("{") {
                print("researched")
                print(result)
                exit(0)
            }
            if let result, ["permission-missing", "unbound", "mismatch", "auth-required", "ambiguous",
                            "off-origin", "unavailable-control", "unsupported", "denied"].contains(result) {
                print(result)
                exit(2)
            }
            print("failed")
            exit(1)
        }
        watcher.resume()
        SFSafariApplication.dispatchMessage(withName: "flight-bridge-check", toExtensionWithIdentifier: "com.flights.concierge.Extension", userInfo: ["id": id.uuidString], completionHandler: nil)
        withExtendedLifetime(watcher) { RunLoop.main.run(until: Date().addingTimeInterval(150)) }
        cleanup()
        print("no-extension-reply")
        exit(1)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
