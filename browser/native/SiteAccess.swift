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

    private static func token(_ value: String, _ max: Int, _ letters: String = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_") -> Bool {
        !value.isEmpty && value.count <= max && value.unicodeScalars.allSatisfy { letters.unicodeScalars.contains($0) }
    }

    private static func day(_ value: String) -> Bool {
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
            guard try account().isBound(site: airline.origin, nonce: enrollment.nonce) else { return "unbound" }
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
                case "observed":
                    guard request.claimed, request.operation == .match, message.count == 4,
                          nonce == request.enrollment.nonce, let fingerprint = message["fingerprint"] as? String else { return denied }
                    result = try account().check(site: airline.origin,
                        nonce: request.enrollment.nonce, fingerprint: fingerprint, enroll: false)
                case "opened", "failed", "control-visible", "auth-required", "ambiguous", "off-origin", "unavailable-control":
                    guard request.claimed, message.count == 3, nonce == request.enrollment.nonce else { return denied }
                    if action != "failed" {
                        if request.operation == .open && action != "opened" { return denied }
                        if request.operation != .open && action == "opened" { return denied }
                        if request.operation != .inspect && action == "control-visible" { return denied }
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
