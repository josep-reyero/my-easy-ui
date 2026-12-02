import Foundation

/// Answers a URLSession's requests from the test, with no network.
final class StubURLProtocol: URLProtocol {
    enum Reply {
        case answer(status: Int, headers: [String: String], body: Data)
        case failure(URLError.Code)
    }

    nonisolated(unsafe) static var reply: Reply = .failure(.cannotFindHost)
    nonisolated(unsafe) static var seen: [URLRequest] = []

    static func session(_ base: URLSessionConfiguration) -> URLSession {
        base.protocolClasses = [StubURLProtocol.self]
        return URLSession(configuration: base)
    }

    static func reset(_ reply: Reply) {
        StubURLProtocol.reply = reply
        StubURLProtocol.seen = []
    }

    override class func canInit(with request: URLRequest) -> Bool { true }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        var recorded = request
        if recorded.httpBody == nil, let stream = request.httpBodyStream {
            recorded.httpBody = StubURLProtocol.read(stream)
        }
        StubURLProtocol.seen.append(recorded)
        switch StubURLProtocol.reply {
        case .answer(let status, let headers, let body):
            let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1",
                                           headerFields: headers)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: body)
            client?.urlProtocolDidFinishLoading(self)
        case .failure(let code):
            client?.urlProtocol(self, didFailWithError: URLError(code))
        }
    }

    override func stopLoading() {}

    private static func read(_ stream: InputStream) -> Data {
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }
            data.append(buffer, count: count)
        }
        return data
    }
}
