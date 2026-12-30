import Foundation
import CryptoKit
import Security
import LocalAuthentication
import Darwin

// The caller holds search.lock and validates the site's current enrollment before
// every call. This file deliberately has no dependency on the transport or profile
// store. Only the extension can use its private key; the containing app can remove
// the binding without it. Fingerprints are ephemeral, never logged or persisted.
struct AccountMatch {
    private enum Failure: Error { case denied, storageUnavailable, keyUnavailable }

    private struct DeviceKey: Codable {
        let purpose: String
        let enclave: Data
        let peer: Data
    }

    private struct Binding: Codable {
        let purpose: String
        let site: String
        let nonce: UUID
        let verifier: Data
        let seal: Data
    }

    private enum Stored {
        case missing, invalid
        case binding(Binding)
    }

    private enum PrivateData {
        case missing, invalid
        case bytes(Data)
    }

    private static let purpose = "flights.account-match.v1"
    private static let keyFilename = "account-v1-device.key"
    private let directory: URL
    private let key: (Bool) throws -> SymmetricKey?

    init(directory: URL) {
        self.directory = directory
        self.key = { create in try Self.deviceKey(directory: directory, create: create) }
    }

    // Isolated synthetic tests supply an in-memory random key, never Keychain.
    init(directory: URL, testKey: SymmetricKey) {
        self.directory = directory
        self.key = { _ in testKey }
    }

    private func file(_ site: String) -> URL? {
        let name: String
        switch site {
        case "https://www.delta.com": name = "delta"
        case "https://www.virginatlantic.com": name = "virgin"
        default: return nil
        }
        return directory.appendingPathComponent("account-v1-\(name).binding")
    }

    // Only an enrolled site with this lineage may start a grant. The app process
    // has no enclave key by design, so the extension's claim authenticates it.
    func hasBinding(site: String, nonce: UUID) throws -> Bool {
        guard let url = file(site), case let .binding(binding) = try load(url),
              binding.purpose == Self.purpose, binding.site == site, binding.nonce == nonce,
              binding.verifier.count == 32, binding.seal.count == 32 else { return false }
        return true
    }

    // No account observation is authorized merely by possession of a nonce.
    // This pre-read guard authenticates the stored enrollment, not the page account.
    func isBound(site: String, nonce: UUID) throws -> Bool {
        guard let url = file(site), case let .binding(binding) = try load(url),
              binding.purpose == Self.purpose, binding.site == site, binding.nonce == nonce,
              let key = try key(false) else { return false }
        return authentic(binding, key: key)
    }

    func check(site: String, nonce: UUID, fingerprint: String, enroll: Bool) throws -> String {
        guard let url = file(site), let observed = Self.fingerprint(fingerprint) else { return "denied" }
        switch try load(url) {
        case .missing:
            guard enroll else { return "unbound" }
            guard let key = try key(true) else { return "denied" }
            let verifier = Data(HMAC<SHA256>.authenticationCode(
                for: Self.message("reference", site: site, nonce: nonce, value: observed), using: key))
            let seal = Data(HMAC<SHA256>.authenticationCode(
                for: Self.message("enrollment", site: site, nonce: nonce, value: verifier), using: key))
            try Self.save(JSONEncoder().encode(Binding(purpose: Self.purpose, site: site, nonce: nonce,
                                                       verifier: verifier, seal: seal)), to: url)
            return "bound"
        case .invalid:
            return "denied"
        case let .binding(binding):
            guard binding.purpose == Self.purpose, binding.site == site, binding.nonce == nonce,
                  let key = try key(false), authentic(binding, key: key) else { return "denied" }
            return HMAC<SHA256>.isValidAuthenticationCode(
                binding.verifier,
                authenticating: Self.message("reference", site: site, nonce: nonce, value: observed),
                using: key) ? "matched" : "mismatch"
        }
    }

    func remove(site: String) throws {
        guard let url = file(site) else { throw Failure.denied }
        // unlink does not follow a symlink and never touches the extension key.
        guard Darwin.unlink(url.path) == 0 || errno == ENOENT else { throw Failure.storageUnavailable }
        if !FileManager.default.fileExists(atPath: file("https://www.delta.com")!.path),
           !FileManager.default.fileExists(atPath: file("https://www.virginatlantic.com")!.path) {
            let keyFile = directory.appendingPathComponent(Self.keyFilename)
            guard Darwin.unlink(keyFile.path) == 0 || errno == ENOENT else { throw Failure.storageUnavailable }
        }
    }

    private static func fingerprint(_ text: String) -> Data? {
        guard text.utf8.count == 64 else { return nil }
        var result = Data(capacity: 32)
        var high: UInt8?
        for byte in text.utf8 {
            let nibble: UInt8
            switch byte {
            case 48...57: nibble = byte - 48
            case 65...70: nibble = byte - 55
            case 97...102: nibble = byte - 87
            default: return nil
            }
            if let first = high {
                result.append((first << 4) | nibble)
                high = nil
            } else {
                high = nibble
            }
        }
        return result
    }

