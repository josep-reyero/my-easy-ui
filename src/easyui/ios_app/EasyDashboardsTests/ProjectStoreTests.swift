import XCTest
@testable import EasyDashboards

final class ProjectStoreTests: XCTestCase {
    func testReadsTheListWrittenByEasyUIIOSBuild() {
        let data = Data(##"""
        {"projects": [
          {"origin": "https://one.example.ts.net", "title": "My fitness", "accent": "#2F6FDF"},
          {"origin": "https://two.example.ts.net/", "title": "  Home  "}
        ]}
        """##.utf8)
        let list = ProjectStore.decode(data)
        XCTAssertEqual(list.skipped, 0)
        XCTAssertEqual(list.projects.map(\.origin.absoluteString),
                       ["https://one.example.ts.net", "https://two.example.ts.net"])
        XCTAssertEqual(list.projects.map(\.title), ["My fitness", "Home"])
        XCTAssertEqual(list.projects[0].accent, "#2f6fdf")
        XCTAssertNil(list.projects[1].accent)
    }

    func testABareListIsReadToo() {
        let list = ProjectStore.decode(Data(#"[{"origin": "https://one.example.ts.net", "title": "A"}]"#.utf8))
        XCTAssertEqual(list.projects.count, 1)
    }

    func testRefusedAndRepeatedOriginsAreSkipped() {
        let data = Data(#"""
        {"projects": [
          {"origin": "http://plain.example", "title": "no https"},
          {"origin": "https://one.example.ts.net/path", "title": "a path"},
          {"origin": "https://one.example.ts.net", "title": "first"},
          {"origin": "https://ONE.example.ts.net", "title": "again"},
          {"title": "no origin"}
        ]}
        """#.utf8)
        let list = ProjectStore.decode(data)
        XCTAssertEqual(list.projects.map(\.title), ["first"])
        XCTAssertEqual(list.skipped, 4)
    }

    func testIdsAreStableWithoutAnIdInTheFile() throws {
        let data = Data(#"{"projects": [{"origin": "https://one.example.ts.net", "title": "A"}]}"#.utf8)
        let first = try XCTUnwrap(ProjectStore.decode(data).projects.first)
        let again = try XCTUnwrap(ProjectStore.decode(data).projects.first)
        XCTAssertEqual(first.id, again.id)
        let given = UUID()
        let withID = Data(#"[{"id": "\#(given.uuidString)", "origin": "https://one.example.ts.net", "title": "A"}]"#.utf8)
        XCTAssertEqual(ProjectStore.decode(withID).projects.first?.id, given)
    }

    func testTitlesAreCleaned() throws {
        let long = String(repeating: "x", count: 200)
        let data = Data(#"[{"origin": "https://one.example.ts.net", "title": "\#(long)"}, {"origin": "https://two.example.ts.net", "title": ""}]"#.utf8)
        let list = ProjectStore.decode(data)
        XCTAssertEqual(list.projects[0].title.count, Project.maxTitle)
        XCTAssertEqual(list.projects[1].title, "two.example.ts.net")
    }

    func testNotJSONGivesNoProjects() {
        XCTAssertEqual(ProjectStore.decode(Data("nope".utf8)), ProjectStore.List(projects: [], skipped: 0))
    }

    func testTheBundledListReadsAndEveryOriginPassesTheRules() {
        let list = ProjectStore.load(bundle: .main)
        for project in list.projects {
            XCTAssertNotNil(OriginRules.origin(project.origin.absoluteString))
        }
        XCTAssertNotNil(Bundle.main.url(forResource: ProjectStore.fileName, withExtension: "json"))
    }

    func testLastOpenedIsTheOnlyThingKept() throws {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: "ProjectStoreTests"))
        defaults.removePersistentDomain(forName: "ProjectStoreTests")
        XCTAssertNil(ProjectStore.lastOpened(in: defaults))
        let id = UUID()
        ProjectStore.setLastOpened(id, in: defaults)
        XCTAssertEqual(ProjectStore.lastOpened(in: defaults), id)
        ProjectStore.setLastOpened(nil, in: defaults)
        XCTAssertNil(ProjectStore.lastOpened(in: defaults))
    }
}
