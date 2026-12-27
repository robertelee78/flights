import AppKit

// Only the broker launches this surface. No environment switch can simulate a click.
struct ConsentDialog {
    let alert = NSAlert()
    private let name = NSTextField(string: "")
    private let birth = NSTextField(string: "")
    private let profile: Bool
    private var canConfirm = true

    init(title: String, detail: String, profile: Bool) {
        self.profile = profile
        alert.messageText = title
        if profile {
            alert.informativeText = detail
        } else {
            let rows = detail.components(separatedBy: "\n").map { line -> NSTextField in
                let row = NSTextField(labelWithString: line)
                row.usesSingleLineMode = true
                row.lineBreakMode = .byClipping
                row.sizeToFit()
                return row
            }
            let width = rows.map { $0.frame.width }.max() ?? 0
            let panel = NSStackView(views: rows)
            panel.orientation = .vertical
            panel.alignment = .leading
            panel.spacing = 6
            panel.frame.size = panel.fittingSize
            alert.accessoryView = panel
            let screen = NSScreen.main?.visibleFrame.size ?? .zero
            if width > min(550, screen.width - 200) || panel.frame.height > screen.height - 240 {
                alert.accessoryView = nil
                alert.informativeText = "Details cannot be shown in full. Cancel and review the selection."
                canConfirm = false
            }
        }
        alert.alertStyle = .informational
        // Return, Escape and closing the window never grant permission.
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\r"
        alert.addButton(withTitle: profile ? "Save locally" : "Confirm").keyEquivalent = ""
        alert.buttons[1].isEnabled = canConfirm
        if profile {
            name.placeholderString = "Passenger name"
            birth.placeholderString = "Date of birth (YYYY-MM-DD)"
            let panel = NSStackView(views: [name, birth])
            panel.orientation = .vertical
            panel.alignment = .leading
            panel.spacing = 10
            for field in [name, birth] {
                field.widthAnchor.constraint(equalToConstant: 320).isActive = true
                field.setAccessibilityLabel(field.placeholderString)
            }
            panel.frame = NSRect(x: 0, y: 0, width: 320, height: 60)
            alert.accessoryView = panel
            alert.window.initialFirstResponder = name
        }
    }

    func present() -> [String: String]? {
        NSApplication.shared.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertSecondButtonReturn, canConfirm else { return nil }
        if !profile { return [:] }
        return ["name": name.stringValue, "birth": birth.stringValue]
    }
}
