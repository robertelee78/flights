import AppKit

struct PassengerSelection: Codable, Equatable {
    let site: String
    let itinerary: String
    let revision: String
    let party: Int
    let total_minor: Int64
    let currency: String
    let missing: String

    var isValid: Bool {
        ["delta", "virgin-atlantic"].contains(site) && currency == "USD" && party > 0
            && passengerText(itinerary) && passengerText(revision)
            && passengerText(missing, maximum: 120)
    }

    var lines: [String] {
        let magnitude = total_minor.magnitude
        let amount = "\(total_minor < 0 ? "-" : "")USD \(magnitude / 100).\(String(format: "%02d", Int(magnitude % 100)))"
        return ["Airline: \(site == "delta" ? "Delta" : "Virgin Atlantic")",
                "Itinerary: \(itinerary)", "Revision: \(revision)",
                "Passengers: \(party)", "Selected total: \(amount)", "Missing costs: \(missing)"]
    }
}

func passengerText(_ value: String, maximum: Int? = nil) -> Bool {
    !value.isEmpty && value == value.trimmingCharacters(in: .whitespacesAndNewlines)
        && (maximum == nil || value.unicodeScalars.count <= maximum!)
        && !value.unicodeScalars.contains {
            switch $0.properties.generalCategory {
            case .control, .format, .surrogate, .privateUse, .unassigned, .lineSeparator, .paragraphSeparator:
                return true
            default: return false
            }
        }
}

func passengerValue(_ value: String, field: String) -> Bool {
    guard passengerText(value, maximum: 120) else { return false }
    if field != "birth" { return true }
    guard value.range(of: "^[0-9]{4}-[0-9]{2}-[0-9]{2}$", options: .regularExpression) != nil else { return false }
    let parts = value.split(separator: "-").compactMap { Int($0) }
    guard parts.count == 3, parts[0] > 0 else { return false }
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(secondsFromGMT: 0)!
    let components = DateComponents(year: parts[0], month: parts[1], day: parts[2])
    guard let date = calendar.date(from: components) else { return false }
    let resolved = calendar.dateComponents([.year, .month, .day], from: date)
    guard resolved.year == parts[0], resolved.month == parts[1], resolved.day == parts[2] else { return false }
    var localCalendar = Calendar(identifier: .gregorian)
    localCalendar.timeZone = .current
    let today = localCalendar.dateComponents([.year, .month, .day], from: Date())
    guard let end = calendar.date(from: today) else { return false }
    return date <= end
}

enum PassengerDialogError: Error {
    case invalidInput
}

// All fields and the exact selected scope are visible locally. Nothing is saved.
final class PassengerDialog: NSObject, NSTextFieldDelegate {
    let alert = NSAlert()
    let selection: PassengerSelection
    let fields: [String]
    private(set) var inputs: [[NSTextField]] = []
    private var validRequest = false

