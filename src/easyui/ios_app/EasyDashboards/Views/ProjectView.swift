import AuthenticationServices
import SwiftUI

/// One project: checks the server, then shows its dashboards, the sign-in, or why it cannot connect.
struct ProjectView: View {
    let model: AppModel
    let project: Project

    enum Phase: Equatable {
        case checking
        case ready(String)
        case signedOut
        case notConnected(ProbeOutcome)
    }

    @State private var phase: Phase = .checking
    @State private var signingIn = false
    @State private var message: String?
    @Environment(\.webAuthenticationSession) private var webAuthenticationSession
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        content
            .navigationTitle(project.title)
            .navigationBarTitleDisplayMode(.inline)
            .task(id: project.id) { await check() }
            .onChange(of: scenePhase) { _, now in
                if now == .active, case .notConnected = phase {
                    Task { await check() }
                }
            }
    }

    @ViewBuilder private var content: some View {
        switch phase {
        case .checking:
            ProgressView("Opening \(project.title)")
        case .ready(let line):
            DashboardWebView(
                project: project,
                cookies: SessionCookie.cookies(from: line, origin: project.origin),
                onSignIn: { Task { await signIn() } },
                onSignedOut: {
                    model.forget(project)
                    phase = .signedOut
                })
                .id(line)
                .ignoresSafeArea(edges: .bottom)
        case .signedOut:
            SignInView(title: project.title, message: message ?? model.saveMessage, busy: signingIn) {
                Task { await signIn() }
            }
        case .notConnected(let outcome):
            NotConnectedView(outcome: outcome) {
                Task { await check() }
            }
        }
    }

    private func check() async {
        if case .ready = phase {} else { phase = .checking }
        let line = model.sessionLine(for: project)
        let outcome = await Probe.run(origin: project.origin, setCookieLine: line, session: model.probeSession)
        switch outcome {
        case .ok:
            phase = line.map(Phase.ready) ?? .signedOut
        case .signedOut:
            if line != nil { model.forget(project) }
            phase = .signedOut
        case .noNetwork, .privateNetworkOff, .serverDown:
            phase = .notConnected(outcome)
        }
    }

    /// The sign-in sheet this app opens; its callback is the only way a sign-in comes back.
    private func signIn() async {
        guard !signingIn else { return }
        signingIn = true
        defer { signingIn = false }
        let request = AppSignIn.start(origin: project.origin)
        do {
            let callback = try await webAuthenticationSession.authenticate(
                using: request.url,
                callbackURLScheme: AppSignIn.callbackScheme,
                preferredBrowserSession: .ephemeral)
            let code = try AppSignIn.code(fromCallback: callback, expected: request.state)
            let answer = try await AppSignIn.exchange(
                origin: project.origin, code: code, verifier: request.pkce.verifier, session: model.tokenSession)
            model.signedIn(project, line: answer.setCookieLine)
            message = nil
            phase = .ready(answer.setCookieLine)
        } catch let error as SignInError {
            message = error.message
            phase = .signedOut
        } catch let error as ASWebAuthenticationSessionError where error.code == .canceledLogin {
            message = nil
            phase = .signedOut
        } catch {
            message = SignInError.badCallback.message
            phase = .signedOut
        }
    }
}
