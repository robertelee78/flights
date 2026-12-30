import Foundation
import Darwin

enum Airline: String, Codable, CaseIterable {
    case delta, virgin

    var origin: String {
        switch self {
        case .delta: return "https://www.delta.com"
        case .virgin: return "https://www.virginatlantic.com"
        }
    }
}

// Site enrollment permits opening a search page. It is not proof of an account,
// and is never sufficient for reading traveler details, balances or fares.
// SFExtensionProfileKey is absent when Safari has no configured profile.
// Each Safari extension instance still has a distinct UUID and local storage.
struct BrowserProfile: Codable, Equatable {
    let instance: UUID
    let system: UUID?
}

private struct Enrollment: Codable, Equatable {
    let profile: BrowserProfile
    let nonce: UUID
}

enum ResearchKind: String, Codable {
    case awards, terms
}

// One exact, bounded read-only inquiry. It is derived from a traveler request;
// page text and approval flags are never inputs.
struct ResearchInquiry: Codable, Equatable {
    let run: String
    let revision: Int
    let market: String
    let kind: ResearchKind
    let program: String
    let origin: String
    let destination: String
    let outbound: String
    let returnDate: String
    let cabin: String
    let adults: Int
    let children: [Int]

    static func token(_ value: String, _ max: Int, _ letters: String = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_") -> Bool {
        !value.isEmpty && value.count <= max && value.unicodeScalars.allSatisfy { letters.unicodeScalars.contains($0) }
    }

    // Two uppercase alphanumerics (at least one letter), 1-4 digits and an optional suffix.
    static func designator(_ value: String) -> Bool {
        let chars = Array(value)
        guard (3...8).contains(chars.count), value == value.uppercased() else { return false }
        let prefix = chars.prefix(2)
        guard prefix.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber) }),
              prefix.contains(where: { $0.isLetter }) else { return false }
        var end = chars.count
        if let last = chars.last, last.isLetter { end -= 1 }
        let rest = chars[2..<end]
        return (1...4).contains(rest.count) && rest.allSatisfy { $0.isASCII && $0.isNumber }
    }

    static func day(_ value: String) -> Bool {
        guard value.count == 10, value.unicodeScalars.enumerated().allSatisfy({ index, scalar in
            index == 4 || index == 7 ? scalar == "-" : CharacterSet.decimalDigits.contains(scalar)
        }) else { return false }
        let parts = value.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3, (1...12).contains(parts[1]), (1...31).contains(parts[2]) else { return false }
        return parts[0] >= 2020 && parts[0] <= 2100
    }

    var valid: Bool {
        guard Self.token(run, 64), (0...1_000_000).contains(revision),
              Self.token(market, 2, "ABCDEFGHIJKLMNOPQRSTUVWXYZ"), market.count == 2,
              Self.token(program, 40, "abcdefghijklmnopqrstuvwxyz0123456789-"),
              (1...9).contains(adults), children.count <= 8 - adults + 1,
              children.allSatisfy({ (2...17).contains($0) }) else { return false }
        switch kind {
        case .awards:
            guard ["economy", "premium", "business", "first"].contains(cabin) else { return false }
            return Self.token(origin, 3, "ABCDEFGHIJKLMNOPQRSTUVWXYZ") && origin.count == 3
                && Self.token(destination, 3, "ABCDEFGHIJKLMNOPQRSTUVWXYZ") && destination.count == 3
                && origin != destination && Self.day(outbound)
                && (returnDate.isEmpty || (Self.day(returnDate) && returnDate > outbound))
        case .terms:
            return origin.isEmpty && destination.isEmpty && outbound.isEmpty && returnDate.isEmpty
                && cabin.isEmpty && children.isEmpty
        }
    }
}

// One flight leg as displayed in a bounded, read-only research result. Every
// field is a normalized token or a clock; no page text leaves the page.
struct ResearchOfferLeg: Codable, Equatable {
    let date: String
    let operating: String
    let marketed: String
    let cabin: String
    let brand: String
    let departure: String
    let arrival: String
    let arrival_date: String
    let stops: Int

    private static func clock(_ value: String) -> Bool {
        guard value.count == 5, value[value.index(value.startIndex, offsetBy: 2)] == ":" else { return false }
        let digits = value.filter { $0 != ":" }
        guard digits.count == 4, digits.allSatisfy({ $0.isASCII && $0.isNumber }),
              let hour = Int(value.prefix(2)), let minute = Int(value.suffix(2)) else { return false }
        return (0...23).contains(hour) && (0...59).contains(minute)
    }

