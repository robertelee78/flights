import AppKit

let input = FileHandle.standardInput.readDataToEndOfFile()
guard let request = try? JSONDecoder().decode([String: String].self, from: input),
      let title = request["title"], let detail = request["detail"],
      isatty(STDOUT_FILENO) == 0 else { exit(2) }
NSApplication.shared.setActivationPolicy(.accessory)
let dialog = ConsentDialog(title: title, detail: detail, profile: request["kind"] == "profile")
guard let result = dialog.present() else { exit(1) }
FileHandle.standardOutput.write(try JSONEncoder().encode(result))
