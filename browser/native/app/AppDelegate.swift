import Cocoa
import SafariServices

@main
final class AppDelegate: NSObject, NSApplicationDelegate {
    static func main() {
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

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