    var valid: Bool {
        ResearchInquiry.day(date) && ResearchInquiry.day(arrival_date) && arrival_date >= date
            && Self.clock(departure) && Self.clock(arrival)
            && ResearchInquiry.designator(operating)
            && (marketed.isEmpty || ResearchInquiry.designator(marketed))
            && ["economy", "premium", "business", "first"].contains(cabin)
            && ResearchInquiry.token(brand, 40, "abcdefghijklmnopqrstuvwxyz0123456789-")
            && (0...3).contains(stops)
    }
}

// One whole-party offer as observed, with its own gaps retained explicitly.
struct ResearchOffer: Codable, Equatable {
    let id: String
    let points: Int
    let displayed_points: Int
    let currency: String
    let taxes_minor: Int
    let legs: [ResearchOfferLeg]
    let gaps: [String]

    var valid: Bool {
        ResearchInquiry.token(id, 40)
            && (0...1_000_000_000).contains(points) && (0...1_000_000_000).contains(displayed_points)
            && ResearchInquiry.token(currency, 3, "ABCDEFGHIJKLMNOPQRSTUVWXYZ") && currency.count == 3
            && (0...1_000_000_000).contains(taxes_minor)
            && (1...6).contains(legs.count) && legs.allSatisfy(\.valid)
            && gaps.count <= 8
            && gaps.allSatisfy { ResearchInquiry.token($0, 40, "abcdefghijklmnopqrstuvwxyz0123456789-") }
    }
}

// The bounded capture an extension may return for one claimed research grant.
struct ResearchCapture: Codable, Equatable {
    let offers: [ResearchOffer]
    let gaps: [String]

    var valid: Bool {
        offers.count <= 30 && offers.allSatisfy(\.valid) && Set(offers.map(\.id)).count == offers.count
            && gaps.count <= 12
            && gaps.allSatisfy { ResearchInquiry.token($0, 40, "abcdefghijklmnopqrstuvwxyz0123456789-") }
    }
}

// Scoped private evidence: the exact inquiry plus what was observed and when.
struct ResearchRecord: Codable, Equatable {
    let site: String
    let kind: ResearchKind
    let program: String
    let run: String
    let revision: Int
    let market: String
    let origin: String
    let destination: String
    let outbound: String
    let return_date: String
    let cabin: String
    let adults: Int
    let children: [Int]
    let observed_at: Int
    let offers: [ResearchOffer]
    let gaps: [String]
}

enum SiteOperation: String, Codable {
    case status, open, inspect, match, research
}

private struct SiteRequest: Codable {
    let id: UUID
    let build: String
    let airline: Airline
    let enrollment: Enrollment
    let operation: SiteOperation
    let deadline: Date
    var claimed = false
    var accountMatched = false
    var research: ResearchInquiry? = nil
}

struct SiteAccess {
    let bridge: Bridge
    var now: () -> Date = Date.init
    var accounts: AccountMatch? = nil

    private func account() -> AccountMatch {
        accounts ?? AccountMatch(directory: bridge.directory)
    }

    private func path(_ site: Airline, _ suffix: String) -> URL {
        bridge.directory.appendingPathComponent("search-v1-\(site.rawValue).\(suffix)")
    }

    private func locked<T>(_ work: () throws -> T) throws -> T {
        let file = bridge.directory.appendingPathComponent("search.lock")
        let fd = Darwin.open(file.path, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw CocoaError(.fileWriteUnknown) }
        defer { close(fd) }
        guard flock(fd, LOCK_EX) == 0 else { throw CocoaError(.fileWriteUnknown) }
        return try work()
    }

    private func read<T: Decodable>(_ type: T.Type, _ url: URL) throws -> T? {
        guard FileManager.default.fileExists(atPath: url.path) else { return nil }
        return try JSONDecoder().decode(type, from: Data(contentsOf: url))
    }

    private func remove(_ url: URL) throws {
        if FileManager.default.fileExists(atPath: url.path) { try FileManager.default.removeItem(at: url) }
    }

    private func retire(_ nonce: UUID, for airline: Airline) throws {
        let url = path(airline, "retired")
        var retired = try read(Set<UUID>.self, url) ?? []
        if retired.insert(nonce).inserted {
            try JSONEncoder().encode(retired).write(to: url, options: .atomic)
        }
    }

    private func revoke(_ airline: Airline) throws {
        if let current = try read(Enrollment.self, path(airline, "enrollment")) {
            try retire(current.nonce, for: airline)
        }
        try remove(path(airline, "enrollment"))
        try remove(path(airline, "request"))
        try account().remove(site: airline.origin)
    }

    func revokeAll() throws {
        try locked { for site in Airline.allCases { try revoke(site) } }
    }

