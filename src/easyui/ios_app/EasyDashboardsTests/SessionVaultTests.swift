import LocalAuthentication
import Security
import XCTest
@testable import EasyDashboards

/// A keychain in memory that records what the vault asked of it.
final class FakeKeychain: KeychainBackend {
    var items: [String: [String: Any]] = [:]
    var added: [[String: Any]] = []
    var queries: [[String: Any]] = []
    var readStatus: OSStatus = errSecSuccess

    func add(_ attributes: [String: Any]) -> OSStatus {
        added.append(attributes)
        let account = attributes[kSecAttrAccount as String] as! String
        if items[account] != nil { return errSecDuplicateItem }
        items[account] = attributes
        return errSecSuccess
    }

    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        queries.append(query)
        if let account = query[kSecAttrAccount as String] as? String {
            guard let item = items[account] else { return (errSecItemNotFound, nil) }
            guard readStatus == errSecSuccess else { return (readStatus, nil) }
            return (errSecSuccess, item[kSecValueData as String] as AnyObject)
        }
        guard !items.isEmpty else { return (errSecItemNotFound, nil) }
        let attributes = items.keys.sorted().map { [kSecAttrAccount as String: $0] as [String: Any] }
        return (errSecSuccess, attributes as AnyObject)
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        if let account = query[kSecAttrAccount as String] as? String {
            return items.removeValue(forKey: account) == nil ? errSecItemNotFound : errSecSuccess
        }
        items.removeAll()
        return errSecSuccess
    }
}

final class SessionVaultTests: XCTestCase {
    let one = URL(string: "https://one.example.ts.net")!
    let two = URL(string: "https://two.example.ts.net")!
    let line = "__Host-easyui-demo=s3cr3t; Path=/; Max-Age=2592000; HttpOnly; Secure; SameSite=Strict"

    func testSavedBehindCurrentFaceIDOnThisDeviceOnly() throws {
        let keychain = FakeKeychain()
        let vault = SessionVault(keychain: keychain, biometricsEnrolled: { true })
        XCTAssertEqual(vault.policy, .biometryCurrentSet)
        try vault.save(line, for: one)
        let saved = try XCTUnwrap(keychain.added.last)
        XCTAssertEqual(saved[kSecClass as String] as! CFString, kSecClassGenericPassword)
        XCTAssertEqual(saved[kSecAttrService as String] as? String, SessionVault.service)
        XCTAssertEqual(saved[kSecAttrAccount as String] as? String, "https://one.example.ts.net")
        XCTAssertNotNil(saved[kSecAttrAccessControl as String])
        XCTAssertNil(saved[kSecAttrAccessible as String])
        XCTAssertEqual(saved[kSecAttrSynchronizable as String] as? Bool, false)
        XCTAssertEqual(saved[kSecValueData as String] as? Data, Data(line.utf8))
    }

    func testPasscodeWhenNoBiometricsAreEnrolled() {
        let vault = SessionVault(keychain: FakeKeychain(), biometricsEnrolled: { false })
        XCTAssertEqual(vault.policy, .userPresence)
        XCTAssertNotNil(SessionVault.accessControl(.userPresence))
        XCTAssertNotNil(SessionVault.accessControl(.biometryCurrentSet))
    }

    func testLoadSaveReplaceDelete() throws {
        let keychain = FakeKeychain()
        let vault = SessionVault(keychain: keychain, biometricsEnrolled: { true })
        XCTAssertNil(try vault.load(for: one, context: nil))
        try vault.save(line, for: one)
        try vault.save(line + "; x", for: one)
        XCTAssertEqual(try vault.load(for: one, context: nil), line + "; x")
        vault.delete(for: one)
        XCTAssertNil(try vault.load(for: one, context: nil))
    }

    func testReadingUsesTheUnlockedContext() throws {
        let keychain = FakeKeychain()
        let vault = SessionVault(keychain: keychain, biometricsEnrolled: { true })
        try vault.save(line, for: one)
        let context = LAContext()
        _ = try vault.load(for: one, context: context)
        XCTAssertTrue(keychain.queries.last?[kSecUseAuthenticationContext as String] as? LAContext === context)
    }

    func testRefusedUnlockIsAnError() throws {
        let keychain = FakeKeychain()
        let vault = SessionVault(keychain: keychain, biometricsEnrolled: { true })
        try vault.save(line, for: one)
        keychain.readStatus = errSecUserCanceled
        XCTAssertThrowsError(try vault.load(for: one, context: nil)) {
            XCTAssertEqual($0 as? SessionVault.Failure, .notUnlocked)
        }
    }

    func testProjectsNoLongerListedLoseTheirSignIn() throws {
        let keychain = FakeKeychain()
        let vault = SessionVault(keychain: keychain, biometricsEnrolled: { true })
        try vault.save(line, for: one)
        try vault.save(line, for: two)
        XCTAssertEqual(Set(vault.origins()), ["https://one.example.ts.net", "https://two.example.ts.net"])
        vault.keepOnly([two])
        XCTAssertEqual(vault.origins(), ["https://two.example.ts.net"])
        XCTAssertFalse(vault.isEmpty)
        vault.keepOnly([])
        XCTAssertTrue(vault.isEmpty)
    }

    func testOverlongLinesAreRefused() {
        let vault = SessionVault(keychain: FakeKeychain(), biometricsEnrolled: { true })
        XCTAssertThrowsError(try vault.save(String(repeating: "x", count: SessionVault.maxLine + 1), for: one))
    }

    func testCookieFromTheRecordedSetCookieLineKeepsHttpOnlyAndSecure() throws {
        let cookies = SessionCookie.cookies(from: line, origin: one)
        let cookie = try XCTUnwrap(cookies.first)
        XCTAssertEqual(cookies.count, 1)
        XCTAssertEqual(cookie.name, "__Host-easyui-demo")
        XCTAssertEqual(cookie.value, "s3cr3t")
        XCTAssertTrue(cookie.isHTTPOnly)
        XCTAssertTrue(cookie.isSecure)
        XCTAssertEqual(cookie.sameSitePolicy, .sameSiteStrict)
        XCTAssertTrue(SessionCookie.isUsable(line, origin: one))
        XCTAssertEqual(SessionCookie.requestHeader(from: line, origin: one)["Cookie"], "__Host-easyui-demo=s3cr3t")
    }
}
