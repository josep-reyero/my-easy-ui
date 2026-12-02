import CryptoKit
import Foundation
import Security

enum Base64URL {
    static func encode(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    static func isToken(_ text: String, length: ClosedRange<Int>) -> Bool {
        let allowed = Set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        return length.contains(text.count) && text.allSatisfy { allowed.contains($0) }
    }
}

/// PKCE with S256 (RFC 7636): a fresh verifier per sign-in, and the challenge sent in the link.
struct PKCE: Equatable, Sendable {
    let verifier: String
    let challenge: String

    init(verifier: String) {
        self.verifier = verifier
        self.challenge = PKCE.challenge(for: verifier)
    }

    static func challenge(for verifier: String) -> String {
        Base64URL.encode(Data(SHA256.hash(data: Data(verifier.utf8))))
    }

    static func make() -> PKCE {
        PKCE(verifier: Base64URL.encode(randomBytes(32)))
    }
}

func randomBytes(_ count: Int) -> Data {
    var bytes = [UInt8](repeating: 0, count: count)
    let status = SecRandomCopyBytes(kSecRandomDefault, count, &bytes)
    precondition(status == errSecSuccess, "no random bytes")
    return Data(bytes)
}

/// What the server answers to a token request, without the secret's place in it: the secret is only in
/// the `Set-Cookie` line, which goes straight into the vault.
struct TokenAnswer: Equatable, Sendable {
    let setCookieLine: String
    let maxAge: Int?
    let title: String?
}

enum SignInError: Error, Equatable, Sendable {
    case cancelled
    case badCallback
    case stateMismatch
    case badCode
    case badVerifier
    case signInAgain
    case noCookie
    case server(Int, String?)
    case unreachable

    /// The words shown to the owner.
    var message: String {
        switch self {
        case .cancelled:
            return "Signing in was cancelled."
        case .badCallback, .stateMismatch:
            return "The sign-in did not finish. Try again."
        case .badCode, .badVerifier, .signInAgain, .noCookie:
            return "Sign in again."
        case .server:
            return "The dashboard server did not accept the sign-in. Try again in a moment."
        case .unreachable:
            return "The dashboard server could not be reached. Check that Tailscale is on, then try again."
        }
    }
}

/// Signing the app in (OAuth 2.0 for native apps, RFC 8252, with PKCE):
///
/// 1. `start(origin:)` makes the verifier, the challenge and the state, and the link
///    `<origin>/app-sign-in?challenge=..&state=..&client=ios`, opened in an ephemeral
///    `ASWebAuthenticationSession` whose callback scheme is `easyui-shell` (no scheme is registered by the
///    app, so only that sheet can hand the answer back).
/// 2. `code(fromCallback:expected:)` accepts only `easyui-shell://signed-in?code=..&state=..` with the
///    state this sign-in made.
/// 3. `exchange(...)` sends `POST <origin>/api/app/token` with `Origin`, JSON `{code, verifier}`, through a
///    session that keeps no cookies and no cache, and returns the `Set-Cookie` line as received.
enum AppSignIn {
    static let callbackScheme = "easyui-shell"
    static let callbackHost = "signed-in"
    static let signInHost = "sign-in"
    static let client = "ios"
    static let tokenPath = "/api/app/token"
    static let timeout: TimeInterval = 15
    static let maxAnswer = 64 * 1024

    struct Request: Equatable, Sendable {
        let origin: URL
        let pkce: PKCE
        let state: String

        var url: URL {
            var parts = URLComponents()
            parts.scheme = "https"
            parts.host = origin.host
            parts.path = "/app-sign-in"
            parts.queryItems = [
                URLQueryItem(name: "challenge", value: pkce.challenge),
                URLQueryItem(name: "state", value: state),
                URLQueryItem(name: "client", value: AppSignIn.client),
            ]
            return parts.url!
        }
    }

    static func start(origin: URL) -> Request {
        Request(origin: origin, pkce: PKCE.make(), state: Base64URL.encode(randomBytes(16)))
    }

    /// The one-time code from the sheet's callback, or why the callback is refused.
    static func code(fromCallback url: URL, expected state: String) throws -> String {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme?.lowercased() == callbackScheme,
              parts.host?.lowercased() == callbackHost,
              parts.percentEncodedPath.isEmpty || parts.percentEncodedPath == "/",
              parts.percentEncodedUser == nil, parts.port == nil, parts.fragment == nil,
              let items = parts.queryItems, items.count == 2 else {
            throw SignInError.badCallback
        }
        let codes = items.filter { $0.name == "code" }
        let states = items.filter { $0.name == "state" }
        guard codes.count == 1, states.count == 1,
              let code = codes[0].value, Base64URL.isToken(code, length: 43...43),
              let received = states[0].value else {
            throw SignInError.badCallback
        }
        guard received == state else { throw SignInError.stateMismatch }
        return code
    }

    /// A URLSession that stores the secret nowhere: no cookie storage, no cache.
    static func configuration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.httpCookieAcceptPolicy = .never
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = timeout
        return config
    }

    static func tokenRequest(origin: URL, code: String, verifier: String) -> URLRequest {
        var request = URLRequest(url: origin.appendingPathComponent("api/app/token"))
        request.httpMethod = "POST"
        request.timeoutInterval = timeout
        request.httpShouldHandleCookies = false
        request.setValue(origin.absoluteString, forHTTPHeaderField: "Origin")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.httpBody = try? JSONSerialization.data(
            withJSONObject: ["code": code, "verifier": verifier], options: [.sortedKeys])
        return request
    }

    static func exchange(origin: URL, code: String, verifier: String,
                         session: URLSession) async throws -> TokenAnswer {
        let asking = tokenRequest(origin: origin, code: code, verifier: verifier)
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: asking)
        } catch {
            throw SignInError.unreachable
        }
        guard let http = response as? HTTPURLResponse, data.count <= maxAnswer else {
            throw SignInError.server(0, nil)
        }
        return try answer(status: http.statusCode, setCookie: http.value(forHTTPHeaderField: "Set-Cookie"),
                          body: data, origin: origin)
    }

    /// Reads the server's answer: the `Set-Cookie` line on success, the error code otherwise.
    static func answer(status: Int, setCookie: String?, body: Data, origin: URL) throws -> TokenAnswer {
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        guard status == 200 else {
            let code = (json?["error"] as? [String: Any])?["code"] as? String
            switch (status, code) {
            case (400, "bad_code"): throw SignInError.badCode
            case (400, "bad_verifier"): throw SignInError.badVerifier
            case (403, _): throw SignInError.signInAgain
            default: throw SignInError.server(status, code)
            }
        }
        guard let line = setCookie, SessionCookie.isUsable(line, origin: origin) else {
            throw SignInError.noCookie
        }
        let app = json?["app"] as? [String: Any]
        return TokenAnswer(setCookieLine: line, maxAge: json?["max_age"] as? Int, title: app?["title"] as? String)
    }
}
