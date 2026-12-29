"""Pitcher programs (Built on the Bluff's Day Plan & Calendar): the A/B week
pattern, per-pitcher days and templates, ticks and arm feel. Throwaway
SQLite app DB."""
from datetime import date, timedelta

import pytest

from app import create_app
from app.data import pitching_program as P
from app.extensions import db
from config import Config

PID, OTHER = 9001, 9002
MON = date(2026, 12, 7)


@pytest.fixture
def app(tmp_path):
    class T(Config):
        TESTING = True
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    application = create_app(T)
    with application.app_context():
        yield application


def _types(days, first, n):
    return [days[(first + timedelta(days=i)).isoformat()]["template"] for i in range(n)]


def test_build_lays_down_a_and_b_weeks_like_the_mockup(app):
    assert P.build_program(PID, MON + timedelta(days=2), 5) == 35
    days = P.read_days(PID, MON, MON + timedelta(days=34))
    assert _types(days, MON, 7) == ["Moderate", "High", "Recovery", "Moderate",
                                    "High", "Recovery", "Off"]
    assert _types(days, MON + timedelta(days=7), 7) == ["Moderate", "Recovery", "High",
                                                        "Recovery", "Moderate", "Recovery", "Off"]
    assert days["2026-12-08"]["work"] == [P.SPRINT_TEST, P.LIFT_A]
    assert days["2026-12-22"]["work"] == [P.SPRINT_PLYO, P.LIFT_A]
    assert days["2027-01-05"]["work"] == [P.SPRINT_TEST, P.LIFT_A]
    assert days["2026-12-14"]["work"] == [P.SPRINT_PLYO, P.LIFT_B]
    assert {d["week_type"] for iso, d in days.items() if iso < "2026-12-14"} == {"A"}
    assert P.week_number(PID, "2027-01-06") == 5


def test_programs_run_past_five_weeks_and_differ_by_pitcher(app):
    P.build_program(PID, MON, 12)
    P.build_program(OTHER, MON, 2, first_week="B")
    assert P.program_end(PID) == MON + timedelta(days=83)
    assert P.read_days(OTHER, MON, MON)[MON.isoformat()]["template"] == "Moderate"
    assert P.read_days(OTHER, MON + timedelta(days=2), MON + timedelta(days=2))[
        "2026-12-09"]["template"] == "High"
    assert P.read_days(PID, "2026-12-09", "2026-12-09")["2026-12-09"]["template"] == "Recovery"


def test_extending_later_keeps_week_numbers_and_sprint_test_cadence(app):
    P.build_program(PID, MON, 4)
    P.build_program(PID, MON + timedelta(weeks=4), 2)
    assert P.week_number(PID, MON + timedelta(weeks=4)) == 5
    assert P.read_days(PID, "2027-01-05", "2027-01-05")["2027-01-05"]["work"][0] == P.SPRINT_TEST


def test_coach_changes_one_day(app):
    P.build_program(PID, MON, 1)
    P.save_day(PID, MON, "High", "Sprint test\n\nLift A", note="Extra long toss")
    d = P.read_days(PID, MON, MON)[MON.isoformat()]
    assert (d["template"], d["work"], d["note"], d["week_type"]) == \
        ("High", ["Sprint test", "Lift A"], "Extra long toss", "A")
    P.clear_day(PID, MON)
    assert P.checklist(PID, MON) is None


def test_checklist_counts_color_boxes_drills_and_work_lines(app):
    P.build_program(PID, MON, 1)
    mon = P.checklist(PID, MON)
    assert mon["kind"] == "moderate" and list(mon["sections"]) == ["Throw"]
    assert mon["total"] == 13  # the mockup's 12 boxes plus hold runners
    tue = P.checklist(PID, MON + timedelta(days=1))
    assert tue["sections"][P.WORK_SECTION][0]["title"] == P.SPRINT_TEST
    assert tue["total"] == 10 + 2