    init(selection: PassengerSelection, fields: [String]) {
        self.selection = selection
        self.fields = fields
        super.init()
        validRequest = selection.isValid && !fields.isEmpty && Set(fields).count == fields.count
            && fields.allSatisfy { ["first_name", "last_name", "birth"].contains($0) }
        alert.messageText = "Private passenger entry"
        alert.informativeText = "Review each value before confirming. Release only the requested fields for reversible fill of this selection. No account access, booking, payment or saved profile. Cancel discards this entry."
        alert.alertStyle = .informational
        alert.addButton(withTitle: "Cancel").keyEquivalent = "\r"
        alert.addButton(withTitle: "Confirm private fill").keyEquivalent = ""
        alert.buttons[1].isEnabled = false
        guard validRequest else {
            alert.informativeText = "Invalid passenger request. Cancel and select again."
            return
        }
        let width: CGFloat = 470
        let panel = NSStackView()
        panel.orientation = .vertical
        panel.alignment = .leading
        panel.spacing = 8
        let scopePanel = NSStackView()
        scopePanel.orientation = .vertical
        scopePanel.alignment = .leading
        scopePanel.spacing = 4
        func label(_ text: String, bold: Bool = false, target: NSStackView? = nil) {
            let item = NSTextField(wrappingLabelWithString: text)
            if bold { item.font = .boldSystemFont(ofSize: NSFont.systemFontSize) }
            item.isSelectable = true
            item.widthAnchor.constraint(equalToConstant: width - 30).isActive = true
            (target ?? panel).addArrangedSubview(item)
        }
        for line in selection.lines { label(line, target: scopePanel) }
        for passenger in 0..<selection.party {
            label("Passenger \(passenger + 1)", bold: true)
            var row: [NSTextField] = []
            for field in fields {
                let title = field == "first_name" ? "First name" : field == "last_name" ? "Last name" : "Date of birth (YYYY-MM-DD)"
                label(title)
                let input = NSTextField(string: "")
                input.placeholderString = title
                input.setAccessibilityLabel("Passenger \(passenger + 1) \(title)")
                input.identifier = NSUserInterfaceItemIdentifier("passenger-\(passenger)-\(field)")
                input.delegate = self
                input.widthAnchor.constraint(equalToConstant: width - 30).isActive = true
                panel.addArrangedSubview(input)
                row.append(input)
            }
            inputs.append(row)
        }
        panel.translatesAutoresizingMaskIntoConstraints = false
        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: width, height: 380))
        scroll.hasVerticalScroller = true
        scroll.hasHorizontalScroller = false
        scroll.documentView = panel
        panel.widthAnchor.constraint(equalToConstant: width - 15).isActive = true
        panel.frame.size = panel.fittingSize
        let content = NSStackView(views: [scopePanel, scroll])
        content.orientation = .vertical
        content.alignment = .leading
        content.spacing = 12
        content.frame.size = content.fittingSize
        alert.accessoryView = content
        scopePanel.frame.size = scopePanel.fittingSize
        if scopePanel.frame.height > (NSScreen.main?.visibleFrame.height ?? 700) - 450 {
            validRequest = false
            alert.accessoryView = nil
            alert.informativeText = "The selected scope cannot be shown in full. Cancel and review the selection."
        }
        alert.window.initialFirstResponder = inputs.first?.first
        // No restoration identifier, UserDefaults, profile, file or pasteboard writes.
        alert.window.isRestorable = false
    }

    func controlTextDidBeginEditing(_ notification: Notification) {
        guard let editor = notification.userInfo?["NSFieldEditor"] as? NSTextView else { return }
        editor.isAutomaticTextCompletionEnabled = false
        editor.isAutomaticSpellingCorrectionEnabled = false
        editor.isContinuousSpellCheckingEnabled = false
        editor.isGrammarCheckingEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.isAutomaticDataDetectionEnabled = false
        editor.isAutomaticLinkDetectionEnabled = false
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
    }

    func controlTextDidChange(_ notification: Notification) {
        alert.buttons[1].isEnabled = values() != nil
    }

    private func values() -> [[String: String]]? {
        guard validRequest, inputs.count == selection.party else { return nil }
        var passengers: [[String: String]] = []
        for row in inputs {
            var values: [String: String] = [:]
            for (index, field) in fields.enumerated() {
                let value = row[index].stringValue
                guard passengerValue(value, field: field) else { return nil }
                values[field] = value
            }
            passengers.append(values)
        }
        return passengers
    }

    func present() throws -> [[String: String]]? {
        NSApplication.shared.activate(ignoringOtherApps: true)
        defer {
            alert.window.endEditing(for: nil)
            (alert.window.fieldEditor(false, for: nil) as? NSTextView)?.string = ""
            for row in inputs { for input in row { input.stringValue = "" } }
            alert.window.orderOut(nil)
        }
        guard alert.runModal() == .alertSecondButtonReturn else { return nil }
        guard let passengers = values() else { throw PassengerDialogError.invalidInput }
        return passengers
    }
}
