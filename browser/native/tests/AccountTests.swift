import Foundation
import CryptoKit

// Compile only with AccountMatch.swift. Every account and key is synthetic;
// no test calls Keychain, the Secure Enclave, Safari or a real airline.
@main
struct AccountTests {
    private static let delta = "https://www.delta.com"
    private static let virgin = "https://www.virginatlantic.com"

    private static func expect(_ actual: @autoclosure () throws -> String, _ expected: String) throws {
        let value = try actual()
        precondition(value == expected, "Unexpected sanitized account status")
    }

    private static func require(_ actual: @autoclosure () throws -> Bool) throws {
        let value = try actual()
        precondition(value, "Account binding invariant failed")
    }

    private static func rejects(_ operation: () throws -> Void) {
        do { try operation() }
        catch { return }
        preconditionFailure("Expected account storage denial")
    }

    private static func fingerprint() -> String {
        SHA256.hash(data: Data(UUID().uuidString.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    private static func overwrite(_ data: Data, at url: URL) throws {
        try data.write(to: url)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
    }

    static func main() throws {
        let files = FileManager.default
        let directory = files.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try files.createDirectory(at: directory, withIntermediateDirectories: true,
                                  attributes: [.posixPermissions: 0o700])
        defer { try? files.removeItem(at: directory) }
        let key = SymmetricKey(size: .bits256)
        let helper = AccountMatch(directory: directory, testKey: key)
        let nonce = UUID()
        let observed = fingerprint()
        let changed = fingerprint()
        let deltaFile = directory.appendingPathComponent("account-v1-delta.binding")
        let virginFile = directory.appendingPathComponent("account-v1-virgin.binding")

        try expect(helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: false), "unbound")
        try require(!helper.isBound(site: delta, nonce: nonce))
        for site in ["https://delta.com", "http://www.delta.com", "https://www.delta.com/",
                     "https://www.delta.com:443", "https://www.delta.com.evil.invalid",
                     "https://www.virginatlantic.com/", "https://user@www.delta.com",
                     "HTTPS://www.delta.com", "https://www.virginatlantic.com?x=1", ""] {
            try expect(helper.check(site: site, nonce: nonce, fingerprint: observed, enroll: true), "denied")
            try require(!helper.isBound(site: site, nonce: nonce))
        }
        for invalid in ["", "not-a-fingerprint", String(repeating: "a", count: 63),
                        String(repeating: "a", count: 65), String(repeating: "g", count: 64),
                        " " + String(observed.dropFirst()), String(repeating: "é", count: 32)] {
            try expect(helper.check(site: delta, nonce: nonce, fingerprint: invalid, enroll: true), "denied")
        }
        try require(files.contentsOfDirectory(atPath: directory.path).isEmpty)
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true), "bound")
        try require(helper.isBound(site: delta, nonce: nonce))
        let saved = try Data(contentsOf: deltaFile)
        let permissions = try files.attributesOfItem(atPath: deltaFile.path)[.posixPermissions] as? NSNumber
        precondition(permissions?.intValue == 0o600)
        try require(saved.range(of: Data(observed.utf8)) == nil)
        try require(saved.range(of: Data(observed.uppercased().utf8)) == nil)
        try require(saved.range(of: key.withUnsafeBytes { Data($0) }) == nil)

        // A new helper models extension restart; only the enrollment survives.
        let restarted = AccountMatch(directory: directory, testKey: key)
        try expect(restarted.check(site: delta, nonce: nonce, fingerprint: observed, enroll: false), "matched")
        try expect(restarted.check(site: delta, nonce: nonce, fingerprint: observed.uppercased(), enroll: false), "matched")
        try expect(restarted.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true), "matched")

