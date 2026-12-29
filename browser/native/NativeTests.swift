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
        let fingerprint = String(repeating: "a", count: 64)
        func remember(_ value: String = nonce, site: Airline = .delta) -> [String: Any] {
            ["action": "remember", "site": site.origin, "nonce": value, "fingerprint": fingerprint]
        }
        try check(access.begin(UUID(), airline: .delta, operation: .open), "not-enrolled")
        try check(access.remember(remember(), profile: profile), "denied")
        try check(access.preference(pref("enroll", nonce), profile: nil), "denied")
        try check(access.preference(pref("enroll", nonce), profile: profile), "enrolled")
        try check(access.remember(remember(), profile: nil), "denied")
        try check(access.remember(remember(), profile: other), "denied")
        try check(access.remember(remember(UUID().uuidString), profile: profile), "denied")
        try check(access.remember(remember(), profile: named), "denied")
        try check(access.remember(["action": "remember", "site": Airline.delta.origin, "nonce": nonce], profile: profile), "denied")
        try check(access.remember(remember(site: .virgin), profile: profile), "denied")
        let busy = UUID()
        try check(access.begin(busy, airline: .delta, operation: .status), "pending")
        try check(access.remember(remember(), profile: profile), "busy")
        try access.cancel(busy, airline: .delta)
        try check(access.preference(pref("status", nonce), profile: other), "denied")
        try check(access.preference(pref("status", nonce), profile: named), "denied")
        try check(access.preference(pref("enroll", nonce), profile: other), "denied")
        try check(access.begin(UUID(), airline: .virgin, operation: .status), "not-enrolled")
        let fresh = UUID().uuidString
        try check(access.preference(pref("enroll", fresh, .virgin), profile: profile), "enrolled")
        try check(access.preference(pref("enroll", fresh, .virgin), profile: other), "denied")
        let replacementProfile = UUID().uuidString
        try check(access.preference(pref("enroll", replacementProfile, .virgin), profile: other), "enrolled")
        try check(access.preference(pref("status", replacementProfile, .virgin), profile: other), "enrolled")
        try check(access.preference(pref("status", replacementProfile, .virgin), profile: profile), "denied")
        let unbound = UUID()
        try bridge.begin(unbound, siteRequest: true)
        try check(access.begin(unbound, airline: .delta, operation: .match), "pending")
        let claim = ["action": "claim", "id": unbound.uuidString, "nonce": nonce]
        try check(access.route(claim, profile: profile)["status"], "answered")
        try check(String(contentsOf: bridge.file(unbound, "result"), encoding: .utf8), "unbound")
        bridge.clear(unbound)
        for open in [false, true, true] {
            let request = UUID()
            try bridge.begin(request, siteRequest: true)
            precondition(bridge.pendingChecks().isEmpty && !bridge.isCheck(request))
            let restarted = SiteAccess(bridge: bridge, now: { time })
            try check(restarted.begin(request, airline: .delta, operation: open ? .open : .status), "pending")
            try check(access.begin(UUID(), airline: .delta, operation: .open), "busy")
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
        try check(access.begin(id, airline: .delta, operation: .open), "pending")
        time.addTimeInterval(11)
        let resolve = ["action": "resolve", "id": id.uuidString]
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.begin(id, airline: .delta, operation: .open), "pending")
        try access.cancel(id, airline: .delta)
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.begin(id, airline: .delta, operation: .open), "pending")
        try check(access.preference(pref("revoke", nonce), profile: profile), "revoked")
        try check(access.route(resolve, profile: profile)["status"], "denied")
        try check(access.preference(pref("enroll", nonce), profile: profile), "denied")
        let replacement = UUID().uuidString
        try check(access.preference(pref("enroll", replacement), profile: profile), "enrolled")
        try check(access.preference(pref("revoke", nonce), profile: profile), "revoked")
        try check(access.preference(pref("status", replacement), profile: profile), "enrolled")
        try check(access.preference(pref("revoke", replacement), profile: other), "revoked")
        try check(access.preference(pref("status", replacement), profile: profile), "denied")
        try access.revokeAll()
        try check(access.preference(pref("status", replacement), profile: profile), "denied")
        try check(access.preference(pref("enroll", replacement), profile: profile), "denied")
        print("Native transport, repeat invocation, scope, expiry, cancellation, revocation and replay tests passed")
    }
}
