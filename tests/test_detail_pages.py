"""Pages for one thing (a workout): id controls, rows that link to another dashboard, menu: false and back:, and
chart zoom settings. The id comes from the address, so every value here is treated as hostile: it is checked by
kind, length and characters, and against its choices, and only ever bound as a parameter."""

from __future__ import annotations

import datetime as dt
import json
import warnings

import pytest
from conftest import DemoApp, run_cli_json

from easyui import bundle, compose, export, publish, spec
from easyui.demo import ACTIVITY_YAML, write_demo
from easyui.errors import ParamError, Refused

TODAY = dt.date(2026, 5, 1)

DETAIL = """\
spec: easy-ui/v1
title: Workout
menu: false
back: overview
params:
  activity:
    type: id
    kind: integer
    label: Workout
    choices: picks
queries:
  picks:
    sql: SELECT id, day FROM activities WHERE id = :activity OR id IN (SELECT id FROM activities ORDER BY id DESC LIMIT 5)
  one:
    sql: SELECT id, kind, distance_m FROM activities WHERE id = :activity
layout:
  - - type: controls
  - - type: stat
      title: Distance
      query: one
      value: distance_m
      format: distance
"""

LIST = """\
spec: easy-ui/v1
title: Overview
queries:
  recent:
    sql: SELECT id, day, kind FROM activities ORDER BY id DESC
layout:
  - - type: table
      title: Recent
      query: recent
      row_link: {dashboard: workout, set: {activity: id}}
      columns: [day, kind]
"""


def check(text: str, slug: str = "x"):
    return spec.check(text, slug=slug)


def errors_of(text: str, slug: str = "x") -> list[spec.Problem]:
    _dash, errors, _warnings = check(text, slug)
    return errors


# ---- the id control ------------------------------------------------------------------------------------------


def test_id_param_compiles_without_a_default():
    dash = spec.loads(DETAIL, slug="workout")
    c = spec.compile_dashboard(dash, today=TODAY)
    p = c["params"][0]
    assert p == {"name": "activity", "type": "id", "label": "Workout", "default": None, "kind": "integer",
                 "max_length": None, "choices": "picks"}
    assert c["menu"] is False and c["back"] == "overview"
    # The list's query is one the page may run (the control shows it), and it is not "unused".
    assert "picks" in c["queries"] and not any("picks" in w.message for w in dash.warnings)


@pytest.mark.parametrize("change, where, words", [
    ("    choices: picks\n", "params.activity.default", "has no default"),
    ("    kind: integer\n", "params.activity.kind", "is not known"),
    ("    choices: picks\n", "params.activity.choices", "not under queries"),
    ("    kind: integer\n", "params.activity.max_length", "only for kind: text"),
])
def test_id_param_mistakes(change, where, words):
    replacement = {
        "has no default": "    choices: picks\n    default: 3\n",
        "is not known": "    kind: uuid\n",
        "not under queries": "    choices: pics\n",
        "only for kind: text": "    kind: integer\n    max_length: 10\n",
    }[words]
    errs = errors_of(DETAIL.replace(change, replacement, 1))
    assert any(e.where == where and words in e.message for e in errs), [e.to_dict() for e in errs]


def test_text_id_max_length_is_bounded():
    base = DETAIL.replace("    kind: integer\n", "    kind: text\n    max_length: 500\n")
    assert any(e.where == "params.activity.max_length" for e in errors_of(base))
    ok = spec.loads(DETAIL.replace("    kind: integer\n", "    kind: text\n"), slug="w")
    assert ok.params["activity"].max_length == 64


INTEGER_ID = spec.Param(name="activity", type="id", label="Workout", default=None, kind="integer", choices="picks")
TEXT_ID = spec.Param(name="night", type="id", label="Night", default=None, kind="text", max_length=24)


@pytest.mark.parametrize("raw, want", [("42", 42), (42, 42), ("-7", -7), (None, None), ("", None)])
def test_integer_id_values(raw, want):
    assert spec.id_value(INTEGER_ID, raw) == want


@pytest.mark.parametrize("raw", [
    "42; DROP TABLE days", "1 OR 1=1", "1'--", "0x2a", "4 2", "1e3", "١٢", "9" * 17, 1.5, True, [], {"a": 1},
    "<img src=x onerror=alert(1)>", "42\x00", float("nan"),
])
def test_integer_id_refuses_anything_else(raw):
    with pytest.raises(ParamError) as e:
        spec.id_value(INTEGER_ID, raw)
    # The message never repeats what was sent.
    assert "DROP" not in e.value.message and "<img" not in e.value.message and e.value.code == "bad_param"


