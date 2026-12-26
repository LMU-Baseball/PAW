"""Live Bullpens: storage, summaries, the page and its save path.

Everything here runs against a throwaway SQLite file (the module's SQL is
kept portable for exactly this), never the shared database."""
import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from app import create_app
from app.data import live_bullpen as LB
from config import Config

PID = 424242
DAY = "2026-12-14"


@pytest.fixture
def engine(tmp_path, monkeypatch):
    eng = create_engine("sqlite:///" + str(tmp_path / "lb.db").replace("\\", "/"))
    monkeypatch.setattr(LB, "_engine", lambda: eng)
    monkeypatch.setattr(LB, "_TABLES_ENSURED", False)
    yield eng
    eng.dispose()


def _pitch(pt="Fastball", velo=88.0, result="Strike", swinging="No"):
    return {"pitch_type": pt, "velo": velo, "result": result, "swinging": swinging}


def _sets(t1="Execution", s1=2, t2="Velo", s2=None):
    return {1: {"script_type": t1, "script_number": s1}, 2: {"script_type": t2, "script_number": s2}}


def test_ensure_tables_idempotent_and_keeps_existing_rows(engine):
    LB.ensure_tables(engine)
    LB.save_pen(PID, DAY, _sets(), {1: [_pitch()], 2: []})
    LB.ensure_tables(engine)
    LB.ensure_tables(engine)
    assert LB.read_pen(PID, DAY)["pitches"][1][0]["velo"] == 88.0


def test_save_then_read_round_trip(engine):
    n = LB.save_pen(PID, DAY, _sets(), {1: [_pitch(), _pitch("Slider", 79.4, "Ball", "Yes")],
                                         2: [_pitch("Changeup", 80.1)]}, updated_by=7)
    assert n == 3
    pen = LB.read_pen(PID, DAY)
    assert pen["sets"] == {1: {"script_type": "Execution", "script_number": 2},
                           2: {"script_type": "Velo", "script_number": None}}
    assert [(r["pitch_no"], r["pitch_type"], r["velo"], r["result"], r["swinging"])
            for r in pen["pitches"][1]] == [(1, "Fastball", 88.0, "Strike", "No"),
                                            (2, "Slider", 79.4, "Ball", "Yes")]
    assert [r["pitch_type"] for r in pen["pitches"][2]] == ["Changeup"]


def test_blank_rows_are_dropped_and_the_rest_renumbered(engine):
    blank = LB.blank_row()
    LB.save_pen(PID, DAY, _sets(), {1: [blank, _pitch(), blank, _pitch("Cutter", 85.0)], 2: []})
    assert [(r["pitch_no"], r["pitch_type"]) for r in LB.read_pen(PID, DAY)["pitches"][1]] == [
        (1, "Fastball"), (2, "Cutter")]


def test_resaving_replaces_the_pen_so_removed_rows_are_gone(engine):
    LB.save_pen(PID, DAY, _sets(), {1: [_pitch(), _pitch(), _pitch()], 2: [_pitch()]})
    LB.save_pen(PID, DAY, _sets(), {1: [_pitch(velo=90.0)], 2: []})
    pen = LB.read_pen(PID, DAY)
    assert [r["velo"] for r in pen["pitches"][1]] == [90.0] and pen["pitches"][2] == []


def test_other_pens_are_untouched_by_a_save(engine):
    LB.save_pen(PID, "2026-12-01", _sets(), {1: [_pitch(velo=86.0)], 2: []})
    LB.save_pen(PID + 1, DAY, _sets(), {1: [_pitch(velo=91.0)], 2: []})
    LB.save_pen(PID, DAY, _sets(), {1: [], 2: []})
    assert LB.read_pen(PID, "2026-12-01")["pitches"][1][0]["velo"] == 86.0
    assert LB.read_pen(PID + 1, DAY)["pitches"][1][0]["velo"] == 91.0


@pytest.mark.parametrize("row, msg", [
    (_pitch(velo="fast"), "velo must be a number"),
    (_pitch(velo=140), "looks off"),
    (_pitch(result="Foul"), "ball/strike must be one of"),
    (_pitch(swinging="Maybe"), "swinging must be one of"),
])
def test_bad_values_save_nothing(engine, row, msg):
    LB.save_pen(PID, DAY, _sets(), {1: [_pitch(velo=87.0)], 2: []})
    with pytest.raises(ValueError, match=msg):
        LB.save_pen(PID, DAY, _sets(), {1: [_pitch(), row], 2: []})
    assert [r["velo"] for r in LB.read_pen(PID, DAY)["pitches"][1]] == [87.0]


