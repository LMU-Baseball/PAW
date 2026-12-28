"""Built on the Bluff's Week Plan tab: what coaches and pitchers see,
and who can tick boxes. Throwaway SQLite app DB; sandboxed player ids."""
import json
from datetime import date, timedelta

import pytest
from dash import html
from flask_login import login_user

from app import create_app
from app.auth.models import User
from app.dashboards.splash_report.tabs import program
from app.data import pitching_program as P
from app.extensions import db
from config import Config

PID, OTHER = 9101, 9102


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("PAW_MAIL_BACKEND", raising=False)

    class T(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    app = create_app(T)
    with app.app_context():
        for email, role, tid in (("coach@lmu.edu", "coach", None), ("p@lmu.edu", "player", PID),
                                 ("o@lmu.edu", "player", OTHER)):
            u = User(email=email, name=role.title(), role=role, trackman_id=tid,
                     player_type="pitcher" if role == "player" else None)
            u.set_password("password123")
            db.session.add(u)
        db.session.commit()
        P.build_program(PID, P.monday_of(date.today()), 5)
    return app


def _as(server, email, fn):
    with server.app_context(), server.test_request_context("/dash/splash_report/"):
        login_user(User.query.filter_by(email=email).one())
        return fn()


def test_who_can_fill_in_a_checklist(server):
    assert _as(server, "coach@lmu.edu", lambda: program.can_log(PID))
    assert _as(server, "p@lmu.edu", lambda: program.can_log(PID))
    assert not _as(server, "o@lmu.edu", lambda: program.can_log(PID))


def test_the_pitching_grid_programs_the_week_so_no_build_or_day_type_tools(server):
    """2026-12-28 coaches: the Pitching Grid replaces Build program and the
    day-type dropdowns, for coaches too."""
    for email, is_coach in (("coach@lmu.edu", True), ("p@lmu.edu", False)):
        page = str(_as(server, email, lambda c=is_coach: html.Div(program.panels(PID, is_coach=c))))
        for gone in ("prog-tpl-items", "prog-build", "prog-day-set", "prog-day-template",
                     "prog-day-save", "Edit this day"):
            assert gone not in page, (email, gone)
        assert "prog-calendar" in page and "/pitching-grid/" in page
        assert "Prev week" in page and "Next week" in page and "month" not in page.lower()
        assert program.LOW_DAY_NOTE in page


def test_week_plan_shows_one_week_monday_to_sunday(server):
    with server.app_context(), server.test_request_context():
        out = str(program.calendar_view(PID, "2027-02-03", "2027-02-10"))
    assert "Week of Feb 1 – 7, 2027" in out
    assert out.count("'type': 'prog-cell'") == 7
    assert "'date': '2027-02-01'" in out and "'date': '2027-02-07'" in out
    assert program.week_of(date(2027, 2, 3)) == date(2027, 2, 1)
    with server.app_context(), server.test_request_context():
        assert "Week of Dec 28 – Jan 3, 2027" in str(program.calendar_view(PID, "2026-12-30",
                                                                          "2026-12-30"))


def test_calendar_shows_day_types_work_and_progress(server):
    monday = P.monday_of(date.today())
    with server.app_context():
        mon = P.checklist(PID, monday)
        P.toggle_box(PID, monday, mon["sections"]["Throw"][0]["keys"][0])
    out = str(_as(server, "p@lmu.edu", lambda: program.calendar_view(
        PID, monday.isoformat(), monday.isoformat())))
    assert "High" in out and "WB Velo" not in out and P.SPRINT_TEST in out
    assert "8%" in out  # 1 of 12 boxes


def test_other_pitchers_see_a_read_only_checklist(server):
    today = P.monday_of(date.today()).isoformat()
    own = _as(server, "p@lmu.edu", lambda: program.day_view(PID, today, is_coach=False))
    other = _as(server, "o@lmu.edu", lambda: program.day_view(PID, today, is_coach=False))

    def boxes(tree):
        found = []

        def walk(node):
            if getattr(node, "id", None) and isinstance(node.id, dict) and \
                    node.id.get("type") in ("prog-box", "prog-arm"):
                found.append(node)
            kids = getattr(node, "children", None)
            for k in kids if isinstance(kids, list) else [kids]:
                if k is not None and not isinstance(k, str):
                    walk(k)
        walk(tree)
        return found
    assert boxes(own) and not any(b.disabled for b in boxes(own))
    assert boxes(other) and all(b.disabled for b in boxes(other))
    own_arm = _as(server, "p@lmu.edu", lambda: program.arm_panel(PID, today))
    other_arm = _as(server, "o@lmu.edu", lambda: program.arm_panel(PID, today))
    assert "How does your arm feel?" in str(own_arm)
    assert boxes(own_arm) and not any(b.disabled for b in boxes(own_arm))
    assert all(b.disabled for b in boxes(other_arm))


def test_nothing_planned_day_opens_nothing_for_anyone(server):
    later = (date.today() + timedelta(weeks=20)).isoformat()
    assert _as(server, "coach@lmu.edu", lambda: program.day_view(PID, later, is_coach=True)) is None
    assert _as(server, "p@lmu.edu", lambda: program.day_view(PID, later, is_coach=False)) is None


def _client(server, email):
    c = server.test_client()
    c.post("/login", data={"email": email, "password": "password123"})
    return c


def _tick(client, key, day):
    deps = client.get("/dash/splash_report/_dash-dependencies").get_json()
    cb = next(d for d in deps if any('"prog-box"' in i["id"] for i in d["inputs"]))
    box_id = {"key": key, "type": "prog-box"}
    body = {"output": cb["output"],
            "outputs": [{"id": "prog-refresh", "property": "data"},
                        {"id": "prog-status", "property": "children"}],
            # Pattern-matching (ALL) inputs are sent as a list per input.
            "inputs": [[{"id": box_id, "property": "n_clicks", "value": 1}], []],
            "state": [{"id": "splash-player", "property": "value", "value": PID},
                      {"id": "prog-selected", "property": "data", "value": day},
                      {"id": "prog-refresh", "property": "data", "value": 0}],
            "changedPropIds": [json.dumps(box_id, separators=(",", ":")) + ".n_clicks"]}
    return client.post("/dash/splash_report/_dash-update-component", json=body)


def test_tick_goes_through_the_page_only_for_the_owner(server):
    day = P.monday_of(date.today()).isoformat()
    with server.app_context():
        key = P.checklist(PID, day)["sections"]["Throw"][0]["keys"][0]
    r = _tick(_client(server, "o@lmu.edu"), key, day)
    assert r.status_code == 200 and "Only this pitcher or a coach" in r.get_data(as_text=True)
    with server.app_context():
        assert P.read_log(PID, day)["checks"] == set()
    assert _tick(_client(server, "p@lmu.edu"), key, day).status_code == 200
    with server.app_context():
        assert P.read_log(PID, day)["checks"] == {key}


def test_every_section_is_its_own_tab_in_meeting_order(server):
    from app.dashboards.splash_report import layout
    assert [label for _, label in layout.TABS] == [
        "Week Plan", "Bullpen Scripts", "Build the Engine", "Gas Station", "Drill Package"]
    page = str(_as(server, "coach@lmu.edu", layout.serve_layout))
    for key, _ in layout.TABS:
        assert f"paw-tab-panel paw-tab-{key}" in page
    assert "paw-show-calendar" in page and "paw-tab-dayplan" not in page
    assert "paw-tab-goals" not in page and "paw-tab-workday" not in page
    assert "paw-hero" in page


def test_week_plan_drops_the_checklist_under_the_tapped_week(server):
    monday = P.monday_of(date.today())
    window = monday.isoformat()
    with server.app_context():
        P.set_arm_feel(PID, date.today(), 2)
    shut = str(_as(server, "p@lmu.edu", lambda: program.calendar_view(
        PID, window, monday.isoformat(), open_day=False)))
    assert "paw-week-drop" not in shut and "'type': 'prog-box'" not in shut
    opened = str(_as(server, "p@lmu.edu", lambda: program.calendar_view(
        PID, window, monday.isoformat(), open_day=True)))
    assert opened.count("paw-week-drop") == 1 and "'type': 'prog-box'" in opened
    # The checklist follows the week it belongs to: right after that Sunday.
    sunday = (monday + timedelta(days=6)).isoformat()
    assert opened.index(f"'date': '{sunday}'") < opened.index("paw-week-drop")
    page = str(_as(server, "p@lmu.edu", lambda: html.Div(program.panels(PID, is_coach=False))))
    assert "ARM FEEL" in page and "How does your arm feel?" in page


def test_off_days_and_empty_days_have_no_checklist(server):
    later = (date.today() + timedelta(weeks=20)).isoformat()
    assert _as(server, "p@lmu.edu", lambda: program.day_view(PID, later, is_coach=False)) is None
    with server.app_context():
        off = next(iso for iso, d in P.read_days(PID, P.monday_of(date.today()),
                                                  P.monday_of(date.today()) + timedelta(days=6)
                                                  ).items()
                   if P.get_template(d["template"], PID)["kind"] == "off")
    assert _as(server, "p@lmu.edu", lambda: program.day_view(PID, off, is_coach=False)) is None
    assert _as(server, "coach@lmu.edu", lambda: program.day_view(PID, off, is_coach=True)) is None


def _nav(client, cell_day, selected, is_open):
    deps = client.get("/dash/splash_report/_dash-dependencies").get_json()
    nav = next(d for d in deps if any('"prog-cell"' in i["id"] for i in d["inputs"]))
    assert "splash-tab.value" not in nav["output"]
    cell = {"date": cell_day, "type": "prog-cell"}
    outs = [o.rsplit(".", 1) for o in nav["output"].strip(".").split("...")]
    body = {"output": nav["output"],
            "outputs": [{"id": i.split("@")[0], "property": p} for i, p in outs],
            "inputs": [{"id": "splash-player", "property": "value", "value": PID},
                       [{"id": cell, "property": "n_clicks", "value": 1}],
                       *[{"id": i, "property": "n_clicks", "value": 0} for i in (
                           "prog-prev-day", "prog-next-day", "prog-close-day",
                           "prog-prev-weeks", "prog-next-weeks", "prog-today")]],
            "state": [{"id": "prog-selected", "property": "data", "value": selected},
                      {"id": "prog-window", "property": "data", "value": selected},
                      {"id": "prog-open", "property": "data", "value": is_open}],
            "changedPropIds": [json.dumps(cell, separators=(",", ":")) + ".n_clicks"]}
    return client.post("/dash/splash_report/_dash-update-component", json=body).get_json()


def test_tapping_a_day_opens_it_and_tapping_it_again_folds_it(server):
    import app.dashboards.splash_report.callbacks as cb_module  # noqa: F401
    c = _client(server, "p@lmu.edu")
    monday = P.monday_of(date.today())
    day, other = monday.isoformat(), (monday + timedelta(days=2)).isoformat()
    r = _nav(c, other, day, False)
    assert r["response"]["prog-selected"]["data"] == other
    assert r["response"]["prog-open"]["data"] is True
    r = _nav(c, day, day, True)
    assert r["response"]["prog-open"]["data"] is False
    assert "prog-selected" not in r["response"]


def test_day_nav_buttons_stay_on_the_page_when_no_day_is_open(server):
    """Dash skips the day-tap callback if any of its inputs is missing, so a
    folded day (or an Off day with no dropdown) used to freeze the calendar."""
    monday = P.monday_of(date.today()).isoformat()
    ids = ("prog-prev-day", "prog-next-day", "prog-close-day")
    for open_day in (True, False):
        out = str(_as(server, "p@lmu.edu", lambda o=open_day: program.calendar_view(
            PID, monday, monday, open_day=o)))
        assert all(out.count(f"id='{i}'") == 1 for i in ids), open_day
    later = (date.today() + timedelta(weeks=20)).isoformat()
    out = str(_as(server, "p@lmu.edu", lambda: program.calendar_view(
        PID, later, later, open_day=True)))
    assert all(out.count(f"id='{i}'") == 1 for i in ids)


def _post(client, input_id, value, states, prop="n_clicks"):
    deps = client.get("/dash/splash_report/_dash-dependencies").get_json()
    cb = next(d for d in deps if any(i["id"] == input_id for i in d["inputs"]))
    body = {"output": cb["output"],
            "outputs": [{"id": "prog-refresh", "property": "data"},
                        {"id": "prog-status", "property": "children"}],
            "inputs": [{"id": input_id, "property": prop, "value": value}],
            "state": states, "changedPropIds": [f"{input_id}.{prop}"]}
    return client.post("/dash/splash_report/_dash-update-component", json=body)


def test_old_build_and_day_type_callbacks_are_gone(server):
    import app.dashboards.splash_report.callbacks as cb_module  # noqa: F401
    deps = _client(server, "coach@lmu.edu").get("/dash/splash_report/_dash-dependencies").get_json()
    ids = {i["id"] for d in deps for i in d["inputs"]}
    assert not ids & {"prog-build", "prog-day-set", "prog-tpl-save", "prog-tpl-name"}


def test_arm_scale_reads_need_a_day_to_let_it_eat(server):
    today = date.today().isoformat()
    panel = str(_as(server, "p@lmu.edu", lambda: program.arm_panel(PID, today)))
    assert "need a day" in panel and "let it eat" in panel
    assert "Sore, tell coach" not in panel and "Great" not in panel and "= great" not in panel


def test_pitcher_explains_a_rating_and_hovering_it_shows_the_note(server):
    import app.dashboards.splash_report.callbacks as cb_module  # noqa: F401
    day = date.today().isoformat()
    states = [{"id": "splash-player", "property": "value", "value": PID},
              {"id": "prog-selected", "property": "data", "value": day},
              {"id": "prog-refresh", "property": "data", "value": 0}]
    r = _post(_client(server, "o@lmu.edu"), "prog-arm-note", "not mine", states, "value")
    assert "Only this pitcher or a coach" in r.get_data(as_text=True)
    r = _post(_client(server, "p@lmu.edu"), "prog-arm-note", "  tight  after the pen ", states,
              "value")
    assert "Note saved." in r.get_data(as_text=True)
    with server.app_context():
        P.set_arm_feel(PID, day, 4)
        assert P.read_log(PID, day)["arm_note"] == "tight after the pen"
    panel = _as(server, "p@lmu.edu", lambda: program.arm_panel(PID, day))
    rated = [b for b in panel.children[0].children[1].children if b.id["score"] == 4][0]
    assert rated.title == "tight after the pen"
    assert "tight after the pen" in str(panel.children[1])  # the trend dot's hover


def test_a_one_or_two_on_a_high_day_makes_it_a_low_day_right_away(server):
    import app.dashboards.splash_report.callbacks as cb_module  # noqa: F401
    tue = P.monday_of(date.today()) + timedelta(days=1)
    with server.app_context():
        assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == "High"
    states = [{"id": "splash-player", "property": "value", "value": PID},
              {"id": "prog-selected", "property": "data", "value": tue.isoformat()},
              {"id": "prog-refresh", "property": "data", "value": 0}]
    arm = {"score": 2, "type": "prog-arm"}
    c = _client(server, "p@lmu.edu")
    deps = c.get("/dash/splash_report/_dash-dependencies").get_json()
    cb = next(d for d in deps if any('"prog-arm"' in i["id"] for i in d["inputs"]))
    body = {"output": cb["output"],
            "outputs": [{"id": "prog-refresh", "property": "data"},
                        {"id": "prog-status", "property": "children"}],
            "inputs": [[], [{"id": arm, "property": "n_clicks", "value": 1}]],
            "state": states,
            "changedPropIds": [json.dumps(arm, separators=(",", ":")) + ".n_clicks"]}
    r = c.post("/dash/splash_report/_dash-update-component", json=body)
    assert "is now a low day (was High)" in r.get_data(as_text=True)
    with server.app_context():
        day = P.read_days(PID, tue, tue)[tue.isoformat()]
        assert (day["template"], day["low_from"], day["planned"]) == ("Recovery", "High", "High")
        assert P.checklist(PID, tue)["kind"] == "recovery"
    out = str(_as(server, "p@lmu.edu", lambda: program.day_view(PID, tue.isoformat(),
                                                               is_coach=False)))
    assert "Moved to a low day." in out


