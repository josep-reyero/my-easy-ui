import SwiftUI

/// Tailscale off, no network, or the server not answering, with [Try again]. The app also tries again
/// by itself when it comes back to the front.
struct NotConnectedView: View {
    let outcome: ProbeOutcome
    let retry: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: outcome == .serverDown ? "exclamationmark.triangle" : "network.slash")
                .font(.largeTitle)
                .foregroundStyle(.secondary)
            Text(outcome.message ?? "")
                .multilineTextAlignment(.center)
            Button("Try again", action: retry)
                .buttonStyle(.borderedProminent)
        }
        .padding(24)
    }
}
