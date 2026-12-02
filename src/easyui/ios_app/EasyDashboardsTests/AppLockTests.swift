import XCTest
@testable import EasyDashboards

final class AppLockTests: XCTestCase {
    let start = Date(timeIntervalSince1970: 1_764_590_000)

    func testLocksAfterMoreThanFiveMinutesAway() {
        var lock = AppLock()
        XCTAssertFalse(lock.shouldLock(returningAt: start))
        lock.left(at: start)
        XCTAssertFalse(lock.shouldLock(returningAt: start.addingTimeInterval(299)))
        XCTAssertFalse(lock.shouldLock(returningAt: start.addingTimeInterval(300)))
        XCTAssertTrue(lock.shouldLock(returningAt: start.addingTimeInterval(301)))
        lock.returned()
        XCTAssertFalse(lock.shouldLock(returningAt: start.addingTimeInterval(10_000)))
    }

    func testTheFirstTimeAwayCounts() {
        var lock = AppLock()
        lock.left(at: start)
        lock.left(at: start.addingTimeInterval(200))
        XCTAssertTrue(lock.shouldLock(returningAt: start.addingTimeInterval(400)))
    }

    func testAwayFromLeavingUntilTheReturnIsJudged() {
        var lock = AppLock()
        XCTAssertFalse(lock.isAway)
        lock.left(at: start)
        XCTAssertTrue(lock.isAway)
        XCTAssertTrue(lock.shouldLock(returningAt: start.addingTimeInterval(301)))
        XCTAssertTrue(lock.isAway)
        lock.returned()
        XCTAssertFalse(lock.isAway)
    }

    /// The cover stays up from leaving until the app has decided whether to lock, so coming back after
    /// more than 5 minutes never shows the dashboards, not even for one frame.
    @MainActor
    func testTheModelStaysCoveredUntilTheReturnIsJudged() {
        let model = AppModel(vault: SessionVault(keychain: FakeKeychain(), biometricsEnrolled: { false }),
                             bundle: Bundle(for: AppLockTests.self), now: start)
        XCTAssertFalse(model.away)
        model.phaseChanged(.inactive, now: start)
        XCTAssertFalse(model.away)
        model.phaseChanged(.background, now: start)
        XCTAssertTrue(model.away)
        model.phaseChanged(.inactive, now: start.addingTimeInterval(400))
        XCTAssertTrue(model.away)
        model.phaseChanged(.active, now: start.addingTimeInterval(400))
        XCTAssertFalse(model.away)
    }

    func testAClockThatWentBackwardsLocks() {
        var lock = AppLock()
        lock.left(at: start)
        XCTAssertTrue(lock.shouldLock(returningAt: start.addingTimeInterval(-1)))
    }
}
