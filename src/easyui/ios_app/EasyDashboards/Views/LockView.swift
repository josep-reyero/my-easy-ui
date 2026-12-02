import SwiftUI

/// Shown at launch when a sign-in is saved, and after 5 minutes away. Unlocking asks for Face ID.
struct LockView: View {
    let model: AppModel

    var body: some View {
        VStack(spacing: 16) {
            Image(systemName: "lock.fill")
                .font(.largeTitle)
                .foregroundStyle(.secondary)
            Text("\(AppModel.appName) is locked")
                .font(.title2.weight(.semibold))
            if let message = model.unlockMessage {
                Text(message)
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.secondary)
            }
            Button("Unlock") {
                Task { await model.unlock() }
            }
            .buttonStyle(.borderedProminent)
        }
        .padding(24)
        .task { await model.unlock() }
    }
}
