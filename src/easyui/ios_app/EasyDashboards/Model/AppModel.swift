import Foundation
import LocalAuthentication
import Observation
import SwiftUI

/// The app's state: the baked project list, the lock, and the sign-ins unlocked for this visit.
@MainActor
@Observable
final class AppModel {
    static var appName: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String ?? "Dashboards"
    }

    let projects: [Project]
    let notice: String?
    private(set) var locked: Bool
    /// True from the moment the app goes to the background until its return has been judged (lock or
    /// not). The cover stays up while it is true, so the dashboards are never drawn in between.
    private(set) var away = false
    private(set) var unlockMessage: String?
    private(set) var saveMessage: String?

    @ObservationIgnored let vault: SessionVault
    @ObservationIgnored let probeSession = URLSession(configuration: Probe.configuration())
    @ObservationIgnored let tokenSession = URLSession(configuration: AppSignIn.configuration())
    @ObservationIgnored private var lock = AppLock()
    @ObservationIgnored private var context: LAContext?
    @ObservationIgnored private var lines: [URL: String] = [:]

    init(vault: SessionVault = SessionVault(), bundle: Bundle = .main, now: Date = Date()) {
        let list = ProjectStore.load(bundle: bundle)
        projects = list.projects
        notice = Expiry.notice(expires: Expiry.load(bundle: bundle), now: now)
        self.vault = vault
        vault.keepOnly(Set(list.projects.map(\.origin)))
        locked = !vault.isEmpty
    }

    func phaseChanged(_ phase: ScenePhase, now: Date = Date()) {
        switch phase {
        case .background:
            lock.left(at: now)
            away = lock.isAway
        case .active:
            if lock.shouldLock(returningAt: now) { lockNow() }
            lock.returned()
            away = lock.isAway
        default:
            break
        }
    }

    /// Drops every unlocked sign-in (the web views go with the screens that held them).
    func lockNow() {
        lines.removeAll()
        context?.invalidate()
        context = nil
        locked = !vault.isEmpty
    }

    func unlock() async {
        let context = LAContext()
        context.localizedCancelTitle = "Not now"
        let policy: LAPolicy = vault.policy == .biometryCurrentSet
            ? .deviceOwnerAuthenticationWithBiometrics : .deviceOwnerAuthentication
        do {
            try await context.evaluatePolicy(policy, localizedReason: "Unlock your dashboards")
            self.context = context
            unlockMessage = nil
            locked = false
        } catch {
            unlockMessage = "Your dashboards stay locked until Face ID or your passcode confirms it is you."
        }
    }

    /// The project's saved sign-in, read once per visit.
    func sessionLine(for project: Project) -> String? {
        if let line = lines[project.origin] { return line }
        guard !locked, let line = try? vault.load(for: project.origin, context: context) else { return nil }
        lines[project.origin] = line
        return line
    }

    func signedIn(_ project: Project, line: String) {
        lines[project.origin] = line
        do {
            try vault.save(line, for: project.origin)
            saveMessage = nil
        } catch {
            saveMessage = "You are signed in until you leave the app: set a passcode on this iPhone so the app can keep you signed in."
        }
    }

    /// Signed out, refused (401) or ended: the saved sign-in goes.
    func forget(_ project: Project) {
        lines[project.origin] = nil
        vault.delete(for: project.origin)
    }
}
