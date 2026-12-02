import XCTest
@testable import EasyDashboards

final class OriginRulesTests: XCTestCase {
    func testAcceptsAHostOnHTTPS() {
        XCTAssertEqual(OriginRules.origin("https://dashboards.example.ts.net")?.absoluteString,
                       "https://dashboards.example.ts.net")
        XCTAssertEqual(OriginRules.origin("https://Dashboards.Example.ts.net/")?.absoluteString,
                       "https://dashboards.example.ts.net")
        XCTAssertEqual(OriginRules.origin("https://dashboards.example.ts.net:443")?.absoluteString,
                       "https://dashboards.example.ts.net")
    }

    func testRefusesEverythingElse() {
        let cases: [(String, OriginRules.Problem)] = [
            ("http://dashboards.example.ts.net", .notHTTPS),
            ("ftp://dashboards.example.ts.net", .notHTTPS),
            ("https://user@dashboards.example.ts.net", .hasUser),
            ("https://user:pw@dashboards.example.ts.net", .hasUser),
            ("https://dashboards.example.ts.net:8443", .hasPort),
            ("https://dashboards.example.ts.net/path", .hasPath),
            ("https://dashboards.example.ts.net/?q=1", .hasQuery),
            ("https://dashboards.example.ts.net/#x", .hasFragment),
            ("https://bad_host.example", .badHost),
            ("https://-bad.example", .badHost),
            ("https://a..b", .badHost),
            ("not an address", .notAnAddress),
        ]
        for (text, problem) in cases {
            XCTAssertEqual(OriginRules.check(text), .failure(problem), text)
        }
    }

    func testSameOrigin() {
        let origin = URL(string: "https://dashboards.example.ts.net")!
        XCTAssertTrue(OriginRules.sameOrigin(URL(string: "https://dashboards.example.ts.net/#/sleep")!, origin))
        XCTAssertTrue(OriginRules.sameOrigin(URL(string: "https://DASHBOARDS.example.ts.net/api/rev")!, origin))
        XCTAssertFalse(OriginRules.sameOrigin(URL(string: "http://dashboards.example.ts.net/")!, origin))
        XCTAssertFalse(OriginRules.sameOrigin(URL(string: "https://dashboards.example.ts.net:8443/")!, origin))
        XCTAssertFalse(OriginRules.sameOrigin(URL(string: "https://other.example.ts.net/")!, origin))
        XCTAssertFalse(OriginRules.sameOrigin(URL(string: "https://dashboards.example.ts.net.evil.example/")!, origin))
        XCTAssertFalse(OriginRules.sameOrigin(URL(string: "https://u@dashboards.example.ts.net/")!, origin))
    }
}
