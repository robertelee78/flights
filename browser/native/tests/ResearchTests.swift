import Foundation
import CryptoKit

// Compile with Bridge.swift, SiteAccess.swift, AccountMatch.swift and this file.
// Every enrollment, account and inquiry is synthetic; no test touches Safari,
// Keychain or an airline.
@main
struct ResearchTests {
    private static func check(_ value: String?, _ expected: String) {
        precondition(value == expected, "expected \(expected); received \(value ?? "nil")")
    }

    private static func fingerprint(_ seed: String) -> String {
        SHA256.hash(data: Data(seed.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func awards(_ program: String = "delta-skymiles") -> ResearchInquiry {
        ResearchInquiry(run: "run-1", revision: 3, market: "US", kind: .awards, program: program,
                        origin: "BOS", destination: "AMS", outbound: "2026-03-10", returnDate: "2026-03-17",
                        cabin: "business", adults: 2, children: [8])
    }

    private static func terms(_ program: String = "amex-mr") -> ResearchInquiry {
        ResearchInquiry(run: "run-2", revision: 1, market: "US", kind: .terms, program: program,
                        origin: "", destination: "", outbound: "", returnDate: "", cabin: "",
                        adults: 1, children: [])
    }

    private static func claim(_ id: UUID, _ nonce: String, _ action: String = "claim") -> [String: Any] {
        ["action": action, "id": id.uuidString, "nonce": nonce]
    }

    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let bridge = Bridge(directory: directory, build: "active")
        var time = Date()
        let key = SymmetricKey(size: .bits256)
        var access = SiteAccess(bridge: bridge, now: { time })
        access.accounts = AccountMatch(directory: directory, testKey: key)
        let profile = BrowserProfile(instance: UUID(), system: nil)
        let other = BrowserProfile(instance: UUID(), system: nil)
        let nonce = UUID()
        let nonceText = nonce.uuidString

        // No enrollment, no grant. No binding, no grant.
        check(try access.beginResearch(UUID(), airline: .delta, inquiry: awards()), "not-enrolled")
        check(try access.preference(["action": "enroll", "site": Airline.delta.origin, "nonce": nonceText], profile: profile), "enrolled")
        check(try access.beginResearch(UUID(), airline: .delta, inquiry: awards()), "unbound")
        check(try access.preference(["action": "enroll", "site": Airline.virgin.origin, "nonce": nonceText], profile: profile), "enrolled")
        check(try access.remember(["action": "remember", "site": Airline.virgin.origin, "nonce": nonceText,
                                   "fingerprint": fingerprint("other")], profile: profile), "bound")
        check(try access.beginResearch(UUID(), airline: .virgin, inquiry: terms()), "pending")

        // Malformed inquiries never mint a grant.
        check(try access.beginResearch(UUID(), airline: .virgin,
                inquiry: ResearchInquiry(run: "r", revision: 0, market: "US", kind: .awards, program: "x",
                                         origin: "BOS", destination: "AMS", outbound: "2026-03-10",
                                         returnDate: "2026-03-01", cabin: "business", adults: 1, children: [])), "denied")
        check(try access.beginResearch(UUID(), airline: .virgin,
                inquiry: ResearchInquiry(run: "r", revision: 0, market: "US", kind: .terms, program: "x",
                                         origin: "BOS", destination: "", outbound: "", returnDate: "",
                                         cabin: "", adults: 1, children: [])), "denied")
        check(try access.beginResearch(UUID(), airline: .virgin,
                inquiry: ResearchInquiry(run: "r", revision: 0, market: "US", kind: .terms, program: "x",
                                         origin: "", destination: "", outbound: "", returnDate: "",
                                         cabin: "", adults: 10, children: [])), "denied")

        // One open request per site: a second grant waits for the first to end.
        check(try access.beginResearch(UUID(), airline: .virgin, inquiry: terms()), "busy")
        check(try access.begin(UUID(), airline: .virgin, operation: .open), "busy")

        let virginRequest = try JSONDecoder().decode(Request.self, from: try Data(contentsOf: directory.appendingPathComponent("search-v1-virgin.request")))
        let id = virginRequest.id
        precondition(virginRequest.research == terms(), "Stored inquiry differs from the minted inquiry")

        // Resolve and claim are bound to the profile, build and nonce.
        check(try access.route(["action": "resolve", "id": id.uuidString], profile: other)["status"], "denied")
        check(try access.route(["action": "resolve", "id": id.uuidString], profile: profile)["status"], "check-permission")
        let wrongNonce = try access.route(claim(id, UUID().uuidString), profile: profile)
        check(wrongNonce["status"], "denied")
        let claimed = try access.route(claim(id, nonceText), profile: profile)
        check(claimed["status"], "research")
        check(claimed["site"], Airline.virgin.origin)
        let returned = try JSONDecoder().decode(ResearchInquiry.self, from: Data((claimed["inquiry"] ?? "").utf8))
        precondition(returned == terms(), "Claimed inquiry differs from the minted inquiry")
        // The grant is single-use: a second claim is denied and consumes nothing further.
        check(try access.route(claim(id, nonceText), profile: profile)["status"], "denied")

        // Expiry: past the deadline the claim is refused and a fresh grant mints.
        time = time.addingTimeInterval(121)
        check(try access.route(claim(id, nonceText), profile: profile)["status"], "denied")
        check(try access.beginResearch(UUID(), airline: .virgin, inquiry: terms("virgin-flying-club")), "pending")
        let second = try JSONDecoder().decode(Request.self, from: try Data(contentsOf: directory.appendingPathComponent("search-v1-virgin.request")))
        check(try access.route(claim(second.id, nonceText), profile: profile)["status"], "research")

        // Revocation removes an unclaimed or claimed grant and the binding.
        check(try access.preference(["action": "revoke", "site": Airline.virgin.origin, "nonce": nonceText], profile: profile), "revoked")
        check(try access.route(claim(second.id, nonceText), profile: profile)["status"], "denied")
        let fresh = UUID().uuidString
        check(try access.preference(["action": "enroll", "site": Airline.virgin.origin, "nonce": fresh], profile: profile), "enrolled")
        check(try access.beginResearch(UUID(), airline: .virgin, inquiry: terms()), "unbound")

        // Delta isolation: Virgin's state never authorizes or blocks Delta.
        check(try access.beginResearch(UUID(), airline: .delta, inquiry: awards()), "unbound")
        print("Native research grant, inquiry, single-use, expiry and revocation tests passed")
    }

    private struct Request: Decodable {
        let id: UUID
        let research: ResearchInquiry?
    }
}