def test_ticks_arm_feel_and_progress(app):
    P.build_program(PID, MON, 1)
    drill = P.checklist(PID, MON)["sections"]["Throw"][2]
    assert drill["keys"] == [f"{drill['id']}:Blue", f"{drill['id']}:Red"]
    assert P.toggle_box(PID, MON, drill["keys"][0]) is True
    P.toggle_box(PID, MON, drill["keys"][1])
    assert P.toggle_box(PID, MON, drill["keys"][1]) is False
    P.set_arm_feel(PID, MON, 4)
    log = P.read_log(PID, MON)
    assert log["arm_feel"] == 4 and log["checks"] == {drill["keys"][0]}
    P.set_arm_feel(PID, MON, 4)
    assert P.read_log(PID, MON)["arm_feel"] is None
    with pytest.raises(ValueError):
        P.set_arm_feel(PID, MON, 7)
    prog = P.progress(PID, MON, MON + timedelta(days=6))
    assert prog[MON.isoformat()] == (1, 13) and prog["2026-12-13"] == (0, 0)


def test_team_template_edit_applies_to_all_and_pitcher_copy_only_to_them(app):
    P.build_program(PID, MON, 1)
    P.build_program(OTHER, MON, 1)
    team = P.get_template("Recovery")
    P.save_template("Recovery", "recovery", team["items"][:2], updated_by=1)
    assert len(P.get_template("Recovery", PID)["items"]) == 2
    P.save_template("Recovery", "recovery",
                    [{"title": "Long walk", "boxes": "AM, PM"}], player_id=PID)
    mine = P.get_template("Recovery", PID)
    assert mine["custom_for_player"] and mine["items"][0]["boxes"] == ["AM", "PM"]
    assert len(P.get_template("Recovery", OTHER)["items"]) == 2
    P.remove_player_template("Recovery", PID)
    assert len(P.get_template("Recovery", PID)["items"]) == 2


def test_editing_a_template_keeps_old_ticks_on_the_same_item(app):
    P.build_program(PID, MON, 1)
    items = P.get_template("Moderate")["items"]
    catch = next(i for i in items if i["title"] == "Catch play")
    P.toggle_box(PID, MON, catch["id"])
    P.save_template("Moderate", "moderate", [i for i in items if i["title"] != "Warm-up"])
    done, total = P.progress(PID, MON, MON)[MON.isoformat()]
    assert (done, total) == (1, 12)


def test_new_template_and_blank_rows_dropped(app):
    P.save_template("Bullpen", "velo", [{"title": "Pen", "section": ""}, {"title": "  "}])
    assert "Bullpen" in P.template_names()
    (item,) = P.get_template("Bullpen")["items"]
    assert item["section"] == "Throw" and item["id"]
    with pytest.raises(ValueError):
        P.save_template("Bad", "nope", [])


def test_arm_feel_between_for_the_weekly_email(app):
    P.set_arm_feel(PID, MON, 2)
    P.set_arm_feel(OTHER, MON + timedelta(days=1), 5)
    P.set_arm_feel(OTHER, MON + timedelta(days=9), 3)
    rows = P.arm_feel_between(MON, MON + timedelta(days=6))
    assert [(r["player_id"], r["arm_feel"]) for r in rows] == [(PID, 2), (OTHER, 5)]


def test_create_all_twice_keeps_rows(app):
    P.build_program(PID, MON, 1)
    db.create_all()
    db.create_all()
    assert len(P.read_days(PID, MON, MON + timedelta(days=6))) == 7


def test_high_is_the_generic_default_and_velo_options_stay_pickable(app):
    assert P.KIND_LABELS["velo"] == "High"
    names = P.template_names()
    assert {"High", "WB Velo", "Plyo Velo"} <= set(names)
    assert all(P.get_template(n)["kind"] == "velo" for n in ("High", "WB Velo", "Plyo Velo"))
    assert "Velo work (water bag or plyo)" in [i["title"] for i in P.get_template("High")["items"]]
    assert "Water bag velo work" in [i["title"] for i in P.get_template("WB Velo")["items"]]