        // An unavailable or changed account never removes or silently replaces it.
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: "", enroll: false), "denied")
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: changed, enroll: false), "mismatch")
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: changed, enroll: true), "mismatch")
        try require(Data(contentsOf: deltaFile) == saved)
        let stale = UUID()
        try require(!helper.isBound(site: delta, nonce: stale))
        try expect(helper.check(site: delta, nonce: stale, fingerprint: observed, enroll: false), "denied")
        try expect(helper.check(site: delta, nonce: stale, fingerprint: changed, enroll: true), "denied")
        try require(Data(contentsOf: deltaFile) == saved)

        let wrongKey = AccountMatch(directory: directory, testKey: SymmetricKey(size: .bits256))
        try require(!wrongKey.isBound(site: delta, nonce: nonce))
        try expect(wrongKey.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true), "denied")
        try require(Data(contentsOf: deltaFile) == saved)

        // Even the same observation and nonce produce a distinct site-bound verifier.
        try expect(helper.check(site: virgin, nonce: nonce, fingerprint: observed, enroll: false), "unbound")
        try expect(helper.check(site: virgin, nonce: nonce, fingerprint: observed, enroll: true), "bound")
        try require(helper.isBound(site: virgin, nonce: nonce))
        let virginSaved = try Data(contentsOf: virginFile)
        let deltaJSON = try JSONSerialization.jsonObject(with: saved) as! [String: Any]
        let virginJSON = try JSONSerialization.jsonObject(with: virginSaved) as! [String: Any]
        precondition(deltaJSON["verifier"] as? String != virginJSON["verifier"] as? String)
        try overwrite(saved, at: virginFile)
        try require(!helper.isBound(site: virgin, nonce: nonce))
        try expect(helper.check(site: virgin, nonce: nonce, fingerprint: observed, enroll: true), "denied")
        var transplanted = deltaJSON
        transplanted["site"] = virgin
        try overwrite(JSONSerialization.data(withJSONObject: transplanted), at: virginFile)
        try require(!helper.isBound(site: virgin, nonce: nonce))
        try expect(helper.check(site: virgin, nonce: nonce, fingerprint: observed, enroll: true), "denied")
        try overwrite(virginSaved, at: virginFile)

        // The pre-read guard checks an authenticated seal, not just a nonce on disk.
        for (field, replacement) in [
            ("purpose", "unsupported"), ("nonce", stale.uuidString),
            ("verifier", Data(repeating: 0, count: 32).base64EncodedString()),
            ("seal", Data(repeating: 0, count: 32).base64EncodedString())
        ] {
            var modified = deltaJSON
            modified[field] = replacement
            try overwrite(JSONSerialization.data(withJSONObject: modified), at: deltaFile)
            let expectedNonce = field == "nonce" ? stale : nonce
            try require(!helper.isBound(site: delta, nonce: expectedNonce))
            try expect(helper.check(site: delta, nonce: expectedNonce, fingerprint: observed, enroll: true), "denied")
        }
        for invalid in [Data(), Data("{}".utf8), Data("not-json".utf8), Data(repeating: 32, count: 4097)] {
            try overwrite(invalid, at: deltaFile)
            try require(!helper.isBound(site: delta, nonce: nonce))
            try expect(helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true), "denied")
            try require(Data(contentsOf: deltaFile) == invalid)
        }
        try overwrite(saved, at: deltaFile)
        try files.setAttributes([.posixPermissions: 0o644], ofItemAtPath: deltaFile.path)
        try require(!helper.isBound(site: delta, nonce: nonce))
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true), "denied")
        try overwrite(saved, at: deltaFile)

        // The containing app removes records without obtaining or generating a key.
        let enrollment = directory.appendingPathComponent("search-v1-delta.enrollment")
        let sentinel = Data("synthetic-site-enrollment".utf8)
        try overwrite(sentinel, at: enrollment)
        let deviceFile = directory.appendingPathComponent("account-v1-device.key")
        let opaqueFixture = Data("synthetic-opaque-device-material".utf8)
        try overwrite(opaqueFixture, at: deviceFile)
        let containingApp = AccountMatch(directory: directory)
        try containingApp.remove(site: delta)
        try containingApp.remove(site: delta)
        try require(!helper.isBound(site: delta, nonce: nonce))
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: false), "unbound")
        try expect(helper.check(site: virgin, nonce: nonce, fingerprint: observed, enroll: false), "matched")
        try require(Data(contentsOf: enrollment) == sentinel)
        try require(Data(contentsOf: deviceFile) == opaqueFixture)
        rejects { try containingApp.remove(site: "https://www.delta.com/") }
        try require(Data(contentsOf: virginFile) == virginSaved)

        // A binding path must not read through a link; removal only unlinks it.
        let target = directory.appendingPathComponent("synthetic-link-target")
        try overwrite(saved, at: target)
        try files.createSymbolicLink(at: deltaFile, withDestinationURL: target)
        rejects { _ = try helper.isBound(site: delta, nonce: nonce) }
        rejects { _ = try helper.check(site: delta, nonce: nonce, fingerprint: observed, enroll: true) }
        try containingApp.remove(site: delta)
        try require(Data(contentsOf: target) == saved)
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: changed, enroll: true), "bound")
        try expect(helper.check(site: delta, nonce: nonce, fingerprint: changed, enroll: false), "matched")
        try containingApp.remove(site: delta)
        try containingApp.remove(site: virgin)
        try require(!files.fileExists(atPath: deviceFile.path))
        try require(!helper.isBound(site: virgin, nonce: nonce))
        print("Synthetic account enrollment, matching, unavailability, nonce, integrity and removal tests passed")
    }
}