@pytest.mark.parametrize("raw", ["2026-03-14", "night:2026-03-14", "a_b.c-1", "x" * 24])
def test_text_id_values(raw):
    assert spec.id_value(TEXT_ID, raw) == raw


@pytest.mark.parametrize("raw", [
    "x" * 25, "a b", "a'b", 'a"b', "a;b", "a/b", "a%27", "<script>", "a\nb", "a\x00b", "é", "a=b", "a&b", 12, ["a"],
])
def test_text_id_refuses_other_characters_and_long_values(raw):
    with pytest.raises(ParamError):
        spec.id_value(TEXT_ID, raw)


# ---- links between dashboards ------------------------------------------------------------------------------


def test_row_link_and_column_link_compile():
    c = spec.compile_dashboard(spec.loads(LIST, slug="overview"), today=TODAY)
    table = c["layout"][0][0]
    assert table["row_link"] == {"dashboard": "workout", "set": {"activity": "id"}}
    assert table["columns"][0] == {"column": "day", "label": "day", "format": None, "link": None}
    col = LIST.replace("      row_link: {dashboard: workout, set: {activity: id}}\n", "").replace(
        "columns: [day, kind]", "columns: [{column: day, link: {dashboard: workout, set: {activity: id}}}, kind]")
    t2 = spec.compile_dashboard(spec.loads(col, slug="overview"), today=TODAY)["layout"][0][0]
    assert t2["row_link"] is None and t2["columns"][0]["link"] == {"dashboard": "workout", "set": {"activity": "id"}}


@pytest.mark.parametrize("value, words", [
    ("workout", "must be {dashboard"),
    ("{set: {activity: id}}", "no dashboard"),
    ("{dashboard: Work-Out, set: {activity: id}}", "not a dashboard's name"),
    ("{dashboard: workout}", "needs set:"),
    ("{dashboard: workout, set: {Activity: id}}", "not a control's name"),
    ("{dashboard: workout, set: {activity: [id]}}", "must be the name of a column"),
    ("{dashboard: workout, set: {activity: id}, open: tab}", "not a setting of a link"),
])
def test_link_shape_mistakes(value, words):
    errs = errors_of(LIST.replace("{dashboard: workout, set: {activity: id}}", value), "overview")
    assert any(words in e.message for e in errs), [e.message for e in errs]


def test_row_link_and_a_column_link_together_are_refused():
    both = LIST.replace("columns: [day, kind]", "columns: [{column: day, link: {dashboard: workout, set: {activity: id}}}]")
    assert any("two places to go" in e.message for e in errors_of(both, "overview"))


@pytest.mark.parametrize("bad, words", [("menu: hidden\n", "true or false"), ("back: Over view\n", "not a dashboard's name"),
                                        ("back: workout\n", "this same dashboard")])
def test_menu_and_back_mistakes(bad, words):
    text = DETAIL.replace("menu: false\nback: overview\n", bad)
    assert any(words in e.message for e in errors_of(text, "workout"))


def test_check_links_names_the_target_and_its_controls():
    detail = spec.loads(DETAIL, slug="workout")
    overview = spec.loads(LIST, slug="overview")
    assert spec.check_links(overview, {"overview": overview, "workout": detail}) == []
    missing = spec.check_links(overview, {"overview": overview, "workouts": detail})
    assert missing[0].where == "layout[0][0].row_link.dashboard" and missing[0].did_you_mean == "workouts"
    other = spec.loads(LIST.replace("set: {activity: id}", "set: {activty: id}"), slug="overview")
    errs = spec.check_links(other, {"overview": other, "workout": detail})
    assert errs[0].where == "layout[0][0].row_link.set.activty" and errs[0].did_you_mean == "activity"
    lonely = spec.check_links(detail, {"workout": detail})
    assert lonely[0].where == "back" and "overview" in lonely[0].message


# ---- the demo: a project table links to an app's dashboard -------------------------------------------------


