import Foundation
import Darwin

// Only a matching signed app and extension share this directory. The caller
// creates each pending file; a native reply can consume it exactly once.
struct Bridge {
    let directory: URL
    let build: String

    static func current() -> Bridge? {
        guard let group = Bundle.main.object(forInfoDictionaryKey: "FlightsAppGroup") as? String,
              let build = Bundle.main.object(forInfoDictionaryKey: "FlightsBuild") as? String,
              let root = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)
        else { return nil }
        return Bridge(directory: root, build: build)
    }

    func file(_ id: UUID, _ phase: String) -> URL {
        directory.appendingPathComponent("flight-\(id.uuidString).\(phase)")
    }

    func begin(_ id: UUID, siteRequest: Bool = false) throws {
        let marker = siteRequest ? "site:" + build : build
        try Data(marker.utf8).write(to: file(id, "pending"), options: .withoutOverwriting)
    }

    func isCheck(_ id: UUID) -> Bool {
        (try? Data(contentsOf: file(id, "pending"))) == Data(build.utf8)
    }

    // Safari can start the background page after dispatch has completed.
    // Return only outstanding transport probes, never replay airline actions.
    func pendingChecks() -> [String] {
        let files = (try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []
        return files.compactMap { name in
            guard name.hasPrefix("flight-"), name.hasSuffix(".pending"),
                  let id = UUID(uuidString: String(name.dropFirst(7).dropLast(8))),
                  let pending = try? Data(contentsOf: file(id, "pending")),
                  pending == Data(build.utf8) else { return nil }
            return id.uuidString
        }
    }

    func acknowledge(_ message: [String: Any], siteRequest: Bool = false) -> String {
        guard message.count == 2, message["action"] as? String == "bridge-check",
              let value = message["id"] as? String, let id = UUID(uuidString: value),
              let pending = try? Data(contentsOf: file(id, "pending")),
              pending == Data((siteRequest ? "site:" + build : build).utf8)
        else { return "denied" }
        return rename(file(id, "pending").path, file(id, "answered").path) == 0 ? "answered" : "denied"
    }

    func clear(_ id: UUID) {
        for phase in ["pending", "answered", "result"] { try? FileManager.default.removeItem(at: file(id, phase)) }
    }
}
