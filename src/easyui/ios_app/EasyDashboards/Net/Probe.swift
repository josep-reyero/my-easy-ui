import Foundation

/// What the app finds before it shows a project's dashboards.
enum ProbeOutcome: Equatable, Sendable {
    case ok
    case signedOut
    case noNetwork
    case privateNetworkOff
    case serverDown

    /// The words for the screens that are not the dashboards.
    var message: String? {
        switch self {
        case .ok, .signedOut:
            return nil
        case .noNetwork:
            return "This iPhone has no network connection right now. Connect to Wi-Fi or mobile data, then come back."
        case .privateNetworkOff:
            return "Your dashboards are on your private network. Open the Tailscale app and switch it on, then come back."
        case .serverDown:
            return "The dashboard server is not answering right now."
        }
    }
}

/// `GET <origin>/api/session` with a 6 second timeout, carrying the saved sign-in.
///
/// Told apart the boring way: a name that does not resolve or a connection that cannot be made is
/// "private network off"; an HTTP 502/503/504, or a timeout after connecting, is "server not
/// answering"; when unsure, the first, which is the commoner fix.
enum Probe {
    static let timeout: TimeInterval = 6
    static let maxAnswer = 64 * 1024

    static func configuration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = nil
        config.httpShouldSetCookies = false
        config.httpCookieAcceptPolicy = .never
        config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout
        config.waitsForConnectivity = false
        return config
    }

    static func request(origin: URL, setCookieLine: String?) -> URLRequest {
        var request = URLRequest(url: origin.appendingPathComponent("api/session"))
        request.httpMethod = "GET"
        request.timeoutInterval = timeout
        request.httpShouldHandleCookies = false
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let setCookieLine {
            for (name, value) in SessionCookie.requestHeader(from: setCookieLine, origin: origin) {
                request.setValue(value, forHTTPHeaderField: name)
            }
        }
        return request
    }

    static func classify(status: Int?, body: Data?, error: Error?, connected: Bool) -> ProbeOutcome {
        if let error {
            guard let urlError = error as? URLError else { return .privateNetworkOff }
            switch urlError.code {
            case .notConnectedToInternet, .dataNotAllowed, .internationalRoamingOff:
                return .noNetwork
            case .timedOut, .networkConnectionLost:
                return connected ? .serverDown : .privateNetworkOff
            case .badServerResponse, .zeroByteResource, .cannotParseResponse:
                return .serverDown
            default:
                return .privateNetworkOff
            }
        }
        guard let status else { return .privateNetworkOff }
        switch status {
        case 200:
            guard let body, body.count <= maxAnswer,
                  let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any],
                  let signedIn = json["signed_in"] as? Bool else {
                return .serverDown
            }
            return signedIn ? .ok : .signedOut
        case 401:
            return .signedOut
        default:
            return .serverDown
        }
    }

    static func run(origin: URL, setCookieLine: String?, session: URLSession) async -> ProbeOutcome {
        let asking = request(origin: origin, setCookieLine: setCookieLine)
        let watcher = ConnectionWatcher()
        do {
            let (data, response) = try await session.data(for: asking, delegate: watcher)
            return classify(status: (response as? HTTPURLResponse)?.statusCode, body: data, error: nil,
                            connected: true)
        } catch {
            return classify(status: nil, body: nil, error: error, connected: watcher.connected)
        }
    }
}

/// Notes whether the request got as far as a connection, from the task's metrics.
final class ConnectionWatcher: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var madeConnection = false

    var connected: Bool {
        lock.lock()
        defer { lock.unlock() }
        return madeConnection
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    didFinishCollecting metrics: URLSessionTaskMetrics) {
        let made = metrics.transactionMetrics.contains { $0.connectEndDate != nil }
        lock.lock()
        madeConnection = madeConnection || made
        lock.unlock()
    }
}