@pytest.fixture
def detail_app(tmp_path, monkeypatch) -> DemoApp:
    made = write_demo(tmp_path, detail=True)
    app = DemoApp(tmp_path, made["app_dir"], made["data_home"], made["state_home"], made["db"])
    for k, v in app.env().items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(app.app_dir)
    app.build()
    return app


def test_composed_links_reach_an_app_dashboard(detail_app):
    comp = compose.compose(detail_app.config(), bundle_path=bundle.require_current(detail_app.config()))
    assert comp.ok, comp.errors()
    activity = comp.get("activity")
    assert activity.origin == "demo-moves" and activity.dashboard.menu is False


def test_validate_reports_a_wrong_link_in_the_file_it_is_in(detail_app):
    f = detail_app.app_dir / "ui" / "dashboards" / "activities.yaml"
    f.write_text(f.read_text().replace("set: {activity: id}", "set: {activity: idd}").replace(
        "dashboard: activity,", "dashboard: activty,"))
    code, data = run_cli_json("validate")
    assert code != 0
    errs = [e for d in data["dashboards"] for e in d["errors"]]
    assert any(e["file"] == "ui/dashboards/activities.yaml" and "activty" in e["problem"]
               and e.get("did_you_mean") == "activity" for e in errs), errs
    # Naming the file alone still checks its link against the project's dashboards.
    code, data = run_cli_json("validate", str(f))
    assert code != 0 and any("activty" in e["problem"] for d in data["dashboards"] for e in d["errors"])


def test_validate_reports_a_link_column_the_query_does_not_return(detail_app):
    f = detail_app.app_dir / "ui" / "dashboards" / "activities.yaml"
    f.write_text(f.read_text().replace("set: {activity: id}", "set: {activity: idd}"))
    code, data = run_cli_json("validate")
    errs = [e for d in data["dashboards"] for e in d["errors"]]
    assert code != 0 and any('column called "idd"' in e["problem"] and e.get("did_you_mean") == "id" for e in errs)


def test_publish_refuses_a_link_to_a_control_that_is_not_there(detail_app):
    app_file = detail_app.app_dir / "apps" / "demo_moves" / "dashboards" / "activity.yaml"
    app_file.write_text(ACTIVITY_YAML.replace("  activity:\n    type: id", "  workout:\n    type: id").replace(
        ":activity", ":workout"))
    with pytest.raises(Exception) as e:
        publish.publish(detail_app.config())
    assert "no control called" in json.dumps(getattr(e.value, "problems", None) or str(e.value))


def run(app, names, params):
    cfg = app.config()
    dash = compose.compose(cfg).get("activity").dashboard
    return spec.run_queries(dash, names, params, bundle_path=bundle.require_current(cfg), today=TODAY)


def test_a_known_id_shows_its_rows(detail_app):
    out = run(detail_app, ["summary", "activity_list"], {"activity": "3"})
    assert "unknown" not in out
    assert len(out["results"]["summary"]["rows"]) == 1
    assert 3 in [r[0] for r in out["results"]["activity_list"]["rows"]]


def test_an_id_that_is_not_among_its_choices_is_not_found(detail_app):
    out = run(detail_app, ["summary", "heart"], {"activity": "999999"})
    assert out["unknown"] == ["activity"]
    # The page's queries ran as if none had been chosen.
    assert out["results"]["summary"]["rows"] == [] and out["results"]["heart"]["rows"] == []


@pytest.mark.parametrize("raw", ["3 OR 1=1", "3; DROP TABLE moves_samples", "3' --", "x" * 300, "<b>3</b>", 3.5,
                                 ["3"], {"$gt": 0}, True])
def test_hostile_ids_never_reach_a_query(detail_app, raw):
    with pytest.raises(ParamError):
        run(detail_app, ["summary"], {"activity": raw})
    # The data is untouched.
    out = run(detail_app, ["summary"], {"activity": 3})
    assert len(out["results"]["summary"]["rows"]) == 1


def test_an_absent_id_is_null(detail_app):
    out = run(detail_app, ["summary", "activity_list"], {})
    assert out["results"]["summary"]["rows"] == []
    assert len(out["results"]["activity_list"]["rows"]) == 30  # the list still offers the recent ones


# ---- the server -------------------------------------------------------------------------------------------


