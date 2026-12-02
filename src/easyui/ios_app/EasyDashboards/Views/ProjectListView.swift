import SwiftUI

/// The projects, or straight into the only one. The renewal notice sits under the list.
struct ProjectListView: View {
    let model: AppModel
    @State private var path: [Project] = []
    @State private var restored = false

    var body: some View {
        if model.projects.count == 1, let only = model.projects.first {
            ProjectView(model: model, project: only)
                .safeAreaInset(edge: .bottom) { NoticeBar(text: model.notice) }
        } else {
            NavigationStack(path: $path) {
                List {
                    if model.projects.isEmpty {
                        Section {
                            Text("No projects yet")
                                .font(.headline)
                            Text("Ask your agent to add your dashboards' address with easy-ui ios projects add, then to install the app again.")
                                .foregroundStyle(.secondary)
                        }
                    } else {
                        Section {
                            ForEach(model.projects) { project in
                                NavigationLink(value: project) {
                                    ProjectRow(project: project)
                                }
                            }
                        } footer: {
                            if let notice = model.notice { Text(notice) }
                        }
                    }
                }
                .navigationTitle(AppModel.appName)
                .navigationDestination(for: Project.self) { project in
                    ProjectView(model: model, project: project)
                        .onAppear { ProjectStore.setLastOpened(project.id) }
                }
            }
            .onAppear(perform: restoreLastOpened)
        }
    }

    private func restoreLastOpened() {
        guard !restored else { return }
        restored = true
        if let id = ProjectStore.lastOpened(), let project = model.projects.first(where: { $0.id == id }) {
            path = [project]
        }
    }
}

struct ProjectRow: View {
    let project: Project

    var body: some View {
        HStack(spacing: 12) {
            Circle()
                .fill(Color(hex: project.accent) ?? .accentColor)
                .frame(width: 12, height: 12)
            VStack(alignment: .leading, spacing: 2) {
                Text(project.title)
                Text(project.origin.host ?? "")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
    }
}

struct NoticeBar: View {
    let text: String?

    var body: some View {
        if let text {
            Text(text)
                .font(.footnote)
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity)
                .background(.bar)
        }
    }
}

extension Color {
    /// A colour from `#rrggbb` or `#rgb`, or nil.
    init?(hex: String?) {
        guard let hex = hex.flatMap(Project.cleanAccent) else { return nil }
        var digits = String(hex.dropFirst())
        if digits.count == 3 { digits = digits.map { "\($0)\($0)" }.joined() }
        guard let value = UInt32(digits, radix: 16) else { return nil }
        self.init(red: Double((value >> 16) & 0xFF) / 255,
                  green: Double((value >> 8) & 0xFF) / 255,
                  blue: Double(value & 0xFF) / 255)
    }
}
