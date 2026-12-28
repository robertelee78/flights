import Foundation

@main
struct NativeTests {
    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let bridge = Bridge(directory: directory, build: "active")
        let id = UUID()
        let probe = ["action": "bridge-check", "id": id.uuidString]
        precondition(bridge.acknowledge(probe) == "denied")
        try bridge.begin(id)
        precondition(bridge.pendingChecks() == [id.uuidString])
        let stale = Bridge(directory: directory, build: "old")
        precondition(stale.pendingChecks().isEmpty)
        precondition(stale.acknowledge(probe) == "denied")
        precondition(bridge.acknowledge(probe) == "answered")
        precondition(bridge.pendingChecks().isEmpty)
        precondition(bridge.acknowledge(probe) == "denied")
        bridge.clear(id)
        var time = Date()
        let access = SiteAccess(bridge: bridge, now: { time })
        let profile = BrowserProfile(instance: UUID(), system: nil)
        let other = BrowserProfile(instance: UUID(), system: nil)
        let named = BrowserProfile(instance: profile.instance, system: UUID())
        let nonce = UUID().uuidString
        func check(_ value: String?, _ expected: String) { precondition(value == expected, "expected \(expected); received \(value ?? "nil")") }
        func pref(_ action: String, _ value: String, _ site: Airline = .delta) -> [String: String] {
            ["action": action, "site": site.origin, "nonce": value]
        }
        try check(access.begin(UUID(), airline: .delta, open: true), "not-enrolled")
        try check(access.preference(pref("enroll", nonce), profile: nil), "denied")
        try check(access.preference(pref("enroll", nonce), profile: profile), "enrolled")
        try check(access.preference(pref("status", nonce), profile: other), "denied")
        try check(access.preference(pref("status", nonce), profile: named), "denied")
        try check(access.preference(pref("enroll", nonce), profile: other), "denied")
        try check(access.begin(UUID(), airline: .virgin, open: false), "not-enrolled")
        for open in [false, true, true] {
            let request = UUID()
            try bridge.begin(request, siteRequest: true)
            precondition(bridge.pendingChecks().isEmpty && !bridge.isCheck(request))
            let restarted = SiteAccess(bridge: bridge, now: { time })
            try check(restarted.begin(request, airline: .delta, open: open), "pending")
            try check(access.begin(UUID(), airline: .delta, open: true), "busy")
            let resolve = ["action": "resolve", "id": request.uuidString]
            try check(access.route(resolve, profile: other)["status"], "denied")
            try check(SiteAccess(bridge: stale).route(resolve, profile: profile)["status"], "denied")
            try check(access.route(resolve, profile: profile)["site"], Airline.delta.origin)
            let claim = ["action": "claim", "id": request.uuidString, "nonce": nonce]
            try check(access.route(claim, profile: profile)["status"], open ? "open" : "answered")
            try check(access.route(claim, profile: profile)["status"], "denied")
            if open {
                let opened = ["action": "opened", "id": request.uuidString, "nonce": nonce]
                try check(restarted.route(opened, profile: profile)["status"], "answered")
                try check(restarted.route(opened, profile: profile)["status"], "denied")
            }
            try check(String(contentsOf: bridge.file(request, "result"), encoding: .utf8), open ? "opened" : "enrolled")
            bridge.clear(request)
        }
        try check(access.begin(id, airline: .delta, open: true), "pending")
        time.addTimeInterval(11)
        let resolve = ["action": "resolve", "id": id.uuidString]
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.begin(id, airline: .delta, open: true), "pending")
        try access.cancel(id, airline: .delta)
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.begin(id, airline: .delta, open: true), "pending")
        try check(access.preference(pref("revoke", nonce), profile: profile), "revoked")
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.preference(pref("enroll", nonce), profile: profile), "denied")
        let replacement = UUID().uuidString
        try check(access.preference(pref("enroll", replacement), profile: profile), "enrolled")
        try check(access.preference(pref("revoke", nonce), profile: profile), "revoked")
        try check(access.preference(pref("status", replacement), profile: profile), "enrolled")
        try access.revokeAll()
        try check(access.preference(pref("status", replacement), profile: profile), "denied")
        try check(access.preference(pref("enroll", replacement), profile: profile), "denied")
        print("Native transport, repeat invocation, scope, expiry, cancellation, revocation and replay tests passed")
    }
}