    func preference(_ message: [String: Any], profile: BrowserProfile?) throws -> String {
        guard message.count == 3, let profile, let action = message["action"] as? String,
              let site = Airline.allCases.first(where: { $0.origin == message["site"] as? String }),
              let raw = message["nonce"] as? String, let nonce = UUID(uuidString: raw) else { return "denied" }
        return try locked {
            let file = path(site, "enrollment")
            let current = try read(Enrollment.self, file)
            let requested = Enrollment(profile: profile, nonce: nonce)
            switch action {
            case "enroll":
                guard try read(Set<UUID>.self, path(site, "retired"))?.contains(nonce) != true else { return "denied" }
                if current != requested {
                    // A fresh user gesture may re-enroll a replaced extension instance,
                    // but an existing nonce is never transferred across profiles.
                    if let current, current.nonce == nonce { return "denied" }
                    try revoke(site)
                    try JSONEncoder().encode(requested).write(to: file, options: .atomic)
                }
                return "enrolled"
            case "revoke":
                // A newer extension instance can still hold this enrollment's nonce;
                // only the lineage that knows it may clear a changed-profile binding.
                if let current, current.nonce != nonce { try retire(nonce, for: site) }
                else { try revoke(site) }
                return "revoked"
            case "status" where current == requested: return "enrolled"
            default: return "denied"
            }
        }
    }

    func remember(_ message: [String: Any], profile: BrowserProfile?) throws -> String {
        guard message.count == 4, message["action"] as? String == "remember", let profile,
              let site = Airline.allCases.first(where: { $0.origin == message["site"] as? String }),
              let raw = message["nonce"] as? String, let nonce = UUID(uuidString: raw),
              let fingerprint = message["fingerprint"] as? String else { return "denied" }
        return try locked {
            guard try read(Enrollment.self, path(site, "enrollment")) == Enrollment(profile: profile, nonce: nonce)
                else { return "denied" }
            if let active = try read(SiteRequest.self, path(site, "request")), active.deadline > now() { return "busy" }
            return try account().check(site: site.origin, nonce: nonce,
                                                                     fingerprint: fingerprint, enroll: true)
        }
    }

    func begin(_ id: UUID, airline: Airline, operation: SiteOperation) throws -> String {
        try locked {
            guard let enrollment = try read(Enrollment.self, path(airline, "enrollment")) else { return "not-enrolled" }
            let url = path(airline, "request")
            if let active = try read(SiteRequest.self, url), active.deadline > now() { return "busy" }
            let request = SiteRequest(id: id, build: bridge.build, airline: airline, enrollment: enrollment,
                                      operation: operation, deadline: now().addingTimeInterval(operation == .match || operation == .inspect ? 35 : 10))
            try JSONEncoder().encode(request).write(to: url, options: .atomic)
            return "pending"
        }
    }

    // A research grant is a single-operation, short-lived authorization derived
    // from a validated traveler inquiry. It requires the current enrollment and
    // its local account binding; revocation, expiry or a new inquiry replaces it.
    // It never authorizes preparation, a second inquiry or background work.
    func beginResearch(_ id: UUID, airline: Airline, inquiry: ResearchInquiry) throws -> String {
        guard inquiry.valid else { return "denied" }
        return try locked {
            guard let enrollment = try read(Enrollment.self, path(airline, "enrollment")) else { return "not-enrolled" }
            let url = path(airline, "request")
            if let active = try read(SiteRequest.self, url), active.deadline > now() { return "busy" }
            guard try account().hasBinding(site: airline.origin, nonce: enrollment.nonce) else { return "unbound" }
            let request = SiteRequest(id: id, build: bridge.build, airline: airline, enrollment: enrollment,
                                      operation: .research, deadline: now().addingTimeInterval(120), research: inquiry)
            try JSONEncoder().encode(request).write(to: url, options: .atomic)
            return "pending"
        }
    }

    func cancel(_ id: UUID, airline: Airline) throws {
        try locked {
            let url = path(airline, "request")
            if try read(SiteRequest.self, url)?.id == id { try remove(url) }
        }
    }

