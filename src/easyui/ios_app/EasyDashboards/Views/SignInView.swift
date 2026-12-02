import SwiftUI

/// "Sign in to <title>": opens the system sign-in sheet, where the passkey and Allow happen.
struct SignInView: View {
    let title: String
    let message: String?
    let busy: Bool
    let signIn: () -> Void

    var body: some View {
        VStack(spacing: 16) {
            Text("Sign in to \(title)")
                .font(.title2.weight(.semibold))
                .multilineTextAlignment(.center)
            if let message {
                Text(message)
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.secondary)
            }
            Button("Sign in", action: signIn)
                .buttonStyle(.borderedProminent)
                .disabled(busy)
        }
        .padding(24)
    }
}
