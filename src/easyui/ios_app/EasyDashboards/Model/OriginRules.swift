import Foundation

/// Which addresses the app talks to: `https://<host>` and nothing more.
///
/// The same rules run in `easy-ui ios projects add` on the Mac and again here, when the app reads
/// its project list: https only, a host only (no path, query, fragment, user or password, and no
/// port other than 443). Hosts are compared in lower case.
enum OriginRules {
    enum Problem: Error, Equatable, Sendable {
        case notAnAddress
        case notHTTPS
        case hasUser
        case hasPort
        case hasPath
        case hasQuery
        case hasFragment
        case badHost
    }

    private static let hostCharacters = Set("abcdefghijklmnopqrstuvwxyz0123456789-.")

    /// The origin as `https://<host>`, or why it is refused.
    static func check(_ text: String) -> Result<URL, Problem> {
        guard let parts = URLComponents(string: text.trimmingCharacters(in: .whitespaces)),
              let scheme = parts.scheme else {
            return .failure(.notAnAddress)
        }
        guard scheme.lowercased() == "https" else { return .failure(.notHTTPS) }
        guard parts.percentEncodedUser == nil, parts.percentEncodedPassword == nil else {
            return .failure(.hasUser)
        }
        if let port = parts.port, port != 443 { return .failure(.hasPort) }
        guard parts.percentEncodedPath.isEmpty || parts.percentEncodedPath == "/" else {
            return .failure(.hasPath)
        }
        guard parts.percentEncodedQuery == nil else { return .failure(.hasQuery) }
        guard parts.percentEncodedFragment == nil else { return .failure(.hasFragment) }
        guard let rawHost = parts.percentEncodedHost else { return .failure(.badHost) }
        let host = rawHost.lowercased()
        guard isHost(host), let url = URL(string: "https://" + host) else { return .failure(.badHost) }
        return .success(url)
    }

    /// The origin, or nil when the rules refuse it.
    static func origin(_ text: String) -> URL? {
        if case .success(let url) = check(text) { return url }
        return nil
    }

    /// True when `url` is on `origin`: https, the same host, port 443, no user part.
    static func sameOrigin(_ url: URL, _ origin: URL) -> Bool {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme?.lowercased() == "https",
              parts.percentEncodedUser == nil, parts.percentEncodedPassword == nil,
              parts.port == nil || parts.port == 443,
              let host = parts.percentEncodedHost?.lowercased(),
              let originHost = origin.host?.lowercased() else {
            return false
        }
        return host == originHost
    }

    private static func isHost(_ host: String) -> Bool {
        guard !host.isEmpty, host.count <= 253, host.allSatisfy({ hostCharacters.contains($0) }) else {
            return false
        }
        let labels = host.split(separator: ".", omittingEmptySubsequences: false)
        return labels.allSatisfy { label in
            !label.isEmpty && label.count <= 63 && !label.hasPrefix("-") && !label.hasSuffix("-")
        }
    }
}
