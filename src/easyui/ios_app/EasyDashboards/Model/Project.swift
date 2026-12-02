import CryptoKit
import Foundation

/// One project the app shows: its dashboards' address, its title and its colour.
///
/// Projects come only from the `Projects.json` baked into the app by `easy-ui ios build`; the server
/// never adds one. `id` is optional in the file: without it the id is derived from the origin, so it
/// stays the same across rebuilds.
struct Project: Codable, Identifiable, Hashable, Sendable {
    let id: UUID
    let origin: URL
    let title: String
    let accent: String?

    static let maxTitle = 80

    enum CodingKeys: String, CodingKey {
        case id, origin, title, accent
    }

    enum Invalid: Error, Equatable {
        case origin(OriginRules.Problem)
    }

    init(id: UUID? = nil, origin: URL, title: String, accent: String? = nil) {
        self.origin = origin
        self.id = id ?? Project.derivedID(origin)
        let cleaned = Project.cleanTitle(title)
        self.title = cleaned.isEmpty ? (origin.host ?? origin.absoluteString) : cleaned
        self.accent = accent.flatMap(Project.cleanAccent)
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        let text = try values.decode(String.self, forKey: .origin)
        let origin: URL
        switch OriginRules.check(text) {
        case .success(let url): origin = url
        case .failure(let problem):
            throw DecodingError.dataCorruptedError(
                forKey: .origin, in: values, debugDescription: "origin refused: \(problem)")
        }
        let id = try values.decodeIfPresent(UUID.self, forKey: .id)
        let title = try values.decodeIfPresent(String.self, forKey: .title) ?? ""
        let accent = try values.decodeIfPresent(String.self, forKey: .accent)
        self.init(id: id, origin: origin, title: title, accent: accent)
    }

    func encode(to encoder: Encoder) throws {
        var values = encoder.container(keyedBy: CodingKeys.self)
        try values.encode(id, forKey: .id)
        try values.encode(origin.absoluteString, forKey: .origin)
        try values.encode(title, forKey: .title)
        try values.encodeIfPresent(accent, forKey: .accent)
    }

    /// A stable id from the origin: the first 16 bytes of its SHA-256, marked as a version 5 UUID.
    static func derivedID(_ origin: URL) -> UUID {
        var bytes = Array(SHA256.hash(data: Data(origin.absoluteString.utf8)).prefix(16))
        bytes[6] = (bytes[6] & 0x0F) | 0x50
        bytes[8] = (bytes[8] & 0x3F) | 0x80
        return UUID(uuid: (bytes[0], bytes[1], bytes[2], bytes[3], bytes[4], bytes[5], bytes[6], bytes[7],
                           bytes[8], bytes[9], bytes[10], bytes[11], bytes[12], bytes[13], bytes[14], bytes[15]))
    }

    static func cleanTitle(_ title: String) -> String {
        let printable = title.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }
        let text = String(String.UnicodeScalarView(printable)).trimmingCharacters(in: .whitespacesAndNewlines)
        return String(text.prefix(maxTitle))
    }

    /// `#rrggbb` (or `#rgb`) in lower case, or nil.
    static func cleanAccent(_ accent: String) -> String? {
        let text = accent.lowercased()
        let hex = Set("0123456789abcdef")
        guard text.hasPrefix("#") else { return nil }
        let digits = text.dropFirst()
        guard digits.count == 6 || digits.count == 3, digits.allSatisfy({ hex.contains($0) }) else { return nil }
        return text
    }
}
