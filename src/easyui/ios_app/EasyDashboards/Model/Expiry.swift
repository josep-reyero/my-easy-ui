import Foundation

/// When the app stops opening: the `ExpirationDate` of the provisioning profile inside the app.
///
/// A free Apple account signs the app for 7 days. The profile (`embedded.mobileprovision`) is a signed
/// envelope around a property list; the app reads the date from it, with no network. In the simulator
/// there is no profile, so there is no notice.
enum Expiry {
    static let warnWithin: TimeInterval = 2 * 24 * 60 * 60

    static func expirationDate(profile data: Data) -> Date? {
        guard let start = data.range(of: Data("<?xml".utf8)),
              let end = data.range(of: Data("</plist>".utf8), in: start.lowerBound..<data.endIndex) else {
            return nil
        }
        let plist = data.subdata(in: start.lowerBound..<end.upperBound)
        guard let object = try? PropertyListSerialization.propertyList(from: plist, format: nil),
              let dict = object as? [String: Any] else {
            return nil
        }
        return dict["ExpirationDate"] as? Date
    }

    static func load(bundle: Bundle = .main) -> Date? {
        guard let url = bundle.url(forResource: "embedded", withExtension: "mobileprovision"),
              let data = try? Data(contentsOf: url) else {
            return nil
        }
        return expirationDate(profile: data)
    }

    /// The line under the project list from two days before the expiry, else nil.
    static func notice(expires: Date?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let expires, expires.timeIntervalSince(now) <= warnWithin else { return nil }
        let day = DateFormatter()
        day.locale = Locale(identifier: "en_US_POSIX")
        day.calendar = calendar
        day.timeZone = calendar.timeZone
        day.dateFormat = "EEEE"
        return "This app needs renewing from your Mac by \(day.string(from: expires)). "
            + "Unlock your iPhone near your Mac, or ask your agent."
    }
}
