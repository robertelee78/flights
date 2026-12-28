import AppKit

private struct PassengerRequest: Decodable {
    let selection: PassengerSelection
    let fields: [String]
}

private struct PassengerResponse: Encodable {
    let selection: PassengerSelection
    let fields: [String]
    let passengers: [[String: String]]
    let confirmed: Bool
}

@main
struct PassengerMain {
    static func main() {
        // Only anonymous process pipes, never terminal entry or redirected files.
        var inputStat = stat()
        var outputStat = stat()
        guard fstat(STDIN_FILENO, &inputStat) == 0,
              fstat(STDOUT_FILENO, &outputStat) == 0,
              inputStat.st_mode & S_IFMT == S_IFIFO,
              outputStat.st_mode & S_IFMT == S_IFIFO else { exit(2) }
        let data = FileHandle.standardInput.readDataToEndOfFile()
        guard let raw = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              Set(raw.keys) == ["selection", "fields"],
              let scope = raw["selection"] as? [String: Any],
              Set(scope.keys) == ["site", "itinerary", "revision", "party", "total_minor", "currency", "missing"],
              let request = try? JSONDecoder().decode(PassengerRequest.self, from: data),
              request.selection.isValid, !request.fields.isEmpty,
              Set(request.fields).count == request.fields.count,
              request.fields.allSatisfy({ ["first_name", "last_name", "birth"].contains($0) }) else { exit(2) }
        NSApplication.shared.setActivationPolicy(.accessory)
        NSApplication.shared.disableRelaunchOnLogin()
        let dialog = PassengerDialog(selection: request.selection, fields: request.fields)
        let passengers: [[String: String]]
        do {
            guard let entered = try dialog.present() else { exit(1) }
            passengers = entered
        } catch {
            exit(2)
        }
        let response = PassengerResponse(selection: request.selection, fields: request.fields,
                                         passengers: passengers, confirmed: true)
        guard let output = try? JSONEncoder().encode(response) else { exit(2) }
        FileHandle.standardOutput.write(output)
    }
}
