import XCTest
@testable import EasyDashboards

final class ExpiryTests: XCTestCase {
    /// A profile as the app finds it: a signed envelope (here: stand-in bytes) around the property list.
    func profile(expires: String) -> Data {
        var data = Data([0x30, 0x80, 0x06, 0x09, 0x2A, 0x86, 0x48])
        data.append(Data(#"""
        <?xml version="1.0" encoding="UTF-8"?>
        <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
        <plist version="1.0">
        <dict>
            <key>AppIDName</key><string>Dashboards</string>
            <key>ExpirationDate</key><date>\#(expires)</date>
            <key>Name</key><string>iOS Team Provisioning Profile</string>
        </dict>
        </plist>
        """#.utf8))
        data.append(Data([0x00, 0x00, 0xA0, 0x82]))
        return data
    }

    func testReadsTheExpirationDate() throws {
        let date = try XCTUnwrap(Expiry.expirationDate(profile: profile(expires: "2026-12-10T08:30:00Z")))
        XCTAssertEqual(date, ISO8601DateFormatter().date(from: "2026-12-10T08:30:00Z"))
    }

    func testNoProfileNoDate() {
        XCTAssertNil(Expiry.expirationDate(profile: Data("no plist here".utf8)))
        XCTAssertNil(Expiry.expirationDate(profile: Data()))
        XCTAssertNil(Expiry.notice(expires: nil))
    }

    func testNoticeFromTwoDaysBefore() throws {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = try XCTUnwrap(TimeZone(identifier: "UTC"))
        let expires = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-10T08:30:00Z"))  // a Thursday
        let threeDaysBefore = expires.addingTimeInterval(-3 * 86400)
        let oneDayBefore = expires.addingTimeInterval(-86400)
        XCTAssertNil(Expiry.notice(expires: expires, now: threeDaysBefore, calendar: calendar))
        XCTAssertEqual(
            Expiry.notice(expires: expires, now: oneDayBefore, calendar: calendar),
            "This app needs renewing from your Mac by Thursday. Unlock your iPhone near your Mac, or ask your agent.")
    }
}
