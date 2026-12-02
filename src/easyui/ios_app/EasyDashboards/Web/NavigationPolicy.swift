import Foundation

enum NavigationDecision: Equatable, Sendable {
    case allow
    case openInSafari
    case startSignIn
    case cancel
}

/// One navigation the web view is asked about, in plain values.
struct NavigationRequest: Equatable, Sendable {
    let url: URL
    /// The frame that would show the page is the main frame (or a new window was asked for).
    let isMainFrame: Bool
    /// A new window was asked for (`target="_blank"`, `window.open`).
    let newWindow: Bool
    /// The page the navigation came from, when it came from the main frame; nil otherwise.
    let mainFrameSource: URL?
    /// A tap on a link started it.
    let userTapped: Bool
}

/// Where the web view may go.
///
/// Only the open project's origin loads inside it. A tapped link elsewhere on https, or a tapped link
/// that asks for a new window, opens in Safari. `easyui-shell://sign-in` starts the sign-in sheet, only
/// when a tap on a link in the main frame of the project's own origin asked for it (a script that goes
/// there by itself is refused, so the sheet never opens unasked). Everything else is refused.
enum NavigationPolicy {
    static func decide(_ request: NavigationRequest, origin: URL) -> NavigationDecision {
        let scheme = request.url.scheme?.lowercased()
        if scheme == AppSignIn.callbackScheme {
            return isSignInLink(request, origin: origin) ? .startSignIn : .cancel
        }
        guard scheme == "https" else { return .cancel }
        if request.newWindow {
            return request.userTapped ? .openInSafari : .cancel
        }
        if OriginRules.sameOrigin(request.url, origin) {
            return .allow
        }
        return request.isMainFrame && request.userTapped ? .openInSafari : .cancel
    }

    private static func isSignInLink(_ request: NavigationRequest, origin: URL) -> Bool {
        guard let parts = URLComponents(url: request.url, resolvingAgainstBaseURL: false),
              parts.host?.lowercased() == AppSignIn.signInHost,
              parts.percentEncodedPath.isEmpty || parts.percentEncodedPath == "/",
              parts.query == nil, parts.fragment == nil,
              request.isMainFrame, !request.newWindow, request.userTapped,
              let source = request.mainFrameSource else {
            return false
        }
        return OriginRules.sameOrigin(source, origin)
    }
}