    private static func message(_ kind: String, site: String, nonce: UUID, value: Data) -> Data {
        var data = Data("\(purpose)\u{0}\(kind)\u{0}\(site)\u{0}\(nonce.uuidString)\u{0}".utf8)
        data.append(value)
        return data
    }

    private func authentic(_ binding: Binding, key: SymmetricKey) -> Bool {
        guard binding.verifier.count == 32, binding.seal.count == 32 else { return false }
        return HMAC<SHA256>.isValidAuthenticationCode(
            binding.seal,
            authenticating: Self.message("enrollment", site: binding.site, nonce: binding.nonce,
                                         value: binding.verifier), using: key)
    }

    private func load(_ url: URL) throws -> Stored {
        switch try Self.read(url, maximum: 4096) {
        case .missing: return .missing
        case .invalid: return .invalid
        case let .bytes(data):
            guard let binding = try? JSONDecoder().decode(Binding.self, from: data) else { return .invalid }
            return .binding(binding)
        }
    }

    private static func read(_ url: URL, maximum: Int) throws -> PrivateData {
        let fd = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard fd >= 0 else {
            if errno == ENOENT { return .missing }
            throw Failure.storageUnavailable
        }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG,
              info.st_uid == getuid(), info.st_mode & 0o077 == 0,
              info.st_size > 0, info.st_size <= maximum else { return .invalid }
        let data: Data
        do { data = try handle.read(upToCount: maximum + 1) ?? Data() }
        catch { throw Failure.storageUnavailable }
        guard data.count == info.st_size, data.count <= maximum else { return .invalid }
        return .bytes(data)
    }

    private static func save(_ data: Data, to url: URL) throws {
        let temporary = url.deletingLastPathComponent().appendingPathComponent(".account-\(UUID().uuidString).tmp")
        let fd = Darwin.open(temporary.path, O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw Failure.storageUnavailable }
        defer { close(fd); Darwin.unlink(temporary.path) }
        try data.withUnsafeBytes { bytes in
            var offset = 0
            while offset < bytes.count {
                let count = Darwin.write(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
                if count < 0 && errno == EINTR { continue }
                guard count > 0 else { throw Failure.storageUnavailable }
                offset += count
            }
        }
        guard fsync(fd) == 0, Darwin.rename(temporary.path, url.path) == 0
            else { throw Failure.storageUnavailable }
    }

    // No Keychain API or extra access-group entitlement is used. CryptoKit's
    // opaque enclave representation is usable only on the originating device.
    // Security enforces when-unlocked, device-only private-key use; authentication
    // UI is disabled. Unsupported/locked hardware or invalid material fails closed.
    private static func deviceKey(directory: URL, create: Bool) throws -> SymmetricKey? {
        guard SecureEnclave.isAvailable, let identifier = Bundle.main.bundleIdentifier,
              let configuration = Bundle.main.object(forInfoDictionaryKey: "NSExtension") as? [String: Any],
              configuration["NSExtensionPointIdentifier"] as? String == "com.apple.Safari.web-extension"
              else { throw Failure.keyUnavailable }
        let context = LAContext()
        context.interactionNotAllowed = true
        let url = directory.appendingPathComponent(keyFilename)
        let enclave: SecureEnclave.P256.KeyAgreement.PrivateKey
        let peer: P256.KeyAgreement.PublicKey
        let created: DeviceKey?
        do {
            switch try read(url, maximum: 16384) {
            case .missing:
                guard create else { return nil }
                guard let access = SecAccessControlCreateWithFlags(
                    nil, kSecAttrAccessibleWhenUnlockedThisDeviceOnly, .privateKeyUsage, nil)
                    else { throw Failure.keyUnavailable }
                enclave = try SecureEnclave.P256.KeyAgreement.PrivateKey(
                    compactRepresentable: false, accessControl: access, authenticationContext: context)
                // The software peer's private half is ephemeral and never stored.
                // Only the device-bound enclave key can reproduce the agreement.
                peer = P256.KeyAgreement.PrivateKey().publicKey
                created = DeviceKey(purpose: purpose, enclave: enclave.dataRepresentation,
                                    peer: peer.x963Representation)
            case .invalid:
                throw Failure.keyUnavailable
            case let .bytes(data):
                let stored = try JSONDecoder().decode(DeviceKey.self, from: data)
                guard stored.purpose == purpose else { throw Failure.keyUnavailable }
                enclave = try SecureEnclave.P256.KeyAgreement.PrivateKey(
                    dataRepresentation: stored.enclave, authenticationContext: context)
                peer = try P256.KeyAgreement.PublicKey(x963Representation: stored.peer)
                created = nil
            }
            let secret = try enclave.sharedSecretFromKeyAgreement(with: peer)
            let key = secret.hkdfDerivedSymmetricKey(
                using: SHA256.self, salt: Data(purpose.utf8),
                sharedInfo: Data("\(purpose)\u{0}hmac\u{0}\(identifier)".utf8), outputByteCount: 32)
            if let created { try save(JSONEncoder().encode(created), to: url) }
            return key
        } catch {
            // Never expose cryptographic errors or opaque material in diagnostics.
            throw Failure.keyUnavailable
        }
    }
}
