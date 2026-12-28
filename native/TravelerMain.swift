import AppKit

@main
struct TravelerMain {
    static func main() {
        let input = FileHandle.standardInput.readDataToEndOfFile()
        guard isatty(STDOUT_FILENO) == 0, input.count <= 256 * 1024,
              let request = try? JSONDecoder().decode(TravelerRequest.self, from: input),
              (1...20).contains(request.children), (1...request.children).contains(request.child),
              (1...366).contains(request.dates.count), Set(request.dates).count == request.dates.count,
              request.dates.allSatisfy(TravelerDialog.validDay), request.profiles.count <= 512,
              request.profiles.allSatisfy({ $0.name.count <= 120 && ($0.birth.isEmpty || TravelerDialog.validDay($0.birth)) })
        else { exit(2) }
        NSApplication.shared.setActivationPolicy(.accessory)
        guard let result = TravelerDialog(request: request).present() else { exit(1) }
        guard let output = try? JSONEncoder().encode(result) else { exit(2) }
        FileHandle.standardOutput.write(output)
    }
}