def test_days_planned_as_a_velo_option_keep_that_list_and_ticks(app):
    P.save_day(PID, MON, "WB Velo", [])
    first = P.get_template("WB Velo")["items"][0]
    P.toggle_box(PID, MON, first["id"])
    day = P.checklist(PID, MON)
    assert day["template"] == "WB Velo" and day["kind"] == "velo"
    assert "Water bag velo work" in [i["title"] for i in day["sections"]["Throw"]]
    assert P.progress(PID, MON, MON)[MON.isoformat()][0] == 1


def test_a_coach_saved_checklist_wins_over_the_built_in_list(app):
    for name in ("Moderate", "Recovery", "Plyo Velo"):
        P.save_template(name, P.get_template(name)["kind"], [{"title": f"Our own {name}"}])
    P.save_day(PID, MON, "Recovery", [])
    assert [i["title"] for i in P.checklist(PID, MON)["sections"]["Throw"]] == ["Our own Recovery"]
    assert [i["title"] for i in P.get_template("Moderate")["items"]] == ["Our own Moderate"]
    assert [i["title"] for i in P.get_template("Plyo Velo")["items"]] == ["Our own Plyo Velo"]


# --- 2026-12-28: auto low day and the arm-feel note ---

def test_low_rating_lowers_only_moderate_and_high_days_and_nothing_turns_it_back(app):
    P.build_program(PID, MON, 1)
    tue, wed, sun = MON + timedelta(days=1), MON + timedelta(days=2), MON + timedelta(days=6)
    assert P.set_arm_feel(PID, tue, 1) == "High"
    assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == P.LOW_DAY_TEMPLATE
    # A 3+ afterwards does not turn it back: still an open question with the coaches.
    assert P.set_arm_feel(PID, tue, 4) is None
    assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == P.LOW_DAY_TEMPLATE
    assert P.set_arm_feel(PID, MON, 3) is None  # a 3 on a Moderate day changes nothing
    assert P.read_days(PID, MON, MON)[MON.isoformat()]["template"] == "Moderate"
    assert P.set_arm_feel(PID, wed, 2) is None  # already a Recovery day
    assert P.set_arm_feel(PID, sun, 1) is None  # Off stays Off
    assert P.read_days(PID, sun, sun)[sun.isoformat()]["template"] == "Off"
    assert P.set_arm_feel(PID, MON + timedelta(days=20), 1) is None  # nothing planned


def test_a_coach_replanning_a_lowered_day_wins(app):
    P.build_program(PID, MON, 1)
    tue = MON + timedelta(days=1)
    P.set_arm_feel(PID, tue, 2)
    P.save_day(PID, tue, "Off", [])
    assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == "Off"
    P.save_day(PID, tue, "Moderate", [])
    assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == P.LOW_DAY_TEMPLATE


def test_arm_note_is_trimmed_capped_and_clearable(app):
    assert P.set_arm_note(PID, MON, "  a bit   tight ") == "a bit tight"
    assert P.read_log(PID, MON)["arm_note"] == "a bit tight"
    assert P.arm_notes(PID, MON, MON) == {MON.isoformat(): "a bit tight"}
    assert len(P.set_arm_note(PID, MON, "x" * 900)) == P.ARM_NOTE_MAX
    P.set_arm_note(PID, MON, "")
    assert P.read_log(PID, MON)["arm_note"] == "" and P.arm_notes(PID, MON, MON) == {}


def test_new_log_columns_are_added_to_an_existing_table(app, tmp_path):
    from sqlalchemy import create_engine, inspect, text
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE program_logs (player_id BIGINT, day DATE, arm_feel SMALLINT,"
                       " checks TEXT, updated_at DATETIME, updated_by INTEGER)"))
        c.execute(text("INSERT INTO program_logs VALUES (1, '2026-12-01', 4, '[]', NULL, NULL)"))
    P.ensure_columns(eng)
    P.ensure_columns(eng)  # twice is fine
    cols = {c["name"] for c in inspect(eng).get_columns("program_logs")}
    assert {"arm_note", "low_from"} <= cols
    with eng.connect() as c:
        assert c.execute(text("SELECT arm_feel FROM program_logs")).scalar() == 4
