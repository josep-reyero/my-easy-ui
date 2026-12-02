import SwiftUI
import UIKit
import WebKit

/// The project's dashboards, exactly the page a browser shows, in a web view that is not a browser.
///
/// Its data store is non-persistent and belongs to this one web view: the session cookie is put into it
/// before the first load and goes away with it when the app locks. A script at document start sets
/// `document.documentElement.dataset.embed = "ios"` (presentation only). There is no JavaScript bridge:
/// no script message handler, so the page cannot call the app. No downloads, no camera, microphone or
/// motion grants, no link previews, no windows opened by scripts.
struct DashboardWebView: UIViewRepresentable {
    static let embedScript = "document.documentElement.dataset.embed = \"ios\";"

    let project: Project
    let cookies: [HTTPCookie]
    let onSignIn: @MainActor () -> Void
    let onSignedOut: @MainActor () -> Void

    static var userAgentName: String {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
        return "EasyDashboards/\(version)"
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(origin: project.origin, cookieNames: Set(cookies.map(\.name)),
                    onSignIn: onSignIn, onSignedOut: onSignedOut)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.applicationNameForUserAgent = DashboardWebView.userAgentName
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.allowsInlineMediaPlayback = false
        config.dataDetectorTypes = []
        config.userContentController.addUserScript(
            WKUserScript(source: DashboardWebView.embedScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.allowsLinkPreview = false
        webView.allowsBackForwardNavigationGestures = false
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        if #available(iOS 16.4, *) { webView.isInspectable = false }

        let refresh = UIRefreshControl()
        refresh.addTarget(context.coordinator, action: #selector(Coordinator.pulled(_:)), for: .valueChanged)
        webView.scrollView.refreshControl = refresh

        context.coordinator.start(webView, cookies: cookies)
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {}

    static func dismantleUIView(_ webView: WKWebView, coordinator: Coordinator) {
        coordinator.stop(webView)
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKHTTPCookieStoreObserver {
        let origin: URL
        let cookieNames: Set<String>
        let onSignIn: @MainActor () -> Void
        let onSignedOut: @MainActor () -> Void
        private weak var webView: WKWebView?
        private var loaded = false

        init(origin: URL, cookieNames: Set<String>, onSignIn: @escaping @MainActor () -> Void,
             onSignedOut: @escaping @MainActor () -> Void) {
            self.origin = origin
            self.cookieNames = cookieNames
            self.onSignIn = onSignIn
            self.onSignedOut = onSignedOut
        }

        /// Puts the cookies into the web view's own store, then loads the project: never the other way.
        func start(_ webView: WKWebView, cookies: [HTTPCookie]) {
            self.webView = webView
            let store = webView.configuration.websiteDataStore.httpCookieStore
            let origin = self.origin
            Task { @MainActor in
                for cookie in cookies {
                    await store.setCookie(cookie)
                }
                store.add(self)
                self.loaded = true
                webView.load(URLRequest(url: origin))
            }
        }

        func stop(_ webView: WKWebView) {
            webView.configuration.websiteDataStore.httpCookieStore.remove(self)
            webView.stopLoading()
            webView.navigationDelegate = nil
            webView.uiDelegate = nil
        }

        @objc func pulled(_ control: UIRefreshControl) {
            webView?.reload()
            control.endRefreshing()
        }

        /// The page signed out (or its session ended): the session cookie is gone from the store.
        nonisolated func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
            Task { @MainActor in
                guard self.loaded, !self.cookieNames.isEmpty else { return }
                let names = Set(await cookieStore.allCookies().map(\.name))
                if self.cookieNames.isDisjoint(with: names) {
                    self.onSignedOut()
                }
            }
        }

        static func request(for action: WKNavigationAction) -> NavigationRequest? {
            guard let url = action.request.url else { return nil }
            let target = action.targetFrame
            let source = Coordinator.sourceFrame(of: action)
            return NavigationRequest(
                url: url,
                isMainFrame: target?.isMainFrame ?? true,
                newWindow: target == nil,
                mainFrameSource: (source?.isMainFrame ?? false) ? source?.request.url : nil,
                userTapped: action.navigationType == .linkActivated)
        }

        /// `sourceFrame` is declared non-optional but can be missing; read it without trapping.
        private static func sourceFrame(of action: WKNavigationAction) -> WKFrameInfo? {
            action.value(forKey: "sourceFrame") as? WKFrameInfo
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     preferences: WKWebpagePreferences) async -> (WKNavigationActionPolicy, WKWebpagePreferences) {
            if navigationAction.shouldPerformDownload { return (.cancel, preferences) }
            guard let request = Coordinator.request(for: navigationAction) else { return (.cancel, preferences) }
            switch NavigationPolicy.decide(request, origin: origin) {
            case .allow:
                return (.allow, preferences)
            case .openInSafari:
                UIApplication.shared.open(request.url, options: [:], completionHandler: nil)
                return (.cancel, preferences)
            case .startSignIn:
                onSignIn()
                return (.cancel, preferences)
            case .cancel:
                return (.cancel, preferences)
            }
        }

        func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse)
            async -> WKNavigationResponsePolicy {
            navigationResponse.canShowMIMEType ? .allow : .cancel
        }

        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            download.cancel { _ in }
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            download.cancel { _ in }
        }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            nil
        }

        func webView(_ webView: WKWebView, decideMediaCapturePermissionsFor origin: WKSecurityOrigin,
                     initiatedBy frame: WKFrameInfo, type: WKMediaCaptureType) async -> WKPermissionDecision {
            .deny
        }

        func webView(_ webView: WKWebView, requestDeviceOrientationAndMotionPermissionFor origin: WKSecurityOrigin,
                     initiatedByFrame frame: WKFrameInfo) async -> WKPermissionDecision {
            .deny
        }
    }
}