    func route(_ message: [String: Any], profile: BrowserProfile?) throws -> [String: String] {
        let denied = ["status": "denied"]
        guard let profile, let raw = message["id"] as? String, let id = UUID(uuidString: raw),
              let action = message["action"] as? String else { return denied }
        return try locked {
            for airline in Airline.allCases {
                let url = path(airline, "request")
                guard var request = try read(SiteRequest.self, url), request.id == id,
                      request.airline == airline, request.enrollment.profile == profile,
                      request.build == bridge.build, request.deadline > now(),
                      try read(Enrollment.self, path(airline, "enrollment")) == request.enrollment else { continue }
                if action == "resolve", !request.claimed, message.count == 2 {
                    return ["status": "check-permission", "site": airline.origin]
                }
                let nonce = (message["nonce"] as? String).flatMap(UUID.init(uuidString:))
                let result: String
                switch action {
                case "unavailable" where !request.claimed && message.count == 2:
                    result = "permission-missing"
                case "claim" where !request.claimed && message.count == 3 && nonce == request.enrollment.nonce:
                    if request.operation == .status {
                        result = "enrolled"
                    } else if request.operation == .match,
                              try !account().isBound(site: airline.origin, nonce: request.enrollment.nonce) {
                        result = "unbound"
                    } else if request.operation == .research,
                              try !account().isBound(site: airline.origin, nonce: request.enrollment.nonce) {
                        result = "unbound"
                    } else {
                        request.claimed = true
                        try JSONEncoder().encode(request).write(to: url, options: .atomic)
                        if request.operation == .research, let inquiry = request.research,
                           let data = try? JSONEncoder().encode(inquiry),
                           let encoded = String(data: data, encoding: .utf8) {
                            return ["status": "research", "site": airline.origin, "inquiry": encoded]
                        }
                        return ["status": request.operation.rawValue, "site": airline.origin]
                    }
                case "research-account" where request.claimed && request.operation == .research
                        && message.count == 4 && nonce == request.enrollment.nonce:
                    guard let fingerprint = message["fingerprint"] as? String else { return denied }
                    let check = try account().check(site: airline.origin,
                        nonce: request.enrollment.nonce, fingerprint: fingerprint, enroll: false)
                    // A matching account keeps the single claimed grant open for its one read.
                    if check == "matched" {
                        request.accountMatched = true
                        try JSONEncoder().encode(request).write(to: url, options: .atomic)
                        return ["status": "matched"]
                    }
                    result = check
                case "researched" where request.claimed && request.operation == .research
                        && message.count == 5 && nonce == request.enrollment.nonce:
                    // Any result reply from this enrollment exhausts the single claimed grant:
                    // an unmatched account, a substituted scope or malformed evidence ends it.
                    try remove(url)
                    guard request.accountMatched else { return denied }
                    guard let inquiryText = message["inquiry"] as? String,
                          let evidenceText = message["evidence"] as? String,
                          inquiryText.utf8.count <= 4096, evidenceText.utf8.count <= 65536,
                          let echoed = try? JSONDecoder().decode(ResearchInquiry.self, from: Data(inquiryText.utf8)),
                          let inquiry = request.research, echoed == inquiry,
                          let capture = try? JSONDecoder().decode(ResearchCapture.self, from: Data(evidenceText.utf8)),
                          capture.valid else { return denied }
                    let record = ResearchRecord(site: airline.origin, kind: inquiry.kind, program: inquiry.program,
                        run: inquiry.run, revision: inquiry.revision, market: inquiry.market,
                        origin: inquiry.origin, destination: inquiry.destination, outbound: inquiry.outbound,
                        return_date: inquiry.returnDate, cabin: inquiry.cabin, adults: inquiry.adults,
                        children: inquiry.children, observed_at: Int(now().timeIntervalSince1970),
                        offers: capture.offers, gaps: capture.gaps)
                    guard let encoded = try? JSONEncoder().encode(record),
                          let json = String(data: encoded, encoding: .utf8) else { return denied }
                    try remove(url)
                    try Data(json.utf8).write(to: bridge.file(id, "result"), options: .atomic)
                    let response = bridge.acknowledge(["action": "bridge-check", "id": id.uuidString], siteRequest: true)
                    return ["status": response]
                case "observed":
                    guard request.claimed, request.operation == .match, message.count == 4,
                          nonce == request.enrollment.nonce, let fingerprint = message["fingerprint"] as? String else { return denied }
                    result = try account().check(site: airline.origin,
                        nonce: request.enrollment.nonce, fingerprint: fingerprint, enroll: false)
                case "opened", "failed", "control-visible", "auth-required", "ambiguous", "off-origin", "unavailable-control", "unsupported":
                    guard request.claimed, message.count == 3, nonce == request.enrollment.nonce else { return denied }
                    if action != "failed" {
                        if request.operation == .open && action != "opened" { return denied }
                        if request.operation != .open && action == "opened" { return denied }
                        if request.operation != .inspect && action == "control-visible" { return denied }
                        if request.operation != .research && action == "unsupported" { return denied }
                    }
                    result = action
                default: return denied
                }
                try remove(url)
                try Data(result.utf8).write(to: bridge.file(id, "result"), options: .atomic)
                let response = bridge.acknowledge(["action": "bridge-check", "id": id.uuidString], siteRequest: true)
                return ["status": response]
            }
            return denied
        }
    }
}
