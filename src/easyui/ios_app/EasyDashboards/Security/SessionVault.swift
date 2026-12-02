import Foundation
import LocalAuthentication
import Security

/// The Keychain calls the vault makes, so tests can run it against a fake keychain.
protocol KeychainBackend {
    func add(_ attributes: [String: Any]) -> OSStatus
    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?)
    func delete(_ query: [String: Any]) -> OSStatus
}

struct SystemKeychain: KeychainBackend {
    func add(_ attributes: [String: Any]) -> OSStatus {
        SecItemAdd(attributes as CFDictionary, nil)
    }

    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        return (status, result)
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        SecItemDelete(query as CFDictionary)
    }
}

/// The app's sign-in, one per origin: the server's `Set-Cookie` line as it was received.
///
/// Stored as a Keychain generic password behind the current Face ID (`biometryCurrentSet`: enrolling a
/// new face ends it), or behind the passcode when no biometrics are enrolled; only while a passcode is
/// set, on this device only (never in a backup, never moved to a new phone). Deleted on sign-out, on a
/// 401 from the server, and when its project is no longer in `Projects.json`.
struct SessionVault {
    static let service = "easyui.dashboards.session"
    static let maxLine = 4096

    enum Policy: Equatable, Sendable {
        case biometryCurrentSet
        case userPresence
    }

    enum Failure: Error, Equatable {
        case notSaved(OSStatus)
        case notUnlocked
        case tooLong
    }

    let keychain: KeychainBackend
    let biometricsEnrolled: () -> Bool

    init(keychain: KeychainBackend = SystemKeychain(),
         biometricsEnrolled: @escaping () -> Bool = SessionVault.deviceHasBiometrics) {
        self.keychain = keychain
        self.biometricsEnrolled = biometricsEnrolled
    }

    static func deviceHasBiometrics() -> Bool {
        LAContext().canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil)
    }

    var policy: Policy {
        biometricsEnrolled() ? .biometryCurrentSet : .userPresence
    }

    static func accessControl(_ policy: Policy) -> SecAccessControl? {
        let flags: SecAccessControlCreateFlags = policy == .biometryCurrentSet ? .biometryCurrentSet : .userPresence
        return SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, flags, nil)
    }

    static func account(_ origin: URL) -> String {
        origin.absoluteString
    }

    private func base(_ origin: URL?) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: SessionVault.service,
            kSecAttrSynchronizable as String: kCFBooleanFalse as Any,
        ]
        if let origin { query[kSecAttrAccount as String] = SessionVault.account(origin) }
        return query
    }

    /// A context that never shows a prompt: for questions about what is stored, not its secret.
    private static func silentContext() -> LAContext {
        let context = LAContext()
        context.interactionNotAllowed = true
        return context
    }

    func save(_ setCookieLine: String, for origin: URL) throws {
        let data = Data(setCookieLine.utf8)
        guard data.count <= SessionVault.maxLine else { throw Failure.tooLong }
        guard let access = SessionVault.accessControl(policy) else { throw Failure.notSaved(errSecParam) }
        delete(for: origin)
        var attributes = base(origin)
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessControl as String] = access
        let status = keychain.add(attributes)
        guard status == errSecSuccess else { throw Failure.notSaved(status) }
    }

    /// The saved line, or nil when there is none. `context` is the one Face ID just unlocked, so reading
    /// asks for nothing more; without it the system asks.
    func load(for origin: URL, context: LAContext?) throws -> String? {
        var query = base(origin)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        if let context { query[kSecUseAuthenticationContext as String] = context }
        let (status, result) = keychain.copyMatching(query)
        switch status {
        case errSecSuccess:
            guard let data = result as? Data else { return nil }
            return String(data: data, encoding: .utf8)
        case errSecItemNotFound:
            return nil
        default:
            throw Failure.notUnlocked
        }
    }

    func delete(for origin: URL) {
        _ = keychain.delete(base(origin))
    }

    /// The origins that have a saved sign-in (read without unlocking: names only, never the secret).
    func origins() -> [String] {
        var query = base(nil)
        query[kSecReturnAttributes as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitAll
        query[kSecUseAuthenticationContext as String] = SessionVault.silentContext()
        let (status, result) = keychain.copyMatching(query)
        guard status == errSecSuccess, let items = result as? [[String: Any]] else { return [] }
        return items.compactMap { $0[kSecAttrAccount as String] as? String }
    }

    var isEmpty: Bool {
        origins().isEmpty
    }

    /// Deletes every saved sign-in whose project is no longer in the list.
    func keepOnly(_ origins: Set<URL>) {
        let keep = Set(origins.map(SessionVault.account))
        for account in self.origins() where !keep.contains(account) {
            var query = base(nil)
            query[kSecAttrAccount as String] = account
            _ = keychain.delete(query)
        }
    }
}

/// The `Set-Cookie` line turned into cookies by Foundation, so `HttpOnly`, `Secure`, `SameSite` and the
/// `__Host-` rules are exactly the server's. The app never builds a cookie by hand.
enum SessionCookie {
    static func cookies(from setCookieLine: String, origin: URL) -> [HTTPCookie] {
        HTTPCookie.cookies(withResponseHeaderFields: ["Set-Cookie": setCookieLine], for: origin)
    }

    /// True when the line makes at least one cookie for this origin and every cookie is HttpOnly and
    /// Secure.
    static func isUsable(_ setCookieLine: String, origin: URL) -> Bool {
        let made = cookies(from: setCookieLine, origin: origin)
        return !made.isEmpty && made.allSatisfy { $0.isHTTPOnly && $0.isSecure }
    }

    /// The request header that carries the cookies, for the app's own requests (the probe).
    static func requestHeader(from setCookieLine: String, origin: URL) -> [String: String] {
        HTTPCookie.requestHeaderFields(with: cookies(from: setCookieLine, origin: origin))
    }
}
