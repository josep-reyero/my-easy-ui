import XCTest
@testable import EasyDashboards

final class ProbeTests: XCTestCase {
    let origin = URL(string: "https://dashboards.example.ts.net")!
    let line = "__Host-easyui-demo=s3cr3t; Path=/; Max-Age=2592000; HttpOnly; Secure; SameSite=Strict"

    func probe(_ reply: StubURLProtocol.Reply, line: String? = nil) async -> ProbeOutcome {
        StubURLProtocol.reset(reply)
        return await Probe.run(origin: origin, setCookieLine: line,
                               session: StubURLProtocol.session(Probe.configuration()))
    }

    func json(_ text: String) -> Data { Data(text.utf8) }

    func testSignedInAndSignedOut() async {
        let ok = await probe(.answer(status: 200, headers: [:], body: json(#"{"signed_in": true, "app": {}}"#)), line: line)
        XCTAssertEqual(ok, .ok)
        let out = await probe(.answer(status: 200, headers: [:], body: json(#"{"signed_in": false, "app": {}}"#)))
        XCTAssertEqual(out, .signedOut)
        let refused = await probe(.answer(status: 401, headers: [:], body: Data()))
        XCTAssertEqual(refused, .signedOut)
    }

    func testTheRequestCarriesTheCookieAndTheTimeout() async throws {
        _ = await probe(.answer(status: 200, headers: [:], body: json(#"{"signed_in": true}"#)), line: line)
        let request = try XCTUnwrap(StubURLProtocol.seen.first)
        XCTAssertEqual(request.url?.absoluteString, "https://dashboards.example.ts.net/api/session")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "__Host-easyui-demo=s3cr3t")
        XCTAssertEqual(request.timeoutInterval, 6)
        XCTAssertNil(Probe.configuration().httpCookieStorage)
    }

    func testServerNotAnswering() async {
        for status in [502, 503, 504, 500, 404] {
            let outcome = await probe(.answer(status: status, headers: [:], body: Data()))
            XCTAssertEqual(outcome, .serverDown, "\(status)")
        }
        let notEasyUI = await probe(.answer(status: 200, headers: [:], body: json("<html>")))
        XCTAssertEqual(notEasyUI, .serverDown)
    }

    func testPrivateNetworkOffAndNoNetwork() async {
        let noName = await probe(.failure(.cannotFindHost))
        XCTAssertEqual(noName, .privateNetworkOff)
        let noConnection = await probe(.failure(.cannotConnectToHost))
        XCTAssertEqual(noConnection, .privateNetworkOff)
        let offline = await probe(.failure(.notConnectedToInternet))
        XCTAssertEqual(offline, .noNetwork)
    }

    func testTimeoutsDependOnWhetherAConnectionWasMade() {
        let timeout = URLError(.timedOut)
        XCTAssertEqual(Probe.classify(status: nil, body: nil, error: timeout, connected: false), .privateNetworkOff)
        XCTAssertEqual(Probe.classify(status: nil, body: nil, error: timeout, connected: true), .serverDown)
        XCTAssertEqual(Probe.classify(status: nil, body: nil, error: NSError(domain: "x", code: 1), connected: true),
                       .privateNetworkOff)
    }

    func testMessages() {
        XCTAssertEqual(ProbeOutcome.privateNetworkOff.message,
                       "Your dashboards are on your private network. Open the Tailscale app and switch it on, then come back.")
        XCTAssertEqual(ProbeOutcome.serverDown.message, "The dashboard server is not answering right now.")
        XCTAssertNil(ProbeOutcome.ok.message)
    }
}