def test_unknown_script_type_rejected(engine):
    with pytest.raises(ValueError, match="unknown script type"):
        LB.save_pen(PID, DAY, _sets(t1="Bulk"), {1: [_pitch()], 2: []})


def test_pen_dates_and_velo_history(engine):
    LB.save_pen(PID, "2026-12-01", _sets(), {1: [_pitch(velo=88.5), _pitch(velo=86.0)], 2: []})
    LB.save_pen(PID, "2026-12-08", _sets(), {1: [_pitch(velo=87.2)], 2: []})
    LB.save_pen(PID, "2026-12-20", _sets(), {1: [_pitch(velo=92.0)], 2: []})
    assert LB.pen_dates(PID) == ["2026-12-20", "2026-12-08", "2026-12-01"]
    assert LB.velo_history(PID, DAY) == {"last": 87.2, "last_date": "2026-12-08",
                                         "best": 88.5, "best_date": "2026-12-01"}
    assert LB.velo_history(PID, "2026-11-01")["last"] is None


def test_summaries():
    rows = [_pitch(velo=88.0), _pitch("Slider", 79.0, "Ball", "Yes"),
            _pitch("Sinker", 89.5, "Strike", "Yes"), LB.blank_row(),
            {"pitch_type": "Changeup", "velo": None, "result": None, "swinging": None}]
    s = LB.summarize(rows)
    assert s == {"pitches": 4, "strikes": 2, "strike_pct": 66.7, "swings": 2,
                 "max_velo": 89.5, "avg_velo": 85.5, "fb_max": 89.5}
    assert [(r["pitch_type"], r["pitches"], r["max_velo"]) for r in LB.by_pitch_type(rows)] == [
        ("Fastball", 1, 88.0), ("Sinker", 1, 89.5), ("Slider", 1, 79.0), ("Changeup", 1, None)]
    assert LB.summarize([])["strike_pct"] is None


def test_script_options_follow_type_and_pen_season(monkeypatch):
    from app.data import splash_report as SR
    seen = {}

    def fake(pid, season, cycle):
        seen["key"] = (pid, season, cycle)
        return pd.DataFrame([
            {"script_number": 1, "goal": "FB command", "script_type": "Execution"},
            {"script_number": 2, "goal": "", "script_type": "Velo"},
            {"script_number": 3, "goal": "New slider", "script_type": ""},
        ])

    monkeypatch.setattr(SR, "read_scripts", fake)
    opts = LB.script_options(PID, DAY, "Execution")
    assert seen["key"] == (PID, "2026/2027", "Winter")
    assert opts == [{"label": "Script 1 — FB command", "value": 1},
                    {"label": "Script 3 — New slider", "value": 3}]
    assert [o["label"] for o in LB.script_options(PID, DAY)] == [
        "Script 1 — FB command (Execution)", "Script 2 (Velo)", "Script 3 — New slider"]
    assert LB.script_options(None, DAY) == []


def test_callback_helpers_save_and_reload(engine, monkeypatch):
    from app.dashboards.live_bullpen import callbacks
    monkeypatch.setattr(LB, "script_options", lambda *a, **k: [])
    rows = [{**_pitch(), "pitch_no": 1}, {**LB.blank_row(), "pitch_no": 2}]
    msg = callbacks.save(PID, DAY, ["Execution", "Velo"], [1, None], [rows, []], updated_by=3)
    assert msg == f"Saved 1 pitch for {DAY}."
    data, types, scripts, saved, history = callbacks.load(PID, DAY)
    assert len(data[0]) == LB.DEFAULT_ROWS and data[0][0]["pitch_type"] == "Fastball"
    assert types == ["Execution", "Velo"] and scripts == [1, None]
    assert saved == [{"label": DAY, "value": DAY}]
    bad = callbacks.save(PID, DAY, ["Execution", None], [None, None],
                         [[{**_pitch(velo=200), "pitch_no": 1}], []])
    assert bad.startswith("Not saved:")
    assert callbacks.save(None, DAY, [None, None], [None, None], [[], []]).startswith("Pick")


def test_renumbered():
    from app.dashboards.live_bullpen.callbacks import renumbered
    assert renumbered([{"pitch_no": 1}, {"pitch_no": 2}]) is None
    assert [r["pitch_no"] for r in renumbered([{"pitch_no": 1}, {"pitch_no": 3}])] == [1, 2]


@pytest.fixture
def server(tmp_path):
    class T(Config):
        TESTING = True
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    return create_app(T)


