import Foundation

/// The 5-minute rule: leave the app for longer and it locks, dropping the dashboards and their cookie.
struct AppLock: Equatable, Sendable {
    static let lockAfter: TimeInterval = 5 * 60

    private(set) var leftAt: Date?

    /// True from leaving the app until `returned()`: the return has not been judged yet.
    var isAway: Bool {
        leftAt != nil
    }

    mutating func left(at time: Date) {
        if leftAt == nil { leftAt = time }
    }

    /// True when the app was away longer than `lockAfter` (or the clock went backwards).
    func shouldLock(returningAt now: Date) -> Bool {
        guard let leftAt else { return false }
        let away = now.timeIntervalSince(leftAt)
        return away < 0 || away > AppLock.lockAfter
    }

    mutating func returned() {
        leftAt = nil
    }
}
