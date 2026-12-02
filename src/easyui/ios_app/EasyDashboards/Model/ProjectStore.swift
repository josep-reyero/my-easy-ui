import Foundation

/// The project list, read from `Projects.json` in the app bundle at every launch.
///
/// The file is written on the Mac by `easy-ui ios build` (`{"projects": [{"origin", "title", ...}]}`;
/// a bare list is read too). It is read-only here: an entry the origin rules refuse is skipped, and
/// so is a second entry for the same origin. The only thing the app keeps in UserDefaults is the id of
/// the project opened last.
enum ProjectStore {
    static let fileName = "Projects"
    static let maxProjects = 50
    static let lastOpenedKey = "lastOpenedProject"

    struct List: Equatable, Sendable {
        var projects: [Project]
        var skipped: Int
    }

    private struct Lenient: Decodable {
        let project: Project?

        init(from decoder: Decoder) throws {
            project = try? Project(from: decoder)
        }
    }

    private struct Wrapped: Decodable {
        let projects: [Lenient]
    }

    static func decode(_ data: Data) -> List {
        let decoder = JSONDecoder()
        let entries: [Lenient]
        if let wrapped = try? decoder.decode(Wrapped.self, from: data) {
            entries = wrapped.projects
        } else if let bare = try? decoder.decode([Lenient].self, from: data) {
            entries = bare
        } else {
            return List(projects: [], skipped: 0)
        }
        var seen = Set<URL>()
        var projects: [Project] = []
        var skipped = 0
        for entry in entries {
            guard let project = entry.project, !seen.contains(project.origin), projects.count < maxProjects else {
                skipped += 1
                continue
            }
            seen.insert(project.origin)
            projects.append(project)
        }
        return List(projects: projects, skipped: skipped)
    }

    static func load(bundle: Bundle = .main) -> List {
        guard let url = bundle.url(forResource: fileName, withExtension: "json"),
              let data = try? Data(contentsOf: url) else {
            return List(projects: [], skipped: 0)
        }
        return decode(data)
    }

    static func lastOpened(in defaults: UserDefaults = .standard) -> UUID? {
        defaults.string(forKey: lastOpenedKey).flatMap(UUID.init(uuidString:))
    }

    static func setLastOpened(_ id: UUID?, in defaults: UserDefaults = .standard) {
        if let id {
            defaults.set(id.uuidString, forKey: lastOpenedKey)
        } else {
            defaults.removeObject(forKey: lastOpenedKey)
        }
    }
}