def _render(server, role, monkeypatch):
    from flask_login import login_user

    from app.auth.models import User
    from app.dashboards.live_bullpen import layout
    from app.dashboards.pitching import selectors
    from app.extensions import db
    monkeypatch.setattr(selectors, "pitcher_options",
                        lambda **k: [{"label": "Pitcher, Test", "value": PID}])
    monkeypatch.setattr(LB, "script_options", lambda *a, **k: [])
    with server.app_context():
        u = User(email=f"lb-{role}@lmu.edu", name="Someone", role=role)
        u.set_password("x")
        db.session.add(u)
        db.session.commit()
        with server.test_request_context("/dash/live_bullpen/"):
            login_user(u)
            return layout.serve_layout()


def _find(node, cid):
    if getattr(node, "id", None) == cid:
        return node
    kids = getattr(node, "children", None)
    for k in kids if isinstance(kids, (list, tuple)) else [kids] if kids is not None else []:
        hit = _find(k, cid)
        if hit is not None:
            return hit
    return None


def test_route_registered_and_needs_login(server):
    assert any(r.rule.startswith("/dash/live_bullpen/") for r in server.url_map.iter_rules())
    rv = server.test_client().get("/dash/live_bullpen/")
    assert rv.status_code == 302 and "/login" in rv.headers.get("Location", "")


def test_coach_gets_editable_sets_and_save(server, engine, monkeypatch):
    out = _render(server, "coach", monkeypatch)
    table = _find(out, "lb-set1-table")
    assert table.editable is True and len(table.data) == LB.DEFAULT_ROWS
    assert _find(out, "lb-set2-table") is not None
    assert _find(out, "lb-save").style["display"] == "inline-block"
    assert _find(out, "lb-set1-type").disabled is False


def test_player_sees_the_page_read_only(server, engine, monkeypatch):
    out = _render(server, "player", monkeypatch)
    assert _find(out, "lb-set1-table").editable is False
    assert _find(out, "lb-set1-table").row_deletable is False
    assert _find(out, "lb-save").style["display"] == "none"
    assert _find(out, "lb-set1-add").style["display"] == "none"
    assert _find(out, "lb-set1-type").disabled is True


def test_new_tables_are_not_created_in_the_shared_db_by_these_tests(engine):
    LB.ensure_tables()
    with engine.connect() as conn:
        names = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master"))}
    assert {LB.SETS_TABLE, LB.PITCHES_TABLE} <= names


def test_script_codes_map_to_pitch_types_and_the_rest_show_as_a_cue():
    assert LB.script_pitch("FB") == ("Fastball", None)
    assert LB.script_pitch(" si ") == ("Sinker", None)
    assert LB.script_pitch("SW") == ("Sweeper", None)
    assert LB.script_pitch("Slider") == ("Slider", None)
    assert LB.script_pitch("Choice") == (None, "Choice")
    assert LB.script_pitch("Wind  Up") == (None, "Wind Up")
    assert LB.script_pitch("SK") == (None, "SK")
    assert LB.script_pitch("") == (None, None)


def test_picking_a_script_fills_pitch_types_but_never_over_typed_work(monkeypatch):
    from app.dashboards.live_bullpen import callbacks
    from app.data import splash_report as SR
    seen = {}

    def fake(pid, season, cycle, n):
        seen["key"] = (pid, season, cycle, n)
        return pd.DataFrame({"pitch_type": ["FB", "Choice", "", "SL", "SI"]})

    monkeypatch.setattr(SR, "read_script_rows", fake)
    monkeypatch.setattr(LB, "script_source", lambda pid, d: ("2026/2027", "Winter"))
    monkeypatch.setattr(callbacks, "_is_coach", lambda: True)
    blank = [{**LB.blank_row(), "pitch_no": i} for i in range(1, 17)]
    rows, prefill = callbacks.fill_from_script(4, PID, DAY, blank, [])
    assert seen["key"] == (PID, "2026/2027", "Winter", 4)
    assert [r["pitch_type"] for r in rows[:5]] == [
        "Fastball", "Choice", "Slider", "Sinker", None]
    assert len(rows) == LB.DEFAULT_ROWS and prefill == ["Fastball", "Choice", "Slider", "Sinker"]
    # Switching scripts before anything is typed refills.
    assert callbacks.fill_from_script(5, PID, DAY, rows, prefill)[0] is not callbacks.no_update
    # A velo typed, or a pitch type changed by hand, blocks any refill.
    typed = [dict(r) for r in rows]
    typed[0]["velo"] = 90.1
    assert callbacks.fill_from_script(5, PID, DAY, typed, prefill) == (
        callbacks.no_update, callbacks.no_update)
    changed = [dict(r) for r in rows]
    changed[1]["pitch_type"] = "Changeup"
    assert callbacks.fill_from_script(5, PID, DAY, changed, prefill)[0] is callbacks.no_update
    # A saved pen opened for editing (no prefill) is never overwritten.
    saved = [{**_pitch(velo=None, result=None, swinging=None), "pitch_no": 1}]
    assert callbacks.fill_from_script(5, PID, DAY, saved, [])[0] is callbacks.no_update
    # Players can't trigger it.
    monkeypatch.setattr(callbacks, "_is_coach", lambda: False)
    assert callbacks.fill_from_script(4, PID, DAY, blank, [])[0] is callbacks.no_update


