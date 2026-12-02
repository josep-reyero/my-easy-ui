import XCTest
@testable import EasyDashboards

final class NavigationPolicyTests: XCTestCase {
    let origin = URL(string: "https://dashboards.example.ts.net")!
    lazy var page = URL(string: "https://dashboards.example.ts.net/#/overview")!

    func ask(_ url: String, main: Bool = true, newWindow: Bool = false, source: URL? = nil,
             tapped: Bool = false) -> NavigationDecision {
        NavigationPolicy.decide(
            NavigationRequest(url: URL(string: url)!, isMainFrame: main, newWindow: newWindow,
                              mainFrameSource: source, userTapped: tapped),
            origin: origin)
    }

    func testTheProjectsOwnOriginLoadsInside() {
        XCTAssertEqual(ask("https://dashboards.example.ts.net/"), .allow)
        XCTAssertEqual(ask("https://dashboards.example.ts.net/#/sleep", source: page, tapped: true), .allow)
        XCTAssertEqual(ask("https://dashboards.example.ts.net/x", main: false), .allow)
    }

    func testOtherOriginsOpenInSafariOnlyWhenTapped() {
        XCTAssertEqual(ask("https://example.org/", source: page, tapped: true), .openInSafari)
        XCTAssertEqual(ask("https://example.org/", source: page, tapped: false), .cancel)
        XCTAssertEqual(ask("https://dashboards.example.ts.net:8443/", tapped: true), .openInSafari)
        XCTAssertEqual(ask("http://dashboards.example.ts.net/", tapped: true), .cancel)
    }

    func testSubFramesFromOtherOriginsAreRefused() {
        XCTAssertEqual(ask("https://example.org/frame", main: false, tapped: true), .cancel)
        XCTAssertEqual(ask("https://example.org/frame", main: false), .cancel)
    }

    func testNewWindowsOpenInSafariOnlyWhenTapped() {
        XCTAssertEqual(ask("https://dashboards.example.ts.net/#/sign-in", newWindow: true, tapped: true), .openInSafari)
        XCTAssertEqual(ask("https://example.org/", newWindow: true, tapped: false), .cancel)
    }

    func testSignInLinkOnlyFromTheProjectsMainFrame() {
        XCTAssertEqual(ask("easyui-shell://sign-in", source: page, tapped: true), .startSignIn)
        XCTAssertEqual(ask("easyui-shell://sign-in", source: nil, tapped: true), .cancel)
        XCTAssertEqual(ask("easyui-shell://sign-in", source: URL(string: "https://example.org/")!, tapped: true), .cancel)
        XCTAssertEqual(ask("easyui-shell://sign-in", main: false, source: page, tapped: true), .cancel)
        XCTAssertEqual(ask("easyui-shell://sign-in", newWindow: true, source: page, tapped: true), .cancel)
        XCTAssertEqual(ask("easyui-shell://sign-in?next=x", source: page, tapped: true), .cancel)
        XCTAssertEqual(ask("easyui-shell://signed-in?code=x&state=y", source: page, tapped: true), .cancel)
    }

    func testSignInLinkOnlyFromATap() {
        // A script on the page that goes to the link by itself (no tap) never opens the sheet.
        XCTAssertEqual(ask("easyui-shell://sign-in", source: page, tapped: false), .cancel)
        XCTAssertEqual(ask("easyui-shell://sign-in/", source: page, tapped: true), .startSignIn)
    }

    func testAnythingElseIsRefused() {
        for url in ["data:text/html,hi", "blob:https://dashboards.example.ts.net/1", "javascript:alert(1)",
                    "file:///etc/hosts", "tel:123", "about:blank"] {
            XCTAssertEqual(ask(url, source: page, tapped: true), .cancel, url)
        }
    }
}