@pytest.fixture
def api(detail_app):
    from argon2 import PasswordHasher, Type
    from starlette.testclient import TestClient

    from easyui import auth, server
    from easyui.publish import PublishedSource

    cfg = detail_app.config()
    publish.publish(cfg)
    auth._hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1, hash_len=16, salt_len=16, type=Type.ID)
    auth.set_password(cfg.state.auth, "correct horse battery staple")
    app = server.create_app(cfg, server.ServerSettings(local_port=80), source=PublishedSource(cfg))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = TestClient(app, base_url="http://localhost")
    r = c.post("/api/login", json={"password": "correct horse battery staple"}, headers={"origin": "http://localhost"})
    assert r.status_code == 200, r.text
    return c


def q(c, params, names=("summary",)):
    return c.post("/api/query", json={"dashboard": "activity", "queries": list(names), "params": params},
                  headers={"origin": "http://localhost"})


def test_the_menu_flag_reaches_the_page(api):
    items = {d["slug"]: d for d in api.get("/api/dashboards").json()}
    assert items["activity"]["menu"] is False and items["overview"]["menu"] is True
    compiled = api.get("/api/dashboards/activity").json()
    assert compiled["menu"] is False and compiled["back"] == "activities"
    assert compiled["params"][0]["type"] == "id" and "sql" not in json.dumps(compiled).lower().replace("_sql", "")
    table = api.get("/api/dashboards/activities").json()["layout"][1][0]
    assert table["row_link"] == {"dashboard": "activity", "set": {"activity": "id"}}


def test_api_ids(api):
    ok = q(api, {"activity": "3"})
    assert ok.status_code == 200 and len(ok.json()["results"]["summary"]["rows"]) == 1
    gone = q(api, {"activity": "424242"})
    assert gone.status_code == 200 and gone.json()["unknown"] == ["activity"]
    for bad in ["3 OR 1=1", "3;DELETE FROM activities", "1" * 40, "<script>alert(1)</script>", "3%00"]:
        r = q(api, {"activity": bad})
        assert r.status_code == 400 and r.json()["error"]["code"] == "bad_param", bad
        assert "<script>" not in r.text and "DELETE" not in r.text
    r = q(api, {"activity": 3, "activity_list": "x"})
    assert r.status_code == 400  # only the dashboard's own controls


# ---- exports and pictures ---------------------------------------------------------------------------------


def test_a_shared_copy_has_no_links_and_no_list_of_choices(detail_app, tmp_path):
    publish.publish(detail_app.config())
    payload, visible = export.build_payload(detail_app.config(), dashboards=["activities", "activity"],
                                            values={("activity", "activity"): "3"},
                                            source=publish.PublishedSource(detail_app.config()), today=TODAY)
    table = payload["specs"]["activities"]["layout"][1][0]
    assert table["row_link"] is None
    # The id column of the list is not in the copy: only what the table shows.
    assert "id" not in payload["data"]["activities"]["results"]["recent"]["columns"]
    activity = payload["specs"]["activity"]
    assert activity["params"][0]["choices"] is None and "activity_list" not in payload["data"]["activity"]["results"]
    assert payload["data"]["activity"]["values"]["activity"] == 3
    assert {d["slug"]: d["menu"] for d in payload["dashboards"]} == {"activities": True, "activity": False}


def test_a_copy_of_an_id_that_is_not_there_is_refused(detail_app):
    publish.publish(detail_app.config())
    with pytest.raises(Refused) as e:
        export.build_payload(detail_app.config(), dashboards=["activity"], values={(None, "activity"): "424242"},
                             source=publish.PublishedSource(detail_app.config()), today=TODAY)
    assert e.value.code == "export_unknown_id"


# ---- zoom settings ----------------------------------------------------------------------------------------


ZOOM = """\
spec: easy-ui/v1
title: Z
queries:
  q:
    sql: SELECT day, steps FROM days
layout:
  - - type: line
      title: Steps
      query: q
      x: day
      y: steps
    - type: bar
      title: Steps
      query: q
      x: day
      y: steps
      zoom: false
"""


def test_zoom_is_on_unless_switched_off():
    row = spec.compile_dashboard(spec.loads(ZOOM, slug="z"), today=TODAY)["layout"][0]
    assert row[0]["zoom"] is True and row[1]["zoom"] is False
    assert any("true or false" in e.message for e in errors_of(ZOOM.replace("zoom: false", "zoom: 'off'")))
    assert "zoom" not in spec.COMPONENTS["table"]["settings"] and "zoom" in spec.COMPONENTS["timeline"]["settings"]
