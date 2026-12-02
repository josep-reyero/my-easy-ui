import XCTest
@testable import EasyDashboards

final class AppSignInTests: XCTestCase {
    let origin = URL(string: "https://dashboards.example.ts.net")!
    let cookieLine = "__Host-easyui-demo=s3cr3t; Path=/; Max-Age=2592000; HttpOnly; Secure; SameSite=Strict"

    // RFC 7636 appendix B.
    func testPKCEVectorFromRFC7636() {
        let pkce = PKCE(verifier: "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")
        XCTAssertEqual(pkce.challenge, "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM")
    }

    func testFreshVerifierChallengeAndState() {
        let one = AppSignIn.start(origin: origin)
        let two = AppSignIn.start(origin: origin)
        XCTAssertEqual(one.pkce.verifier.count, 43)
        XCTAssertEqual(one.pkce.challenge.count, 43)
        XCTAssertTrue(Base64URL.isToken(one.state, length: 16...64))
        XCTAssertNotEqual(one.pkce.verifier, two.pkce.verifier)
        XCTAssertNotEqual(one.state, two.state)
        XCTAssertEqual(PKCE.challenge(for: one.pkce.verifier), one.pkce.challenge)
    }

    func testSignInLink() throws {
        let request = AppSignIn.start(origin: origin)
        let parts = try XCTUnwrap(URLComponents(url: request.url, resolvingAgainstBaseURL: false))
        XCTAssertEqual(parts.scheme, "https")
        XCTAssertEqual(parts.host, "dashboards.example.ts.net")
        XCTAssertEqual(parts.path, "/app-sign-in")
        XCTAssertEqual(parts.queryItems, [
            URLQueryItem(name: "challenge", value: request.pkce.challenge),
            URLQueryItem(name: "state", value: request.state),
            URLQueryItem(name: "client", value: "ios"),
        ])
    }

    func testCallbackAcceptedOnlyAsSignedInWithTheSameState() throws {
        let code = String(repeating: "A", count: 43)
        let state = "abcdefghijklmnop"
        let good = URL(string: "easyui-shell://signed-in?code=\(code)&state=\(state)")!
        XCTAssertEqual(try AppSignIn.code(fromCallback: good, expected: state), code)

        XCTAssertThrowsError(try AppSignIn.code(fromCallback: good, expected: "otherstate000000")) {
            XCTAssertEqual($0 as? SignInError, .stateMismatch)
        }
        let refused = [
            "easyui-shell://sign-in?code=\(code)&state=\(state)",
            "easyui-shell://signed-in/more?code=\(code)&state=\(state)",
            "easyui-shell://signed-in?code=\(code)&state=\(state)&extra=1",
            "easyui-shell://signed-in?code=\(code)&code=\(code)&state=\(state)",
            "easyui-shell://signed-in?code=short&state=\(state)",
            "easyui-shell://signed-in?state=\(state)",
            "https://signed-in?code=\(code)&state=\(state)",
            "other://signed-in?code=\(code)&state=\(state)",
            "easyui-shell://signed-in?code=\(code)&state=\(state)#x",
        ]
        for text in refused {
            XCTAssertThrowsError(try AppSignIn.code(fromCallback: URL(string: text)!, expected: state), text) {
                XCTAssertEqual($0 as? SignInError, .badCallback, text)
            }
        }
    }

    func testTokenSessionStoresNoCookieAndNoCache() {
        let config = AppSignIn.configuration()
        XCTAssertNil(config.httpCookieStorage)
        XCTAssertNil(config.urlCache)
        XCTAssertFalse(config.httpShouldSetCookies)
    }

    func testTokenRequestShape() throws {
        let request = AppSignIn.tokenRequest(origin: origin, code: "c", verifier: "v")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.url?.absoluteString, "https://dashboards.example.ts.net/api/app/token")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Origin"), "https://dashboards.example.ts.net")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try JSONSerialization.jsonObject(with: try XCTUnwrap(request.httpBody)) as? [String: String]
        XCTAssertEqual(body, ["code": "c", "verifier": "v"])
    }

    func testExchangeKeepsTheSetCookieLineAsReceived() async throws {
        StubURLProtocol.reset(.answer(
            status: 200, headers: ["Set-Cookie": cookieLine, "Content-Type": "application/json"],
            body: Data(##"{"max_age": 2592000, "app": {"name": "demo", "title": "My fitness", "accent": "#2f6fdf"}}"##.utf8)))
        let session = StubURLProtocol.session(AppSignIn.configuration())
        let answer = try await AppSignIn.exchange(origin: origin, code: "c", verifier: "v", session: session)
        XCTAssertEqual(answer, TokenAnswer(setCookieLine: cookieLine, maxAge: 2_592_000, title: "My fitness"))
        XCTAssertEqual(StubURLProtocol.seen.count, 1)
        XCTAssertNil(StubURLProtocol.seen[0].value(forHTTPHeaderField: "Cookie"))
    }

    func testExchangeErrors() {
        let bad = { (status: Int, code: String) -> Error? in
            let body = Data(#"{"error": {"code": "\#(code)", "message": "m", "hint": "h"}}"#.utf8)
            do {
                _ = try AppSignIn.answer(status: status, setCookie: nil, body: body, origin: self.origin)
                return nil
            } catch {
                return error
            }
        }
        XCTAssertEqual(bad(400, "bad_code") as? SignInError, .badCode)
        XCTAssertEqual(bad(400, "bad_verifier") as? SignInError, .badVerifier)
        XCTAssertEqual(bad(403, "sign_in_again") as? SignInError, .signInAgain)
        XCTAssertEqual(bad(500, "oops") as? SignInError, .server(500, "oops"))
    }

    func testExchangeRefusesAnAnswerWithoutAUsableCookie() {
        let body = Data(#"{"max_age": 1, "app": {}}"#.utf8)
        XCTAssertThrowsError(try AppSignIn.answer(status: 200, setCookie: nil, body: body, origin: origin)) {
            XCTAssertEqual($0 as? SignInError, .noCookie)
        }
        let notHttpOnly = "__Host-easyui-demo=s3cr3t; Path=/; Secure; SameSite=Strict"
        XCTAssertThrowsError(try AppSignIn.answer(status: 200, setCookie: notHttpOnly, body: body, origin: origin)) {
            XCTAssertEqual($0 as? SignInError, .noCookie)
        }
    }

    func testExchangeUnreachable() async {
        StubURLProtocol.reset(.failure(.cannotFindHost))
        let session = StubURLProtocol.session(AppSignIn.configuration())
        do {
            _ = try await AppSignIn.exchange(origin: origin, code: "c", verifier: "v", session: session)
            XCTFail("no error")
        } catch {
            XCTAssertEqual(error as? SignInError, .unreachable)
        }
    }
}
