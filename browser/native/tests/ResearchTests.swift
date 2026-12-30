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
        try completion()
        print("Native research grant, inquiry, single-use, expiry, revocation and evidence tests passed")
    }

    // The read never completes without the bound account, the same inquiry and
    // a bounded capture; a mismatched account or drifted scope ends the grant.
    private static func completion() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: directory) }
        let bridge = Bridge(directory: directory, build: "active")
        let stamp = Date(timeIntervalSince1970: 1_800_000_000)
        var access = SiteAccess(bridge: bridge, now: { stamp })
        access.accounts = AccountMatch(directory: directory, testKey: SymmetricKey(size: .bits256))
        let profile = BrowserProfile(instance: UUID(), system: nil)
        let nonce = UUID()
        let nonceText = nonce.uuidString
        check(try access.preference(["action": "enroll", "site": Airline.delta.origin, "nonce": nonceText], profile: profile), "enrolled")
        check(try access.remember(["action": "remember", "site": Airline.delta.origin, "nonce": nonceText,
                                   "fingerprint": fingerprint("delta-account")], profile: profile), "bound")
        let inquiry = awards()

        // A mismatched account ends the claimed grant and reports mismatch.
        let wrong = UUID()
        check(try access.beginResearch(wrong, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(wrong, siteRequest: true)
        check(try access.route(claim(wrong, nonceText), profile: profile)["status"], "research")
        let mismatch = try access.route(["action": "research-account", "id": wrong.uuidString,
                                         "nonce": nonceText, "fingerprint": fingerprint("other")], profile: profile)
        check(mismatch["status"], "answered")
        check(try String(contentsOf: bridge.file(wrong, "result"), encoding: .utf8), "mismatch")
        check(try access.route(claim(wrong, nonceText), profile: profile)["status"], "denied")

        let inquiryText = String(decoding: try JSONEncoder().encode(inquiry), as: UTF8.self)
        let otherText = String(decoding: try JSONEncoder().encode(awards("virgin-flying-club")), as: UTF8.self)
        let evidence = #"{"offers":[{"id":"offer-1","points":154400,"displayed_points":154400,"currency":"USD","taxes_minor":28800,"legs":[{"date":"2026-03-10","operating":"DL256","marketed":"","cabin":"business","brand":"delta-one","departure":"19:20","arrival":"08:15","arrival_date":"2026-03-11","stops":0}],"gaps":[]}],"gaps":["return-not-selected"]}"#

        // A result reply before the account match is refused and exhausts the grant.
        let unmatched = UUID()
        check(try access.beginResearch(unmatched, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(unmatched, siteRequest: true)
        check(try access.route(claim(unmatched, nonceText), profile: profile)["status"], "research")
        check(try access.route(["action": "researched", "id": unmatched.uuidString, "nonce": nonceText,
                                "inquiry": inquiryText, "evidence": evidence], profile: profile)["status"], "denied")
        check(try access.route(claim(unmatched, nonceText), profile: profile)["status"], "denied")

        // A matching account keeps the single claimed grant open for one read.
        let id = UUID()
        check(try access.beginResearch(id, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(id, siteRequest: true)
        check(try access.route(claim(id, nonceText), profile: profile)["status"], "research")
        let matched = try access.route(["action": "research-account", "id": id.uuidString,
                                        "nonce": nonceText, "fingerprint": fingerprint("delta-account")], profile: profile)
        check(matched["status"], "matched")
        check(try access.route(claim(id, nonceText), profile: profile)["status"], "denied")

        // Scope substitution is refused and expires the single grant.
        check(try access.route(["action": "researched", "id": id.uuidString, "nonce": nonceText,
                                "inquiry": otherText, "evidence": evidence], profile: profile)["status"], "denied")
        check(try access.route(claim(id, nonceText), profile: profile)["status"], "denied")
        check(try access.route(["action": "researched", "id": id.uuidString, "nonce": nonceText,
                                "inquiry": inquiryText, "evidence": evidence], profile: profile)["status"], "denied")

        // Malformed evidence is refused and also ends its grant.
        let broken = evidence.replacingOccurrences(of: "154400", with: "-4")
        let bad = UUID()
        check(try access.beginResearch(bad, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(bad, siteRequest: true)
        check(try access.route(claim(bad, nonceText), profile: profile)["status"], "research")
        check(try access.route(["action": "research-account", "id": bad.uuidString, "nonce": nonceText,
                                "fingerprint": fingerprint("delta-account")], profile: profile)["status"], "matched")
        check(try access.route(["action": "researched", "id": bad.uuidString, "nonce": nonceText,
                                "inquiry": inquiryText, "evidence": broken], profile: profile)["status"], "denied")
        check(try access.route(claim(bad, nonceText), profile: profile)["status"], "denied")

        // One valid read: the record is written and the grant is consumed.
        let good = UUID()
        check(try access.beginResearch(good, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(good, siteRequest: true)
        check(try access.route(claim(good, nonceText), profile: profile)["status"], "research")
        check(try access.route(["action": "research-account", "id": good.uuidString, "nonce": nonceText,
                                "fingerprint": fingerprint("delta-account")], profile: profile)["status"], "matched")
        let done = try access.route(["action": "researched", "id": good.uuidString, "nonce": nonceText,
                                     "inquiry": inquiryText, "evidence": evidence], profile: profile)
        check(done["status"], "answered")
        let record = try JSONDecoder().decode(ResearchRecord.self, from: try Data(contentsOf: bridge.file(good, "result")))
        check(record.site, Airline.delta.origin)
        check(record.run, "run-1")
        check(record.observed_at, 1_800_000_000)
        precondition(record.kind == .awards && record.program == "delta-skymiles" && record.revision == 3,
                     "The record must bind the exact inquiry")
        precondition(record.adults == 2 && record.children == [8] && record.gaps == ["return-not-selected"],
                     "The record must echo the exact party and gaps")
        precondition(record.offers.count == 1 && record.offers[0].legs[0].operating == "DL256",
                     "The record must retain the sanitized observation")
        // Replay after completion is denied: only enrollment survives the read.
        check(try access.route(["action": "researched", "id": good.uuidString, "nonce": nonceText,
                                "inquiry": inquiryText, "evidence": evidence], profile: profile)["status"], "denied")

        // Cancellation drops an open grant; a new grant can then start.
        let cancelled = UUID()
        check(try access.beginResearch(cancelled, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(cancelled, siteRequest: true)
        check(try access.route(claim(cancelled, nonceText), profile: profile)["status"], "research")
        try access.cancel(cancelled, airline: .delta)
        check(try access.route(claim(cancelled, nonceText), profile: profile)["status"], "denied")

        // Interruption (a failed read) finishes the claimed grant with its status.
        let interrupted = UUID()
        check(try access.beginResearch(interrupted, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(interrupted, siteRequest: true)
        check(try access.route(claim(interrupted, nonceText), profile: profile)["status"], "research")
        let failed = try access.route(["action": "failed", "id": interrupted.uuidString, "nonce": nonceText], profile: profile)
        check(failed["status"], "answered")
        check(try String(contentsOf: bridge.file(interrupted, "result"), encoding: .utf8), "failed")

        // An unsupported scope is a delivered refusal that also ends its grant.
        let unsupported = UUID()
        check(try access.beginResearch(unsupported, airline: .delta, inquiry: inquiry), "pending")
        try bridge.begin(unsupported, siteRequest: true)
        check(try access.route(claim(unsupported, nonceText), profile: profile)["status"], "research")
        let refused = try access.route(["action": "unsupported", "id": unsupported.uuidString, "nonce": nonceText], profile: profile)
        check(refused["status"], "answered")
        check(try String(contentsOf: bridge.file(unsupported, "result"), encoding: .utf8), "unsupported")
        check(try access.route(claim(unsupported, nonceText), profile: profile)["status"], "denied")
        precondition(ResearchInquiry.designator("DL256") && ResearchInquiry.designator("KL618")
                     && ResearchInquiry.designator("DL2222") && !ResearchInquiry.designator("DL")
                     && !ResearchInquiry.designator("dl256") && !ResearchInquiry.designator("DLX256"),
                     "Designator validation must accept only an airline code and flight number")
    }

    private static func check(_ value: Int, _ expected: Int) {
        precondition(value == expected, "expected \(expected); received \(value)")
    }

    private struct Request: Decodable {
        let id: UUID
        let research: ResearchInquiry?
    }
}
