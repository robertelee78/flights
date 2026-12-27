import AppKit

@main
struct Walk {
    static func main() {
        NSApplication.shared.setActivationPolicy(.accessory)
        for profile in [true, false] {
            for choice in [0, 1] {
                let dialog = ConsentDialog(title: "Flight controls test · synthetic only", detail: "No account or purchase", profile: profile)
                let alert = dialog.alert
                precondition(alert.buttons[0].keyEquivalent == "\r")
                precondition(alert.buttons[1].keyEquivalent.isEmpty)
                if profile {
                    let fields = (alert.accessoryView as! NSStackView).arrangedSubviews as! [NSTextField]
                    fields[0].stringValue = "Test Passenger"
                    fields[1].stringValue = "2000-01-01"
                }
                DispatchQueue.main.async {
                    precondition(alert.window.isVisible)
                    alert.buttons[choice].performClick(nil)
                }
                let result = dialog.present()
                if choice == 0 { precondition(result == nil) }
                else if profile { precondition(result == ["name":"Test Passenger", "birth":"2000-01-01"]) }
                else { precondition(result == [:]) }
            }
        }
        print("AppKit: entry, confirmation and both cancellations verified")
    }
}
