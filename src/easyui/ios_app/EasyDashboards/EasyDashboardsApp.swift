import SwiftUI

/// "Dashboards": one app for every project the owner lists, built on the owner's Mac.
@main
struct EasyDashboardsApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView(model: model)
        }
    }
}

/// Locked or not, and a plain cover whenever the app is not in front (so the app switcher's picture
/// never shows the numbers) and, on the way back, until the app has decided whether to lock.
struct RootView: View {
    let model: AppModel
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            if model.locked {
                LockView(model: model)
            } else {
                ProjectListView(model: model)
            }
            if scenePhase != .active || model.away {
                PrivacyCover()
            }
        }
        .onChange(of: scenePhase) { _, phase in
            model.phaseChanged(phase)
        }
    }
}

struct PrivacyCover: View {
    var body: some View {
        ZStack {
            Color(uiColor: .systemBackground).ignoresSafeArea()
            Text(AppModel.appName)
                .font(.largeTitle.weight(.semibold))
                .foregroundStyle(.secondary)
        }
        .accessibilityHidden(true)
    }
}
