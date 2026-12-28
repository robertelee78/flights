import Foundation
import SafariServices
import OSLog
import Darwin
import CoreFoundation

private struct Binding: Codable {
    let site: String
    let tab: Int
    let nonce: String
    let expires: TimeInterval
}

// The extension process may be restarted between messages. Its private sandbox
// container holds only pending bindings; flock serializes competing processes.
final class BindingStore {
    private let file: URL
    private let now: () -> TimeInterval
    private let sites: Set<String> = ["https://www.delta.com", "https://www.virginatlantic.com"]

    init(file: URL, now: @escaping () -> TimeInterval = { Date().timeIntervalSince1970 }) {
        self.file = file
        self.now = now
    }

    func handle(_ message: Any?) -> String {
        guard let message = message as? [String: Any],
              Set(message.keys) == Set(["action", "site", "tab", "nonce"]),
              let action = message["action"] as? String,
              ["start", "confirm", "mismatch", "cancel"].contains(action),
              let site = message["site"] as? String, sites.contains(site),
              let number = message["tab"] as? NSNumber,
              CFGetTypeID(number) != CFBooleanGetTypeID(),
              number.doubleValue.isFinite, number.doubleValue.rounded() == number.doubleValue,
              number.doubleValue > 0, number.doubleValue <= 9_007_199_254_740_991,
              let nonce = message["nonce"] as? String,
              let uuid = UUID(uuidString: nonce), uuid.uuidString.lowercased() == nonce.lowercased()
        else { return "denied" }
        let tab = number.intValue
        let nonceKey = nonce.lowercased()
        do {
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            let fd = open(file.path, O_RDWR | O_CREAT | O_CLOEXEC, S_IRUSR | S_IWUSR)
            guard fd >= 0 else { return "denied" }
            defer { close(fd) }
            guard flock(fd, LOCK_EX) == 0 else { return "denied" }
            defer { flock(fd, LOCK_UN) }
            let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
            let data = try handle.readToEnd() ?? Data()
            var bindings = data.isEmpty ? [] : try JSONDecoder().decode([Binding].self, from: data)
            let time = now()
            let matching = bindings.first { $0.site == site && $0.tab == tab && $0.nonce == nonceKey }
            let expired = matching.map { $0.expires <= time } ?? false
            bindings.removeAll { $0.expires <= time }
            let status: String
            if action == "start" {
                if expired { status = "expired" }
                else if bindings.contains(where: { $0.site == site }) { status = "busy" }
                else {
                    bindings.append(Binding(site: site, tab: tab, nonce: nonceKey, expires: time + 300))
                    status = "pending"
                }
            } else if expired {
                status = "expired"
            } else if let index = bindings.firstIndex(where: { $0.site == site && $0.tab == tab && $0.nonce == nonceKey }) {
                bindings.remove(at: index)
                switch action {
                case "confirm": status = "confirmed"
                case "mismatch": status = "mismatch"
                default: status = "cancelled"
                }
            } else {
                status = "denied"
            }
            let encoded = try JSONEncoder().encode(bindings)
            try handle.seek(toOffset: 0)
            try handle.write(contentsOf: encoded)
            try handle.truncate(atOffset: UInt64(encoded.count))
            return status
        } catch {
            return "denied"
        }
    }
}

final class SafariWebExtensionHandler: NSObject, NSExtensionRequestHandling {
    private static let store = BindingStore(file: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("Flights/pending.json"))

    func beginRequest(with context: NSExtensionContext) {
        let request = context.inputItems.first as? NSExtensionItem
        let input = request?.userInfo?[SFExtensionMessageKey] as? [String: Any]
        let status: String
        let log = Logger(subsystem: "com.flights.concierge", category: "transport")
        if let input, input["action"] as? String == "bridge-check" {
            status = Bridge.current()?.acknowledge(input) ?? "denied"
            log.notice("Reply: \(status, privacy: .public)")
        } else if input?["action"] as? String == "bridge-ready" {
            status = "ready"
            log.notice("Native port ready")
        } else if input?["action"] as? String == "bridge-invalid" {
            status = "denied"
            log.error("Unrecognized dispatch envelope")
        } else {
            status = Self.store.handle(input)
        }
        let response = NSExtensionItem()
        var reply: [String: Any] = ["status": status]
        if status == "ready" {
            reply["checks"] = Bridge.current()?.pendingChecks() ?? []
        }
        response.userInfo = [SFExtensionMessageKey: reply]
        context.completeRequest(returningItems: [response], completionHandler: nil)
    }
}