def test_script_words_sit_in_pitch_type_and_save_blank_if_left(engine):
    rows = [{**LB.blank_row(), "pitch_type": "Choice"}, _pitch("4-Seam"),
            _pitch("2-Seam", 88.0)]
    assert LB.pitch_type_choices(rows) == [*LB.PITCH_TYPES, "Choice"]
    assert LB.pitch_type_choices([]) == list(LB.PITCH_TYPES)
    left = {**_pitch("Choice"), "velo": 87.0}
    assert LB.clean_rows([left])[0]["pitch_type"] is None
    assert LB.save_pen(PID, DAY, _sets(), {1: rows, 2: []}) == 2
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE {LB.PITCHES_TABLE} SET pitch_type = '2-Seam' "
                          "WHERE pitch_no = 2"))
    assert [p["pitch_type"] for p in LB.read_pen(PID, DAY)["pitches"][1]] == ["Fastball", "Sinker"]


def test_scripts_fall_back_to_the_last_cycle_that_has_them(monkeypatch):
    from app.data import splash_report as SR
    filled = {("2026/2027", "Fall")}

    def scripts(pid, season, cycle):
        goal = "FB command" if (season, cycle) in filled else ""
        return pd.DataFrame([{"script_number": 1, "goal": goal, "measurable": "",
                              "script_type": ""}])

    monkeypatch.setattr(SR, "read_scripts", scripts)
    monkeypatch.setattr(SR, "read_all_script_rows",
                        lambda *a: {1: pd.DataFrame({"pitch_type": [""]})})
    monkeypatch.setattr(SR, "list_plans", lambda pid: [
        ("2026/2027", "Winter"), ("2026/2027", "Fall"), ("2025/2026", "Spring")])
    assert LB.script_source(PID, DAY) == ("2026/2027", "Fall")
    assert LB.script_options(PID, DAY)[0]["label"] == "Script 1 — FB command"
    filled.add(("2026/2027", "Winter"))
    assert LB.script_source(PID, DAY) == ("2026/2027", "Winter")
    filled.clear()
    assert LB.script_source(PID, DAY) == ("2026/2027", "Winter")


def test_a_saved_bluff_script_fills_pitch_type_with_choice_and_no_script_column(engine):
    """End to end with a real saved Built on the Bluff script (sandbox pitcher
    and a far-future season, removed after)."""
    from app.data import splash_report as SR
    from app.dashboards.live_bullpen import tables
    pid, season, day = -999108, "2099/2100", "2099-12-14"
    try:
        SR.save_all(pid, season, "Winter",
                    script_fields={1: {"goal": "Mix", "measurable": "", "script_type": "Execution"}},
                    script_pitch_rows={1: [{"row_num": 1, "pitch_type": "FB", "info": "", "ball_info": ""},
                                           {"row_num": 2, "pitch_type": "Choice", "info": "", "ball_info": ""}]},
                    updated_by=1)
        rows = LB.script_rows(pid, day, 1)
        assert [r["pitch_type"] for r in rows[:2]] == ["Fastball", "Choice"]
        assert all("cue" not in r for r in rows)
        table = tables.set_table(1, rows, True)
        ids = [c["id"] for c in table.columns]
        assert "cue" not in ids and "script" not in ids and ids[0] != "cue"
        assert "Choice" in [o["value"] for o in table.dropdown["pitch_type"]["options"]]
        assert LB.clean_rows([{**rows[1], "velo": 86.0}])[0]["pitch_type"] is None
    finally:
        from sqlalchemy import text as _t
        from app.db import get_engine
        with get_engine().begin() as conn:
            for t in (SR.SCRIPTS_TABLE, SR.SCRIPT_ROWS_TABLE):
                conn.execute(_t(f"DELETE FROM {t} WHERE player_id = :p"), {"p": pid})
