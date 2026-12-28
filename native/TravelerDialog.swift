import AppKit

struct TravelerProfile: Codable {
    let name: String
    let birth: String
}

struct TravelerRequest: Codable {
    let child: Int
    let children: Int
    let dates: [String]
    let profiles: [TravelerProfile]
    let pending: Bool
}

struct TravelerAnswer: Codable {
    let action: String
    let profile: Int
    let name: String?
    let birth: String?
}

// The production entry point has no test switches or simulated consent path.
final class TravelerDialog: NSObject, NSTextFieldDelegate {
    let alert = NSAlert()
    let picker = NSPopUpButton()
    let name = NSTextField(string: "")
    let birth = NSTextField(string: "")
    let validation = NSTextField(labelWithString: "")
    private let request: TravelerRequest

    init(request: TravelerRequest) {
        self.request = request
        super.init()
        alert.messageText = "Child \(request.child) of \(request.children) · private details"
        alert.informativeText = "Choose an existing traveler first, or enter missing details here. "
            + "Only ages on the requested travel days reach the planning session. Adults need no birth date for anonymous pricing. "
            + "Use once does not save corrections. Save on this Mac creates or updates the selected traveler for future use. Existing plans and watches do not change. "
            + "Forget saved removes that traveler's saved details, not existing plans or OS backups. "
            + "All changes wait until every child is complete; Cancel leaves saved details unchanged."
            + (request.pending ? " Changes from earlier choices are pending." : "")
        alert.alertStyle = .informational
        // Return, Escape and closing the window are never approval.
        for title in ["Cancel", "Use once", "Save on this Mac", "Forget saved"] {
            alert.addButton(withTitle: title)
        }
        alert.buttons[0].keyEquivalent = "\r"
        for button in alert.buttons.dropFirst() { button.keyEquivalent = "" }
        picker.addItems(withTitles: ["Enter a child (not saved)"] + request.profiles.enumerated().map {
            "\($0.offset + 1). \($0.element.name)"
        })
        picker.target = self
        picker.action = #selector(chooseProfile)
        picker.setAccessibilityLabel("Saved traveler or new child")
        name.placeholderString = "Private label (optional; stays on this Mac)"
        birth.placeholderString = "Date of birth (YYYY-MM-DD; private)"
        for field in [name, birth] {
            field.delegate = self
            field.setAccessibilityLabel(field.placeholderString)
        }
        validation.lineBreakMode = .byWordWrapping
        validation.maximumNumberOfLines = 3
        validation.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        let dates = NSScrollView(frame: NSRect(x: 0, y: 0, width: 420, height: 80))
        dates.hasVerticalScroller = true
        dates.borderType = .bezelBorder
        dates.heightAnchor.constraint(equalToConstant: 80).isActive = true
        let days = NSTextView(frame: NSRect(x: 0, y: 0, width: 400,
                                           height: max(80, CGFloat(request.dates.count) * 18)))
        days.isEditable = false
        days.isRichText = false
        days.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        days.string = request.dates.joined(separator: "\n")
        dates.documentView = days
        dates.setAccessibilityLabel("All requested local departure days")
        let heading = NSTextField(labelWithString: "Requested local departure days (scroll to review):")
        let panel = NSStackView(views: [picker, name, birth, heading, dates, validation])
        panel.orientation = .vertical
        panel.alignment = .leading
        panel.spacing = 10
        for view in panel.arrangedSubviews {
            view.widthAnchor.constraint(equalToConstant: 420).isActive = true
        }
        panel.frame.size = panel.fittingSize
        alert.accessoryView = panel
        alert.window.initialFirstResponder = picker
        updateValidation()
    }

    @objc func chooseProfile() {
        let index = picker.indexOfSelectedItem - 1
        name.stringValue = index >= 0 ? request.profiles[index].name : ""
        birth.stringValue = index >= 0 ? request.profiles[index].birth : ""
        updateValidation()
    }

    func controlTextDidChange(_ notification: Notification) { updateValidation() }

    static func validDay(_ value: String) -> Bool {
        guard value.utf8.count == 10 else { return false }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd"
        formatter.isLenient = false
        guard let date = formatter.date(from: value) else { return false }
        return formatter.string(from: date) == value
    }

    private func validDetails() -> Bool {
        let value = birth.stringValue
        guard Self.validDay(value), !request.dates.isEmpty,
              name.stringValue.count <= 120,
              name.stringValue.isEmpty || !name.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              !name.stringValue.unicodeScalars.contains(where: {
                  CharacterSet.controlCharacters.contains($0)
                      || CharacterSet.illegalCharacters.contains($0)
                      || CharacterSet(charactersIn: "\u{2028}\u{2029}").contains($0)
              }) else { return false }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.dateFormat = "yyyy-MM-dd"
        guard value <= formatter.string(from: Date()), request.dates.allSatisfy({ value <= $0 }) else { return false }
        let year = Int(value.prefix(4))!
        let ages = request.dates.map { day -> Int in
            Int(day.prefix(4))! - year - (day.suffix(5) < value.suffix(5) ? 1 : 0)
        }
        return ages.min()! < 18 && ages.max()! <= 120
    }

    private func updateValidation() {
        let valid = validDetails()
        alert.buttons[1].isEnabled = valid
        alert.buttons[2].isEnabled = valid
        alert.buttons[3].isEnabled = picker.indexOfSelectedItem > 0
        validation.stringValue = valid
            ? "Review these private fields. Use once leaves saved values unchanged."
            : "Enter a valid child's birth date, no later than today or any requested travel day."
        alert.accessoryView?.layoutSubtreeIfNeeded()
    }

    func present() -> TravelerAnswer? {
        NSApplication.shared.activate(ignoringOtherApps: true)
        let response = alert.runModal()
        let index = picker.indexOfSelectedItem - 1
        if response.rawValue == NSApplication.ModalResponse.alertThirdButtonReturn.rawValue + 1, index >= 0 {
            return TravelerAnswer(action: "forget", profile: index, name: nil, birth: nil)
        }
        guard (response == .alertSecondButtonReturn || response == .alertThirdButtonReturn),
              validDetails() else { return nil }
        return TravelerAnswer(action: response == .alertSecondButtonReturn ? "use_once" : "save",
                              profile: index, name: name.stringValue, birth: birth.stringValue)
    }
}
