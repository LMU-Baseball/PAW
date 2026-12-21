"""Competitive Cauldron storage layer (live DB): ensure_tables idempotency,
scoring seed idempotency, daily upsert-then-update semantics, and team
upserts."""
import pandas as pd
import pytest

from app.data import cauldron as C


def test_ensure_tables_idempotent():
    C.ensure_tables()
    C.ensure_tables()  # second call is a no-op, not an error


def test_read_daily_window_filters_by_date_range(monkeypatch):
    captured = {}
    monkeypatch.setattr(C, "ensure_tables", lambda *a, **k: None)
    monkeypatch.setattr(C, "query_df", lambda sql, params=None: (
        captured.update(sql=sql, params=params or {}), pd.DataFrame())[1])
    C.read_daily(start="2026-03-02", end="2026-03-08")
    assert "play_date >= :start" in captured["sql"]
    assert "play_date <= :end" in captured["sql"]
    assert captured["params"]["start"] == "2026-03-02"
    assert captured["params"]["end"] == "2026-03-08"


def test_compute_players_day_is_memoized(monkeypatch):
    from app.data import cache, pitching_caps
    cache.clear_all()
    calls = []
    monkeypatch.setattr(pitching_caps, "_sibling_pitcher_ids", lambda pid: [int(pid)])
    monkeypatch.setattr(C, "query_df",
                        lambda sql, params=None: (calls.append(1), pd.DataFrame())[1])
    C.compute_players_day([1, 2], "2026-03-02")
    C.compute_players_day([1, 2], "2026-03-02")
    assert len(calls) == 1                 # second call served from cache


def test_set_captain_one_per_team():
    """set_captain marks exactly one captain on the player's team and clears
    any prior captain -- verified live on an isolated test cycle."""
    cyc = "TEST-CAP-c1"
    C.ensure_tables()
    C.set_team(9000001, cyc, "Team 1")
    C.set_team(9000002, cyc, "Team 1")
    C.set_team(9000003, cyc, "Team 2")
    C.set_captain(9000001, cyc)
    C.set_captain(9000002, cyc)            # moving the captain clears player 1
    teams = C.read_teams(cyc)
    cap = dict(zip(teams["player_id"].astype(int), teams["is_captain"].astype(int)))
    assert cap[9000002] == 1
    assert cap[9000001] == 0
    assert cap[9000003] == 0                # other team untouched


def test_read_scoring_seeded_content_after_fresh_ensure_tables():
    """CRITICAL: a fresh deploy must not ship an inert board. read_scoring()
    lazily calls ensure_tables() itself (matches precalc's lazy-DDL pattern,
    so a missing table 500s never happen on first page load), and after
    seed_default_scoring() the config rows it seeds must actually be there,
    with a sane FIXED-vs-manual split."""
    C.ensure_tables()
    C.seed_default_scoring()

    sc = C.read_scoring()
    by_metric = {row["metric"]: row for _, row in sc.iterrows()}

    assert "strike_pct" in by_metric
    row = by_metric["strike_pct"]
    assert row["direction"] == "gte" and float(row["threshold"]) == 55.0
    assert not bool(row["is_manual"])

    assert "mod_command" in by_metric
    assert bool(by_metric["mod_command"]["is_manual"])

    # Rows come back in sort_order. Coach edits on the live table can leave two
    # rows sharing a slot, so this doesn't require 1..N with no repeats.
    orders = [int(o) for o in sc["sort_order"]]
    assert orders == sorted(orders) and orders[0] >= 1


class _RecordingEngine:
    """Stands in for get_engine(): records every executed statement instead
    of touching the shared scoring table."""
    def __init__(self):
        self.executed = []

    def begin(self):
        import contextlib

        @contextlib.contextmanager
        def _conn():
            class _C:
                def execute(_, sql, params=None):
                    self.executed.append(params)
            yield _C()
        return _conn()


def test_seed_default_scoring_fills_an_empty_table(monkeypatch):
    engine = _RecordingEngine()
    monkeypatch.setattr(C, "ensure_tables", lambda *a, **k: None)
    monkeypatch.setattr(C, "get_engine", lambda: engine)
    monkeypatch.setattr(C, "query_df", lambda sql, params=None: pd.DataFrame(columns=["metric"]))
    C.seed_default_scoring()
    assert [p["metric"] for p in engine.executed] == [d[0] for d in C._SCORING_DEFAULTS]


def test_seed_default_scoring_never_resurrects_a_deleted_kpi(monkeypatch):
    """2026-10-04: the seed ran on every boot and re-inserted any missing
    default, so KPIs a coach deleted came back after each restart/deploy.
    Once the coach has any KPIs configured, seeding must write nothing."""
    engine = _RecordingEngine()
    monkeypatch.setattr(C, "ensure_tables", lambda *a, **k: None)
    monkeypatch.setattr(C, "get_engine", lambda: engine)
    monkeypatch.setattr(C, "query_df", lambda sql, params=None: pd.DataFrame({"metric": ["k"]}))
    C.seed_default_scoring()
    assert engine.executed == []


def test_totals_ignore_points_from_deleted_kpis(monkeypatch):
    teams = pd.DataFrame({"player_id": [1, 2], "team": ["Team 1", "Team 2"]})
    daily = pd.DataFrame({
        "player_id": [1, 1, 2],
        "metric": ["strike_pct", "count_work", "count_work"],
        "points": [20, 15, -10],
    })
    monkeypatch.setattr(C, "read_teams", lambda cycle_id: teams)
    monkeypatch.setattr(C, "read_scoring", lambda: pd.DataFrame({"metric": ["strike_pct"]}))
    monkeypatch.setattr(C, "query_df", lambda sql, params=None: daily)

    pt = C.player_totals("c1").set_index("player_id")["total"]
    assert pt.to_dict() == {1: 20, 2: 0}
    tt = C.team_totals("c1").set_index("team")["total"]
    assert tt.to_dict() == {"Team 1": 20, "Team 2": 0}


def test_update_scoring_label_renames_only_the_label():
    """2026-09-26 (Brad: "keep them as is for now, but give them the ability
    to change what each column is measuring") -- update_scoring_label must
    touch ONLY label, leaving threshold/direction/points_met/points_missed/
    is_manual untouched. Restores the real seeded label afterward --
    SCORING_TABLE is shared global config, not sandboxed by a fake id like
    the player-keyed tables other tests in this file clean up."""
    C.ensure_tables()
    C.seed_default_scoring()
    original = C.read_scoring().set_index("metric").loc["strike_pct"].to_dict()
    try:
        C.update_scoring_label("strike_pct", "Strike Rate")
        after = C.read_scoring().set_index("metric").loc["strike_pct"]
        assert after["label"] == "Strike Rate"
        assert after["direction"] == original["direction"]
        assert float(after["threshold"]) == float(original["threshold"])
        assert int(after["points_met"]) == int(original["points_met"])
        assert int(after["points_missed"]) == int(original["points_missed"])
        assert bool(after["is_manual"]) == bool(original["is_manual"])

        # a blank label clears to the metric key fallback (_metric_columns'
        # own "row['label'] or row['metric']"), not a permanently blank cell
        C.update_scoring_label("strike_pct", "")
        assert pd.isna(C.read_scoring().set_index("metric").loc["strike_pct", "label"])
    finally:
        C.update_scoring_label("strike_pct", original["label"])


def test_add_scoring_metric_is_manual_and_appended_last():
    """2026-09-27 (Brad: "is it possible to have the edit KPI section also
    have an ability to add or delete columns"). A new column always has NO
    Trackman formula behind it, so it must be `is_manual` -- a coach types
    its points directly. Cleans up the sandboxed row itself afterward
    (SCORING_TABLE is shared global config)."""
    C.ensure_tables()
    C.seed_default_scoring()
    before = C.read_scoring()
    max_order_before = int(before["sort_order"].max())
    metric = None
    try:
        metric = C.add_scoring_metric("__Test Sandbox KPI__")
        assert metric  # a real slug, not blank
        row = C.read_scoring().set_index("metric").loc[metric]
        assert row["label"] == "__Test Sandbox KPI__"
        assert bool(row["is_manual"]) is True
        assert row["threshold"] is None or pd.isna(row["threshold"])
        assert int(row["points_met"]) == 20 and int(row["points_missed"]) == -10
        assert int(row["sort_order"]) == max_order_before + 1
    finally:
        if metric:
            C.delete_scoring_metric(metric)
    assert metric not in set(C.read_scoring()["metric"])


def test_add_scoring_metric_dedupes_colliding_slugs():
    """Two KPIs whose names slugify to the same key (e.g. differ only by
    punctuation/case) must not collide -- the second gets a numeric suffix."""
    C.ensure_tables()
    C.seed_default_scoring()
    m1 = m2 = None
    try:
        m1 = C.add_scoring_metric("Sandbox Dupe Test")
        m2 = C.add_scoring_metric("sandbox dupe test!!")
        assert m1 != m2
        assert m1 in set(C.read_scoring()["metric"])
        assert m2 in set(C.read_scoring()["metric"])
    finally:
        for m in (m1, m2):
            if m:
                C.delete_scoring_metric(m)


def test_add_scoring_metric_rejects_blank_name():
    with pytest.raises(ValueError):
        C.add_scoring_metric("   ")


def test_delete_scoring_metric_leaves_historical_daily_rows_untouched():
    """Deleting a KPI column removes it from cauldron_scoring (so it stops
    being shown/editable), but any cauldron_daily points already recorded
    under that metric key are left alone -- same as the existing handling
    for a metric id the scoring config no longer recognizes at all."""
    C.ensure_tables()
    C.seed_default_scoring()
    metric = C.add_scoring_metric("__Test Sandbox Delete__")
    pid = -999301
    C.upsert_daily([{"player_id": pid, "play_date": "2026-03-02", "metric": metric,
                     "raw_value": None, "points": 15, "source": "manual"}], updated_by=1)
    try:
        C.delete_scoring_metric(metric)
        assert metric not in set(C.read_scoring()["metric"])
        still_there = C.read_daily("2026-03-02")
        assert (still_there["metric"] == metric).any()
    finally:
        from app.db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as conn:
            conn.execute(text(f"DELETE FROM {C.DAILY_TABLE} WHERE player_id = :p"), {"p": pid})


def test_read_daily_and_read_teams_lazily_ensure_tables(monkeypatch):
    """read_daily/read_teams must never bare-SELECT against a table that
    might not exist yet on a fresh DB -- each calls ensure_tables() first."""
    calls = []
    monkeypatch.setattr(C, "ensure_tables", lambda engine=None: calls.append(engine))

    C.read_daily("2026-03-02")
    C.read_teams("cycle-1")

    assert len(calls) == 2


def test_daily_upsert_and_team_and_scoring_seed():
    C.ensure_tables()
    C.seed_default_scoring()
    C.seed_default_scoring()  # idempotent: re-seed must not error or duplicate

    sc = C.read_scoring()
    assert "strike_pct" in set(sc["metric"]) and len(sc) >= 10

    try:
        C.upsert_daily([{"player_id": 999999002, "play_date": "2026-03-02",
                         "metric": "strike_pct", "raw_value": 58.0, "points": 20,
                         "source": "auto"}], updated_by=1)
        d = C.read_daily("2026-03-02", 999999002)
        assert int(d.iloc[0]["points"]) == 20

        # same PK -> update in place, not a duplicate row
        C.upsert_daily([{"player_id": 999999002, "play_date": "2026-03-02",
                         "metric": "strike_pct", "raw_value": 40.0, "points": -10,
                         "source": "auto"}], updated_by=1)
        d2 = C.read_daily("2026-03-02", 999999002)
        assert len(d2) == 1 and int(d2.iloc[0]["points"]) == -10

        C.set_team(999999002, "2026-c1", "Team 1", updated_by=1)
        assert C.read_teams("2026-c1").query("player_id == 999999002").iloc[0]["team"] == "Team 1"
    finally:
        from app.db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as c:
            for t in ("cauldron_daily", "cauldron_teams"):
                c.execute(text(f"DELETE FROM {t} WHERE player_id=999999002"))


def test_compute_player_day_standard_metrics():
    from app.data import cauldron as C, pitching_caps
    # pick a pitcher + a date they pitched (derive from _pitcher_velo_appearances)
    # Pinned to "2025/2026" (the actual latest season with real GAMES data)
    # rather than seasons.current_season() (now always today's calendar
    # season, which has zero real Trackman rows yet).
    pid = int(pitching_caps.lmu_pitchers("2025/2026").iloc[0]["PitcherId"])
    apps = pitching_caps._pitcher_velo_appearances(pid)
    date = str(apps.sort_values("game_date")["game_date"].iloc[-1])
    m = C.compute_player_day(pid, date)
    assert "strike_pct" in m and (m["strike_pct"] is None or 0 <= m["strike_pct"] <= 100)
    # PROVISIONAL v1 formulas now wired: each is a real percentage in [0,100], or
    # None only when its denominator was empty for the day (never a false 0).
    for m_key in ("early_ahead", "pre2k_zone", "twok_kill", "count_work"):
        v = m.get(m_key)
        assert v is None or 0 <= v <= 100
    assert C.compute_player_day(pid, "1900-01-01") == {}   # no data


def test_score_value_fixed_and_manual_not_clobbered():
    row_gte = {"direction": "gte", "threshold": 55.0, "points_met": 20, "points_missed": -10, "min_sample": 0}
    assert C.score_value("strike_pct", 58.0, row_gte) == 20
    assert C.score_value("strike_pct", 50.0, row_gte) == -10
    row_lte = {"direction": "lte", "threshold": 6.0, "points_met": 15, "points_missed": -15, "min_sample": 0}
    assert C.score_value("bb_pct", 4.0, row_lte) == 15
    assert C.score_value("bb_pct", 9.0, row_lte) == -15
    assert C.score_value("x", None, row_gte) is None


def test_score_value_guards_manual_or_none_direction_row():
    """HARDEN: a manual-metric scoring row (direction=None, threshold=None)
    must return None, not raise -- score_value should never be called this
    way in practice (score_day/save_grid both skip is_manual rows before
    scoring), but a defensive guard keeps a future caller from crashing."""
    manual_row = {"direction": None, "threshold": None, "points_met": 20, "points_missed": -10}
    assert C.score_value("mod_command", 58.0, manual_row) is None
    bad_direction_row = {"direction": "eq", "threshold": 5.0, "points_met": 20, "points_missed": -10}
    assert C.score_value("x", 5.0, bad_direction_row) is None


def test_score_day_never_clobbers_manual(monkeypatch):
    import pandas as pd

    pid = 999999003
    play_date = "2026-03-03"
    metric = "strike_pct"

    C.ensure_tables()
    C.seed_default_scoring()
    try:
        # Coach enters a manual override for this (player, day, metric).
        C.upsert_daily([{"player_id": pid, "play_date": play_date, "metric": metric,
                         "raw_value": 99.0, "points": 777, "source": "manual"}], updated_by=1)

        # Force score_day's roster + compute to hand back exactly this
        # (synthetic) pitcher with a fresh raw value for the same metric --
        # if the manual guard didn't work, this would overwrite points=777.
        monkeypatch.setattr(
            C.pitching_caps, "lmu_pitchers",
            lambda season=None, start=None, end=None: pd.DataFrame(
                {"PitcherId": [pid], "Pitcher": ["Synthetic, Test"]}))
        monkeypatch.setattr(C, "compute_players_day",
                            lambda pids, d: {int(p): {metric: 10.0} for p in pids})

        written = C.score_day(play_date, season="9999/0000")
        assert written == 0

        d = C.read_daily(play_date, pid)
        row = d[d["metric"] == metric].iloc[0]
        assert int(row["points"]) == 777
        assert row["source"] == "manual"
    finally:
        from app.db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as c:
            c.execute(text("DELETE FROM cauldron_daily WHERE player_id=:p"), {"p": pid})


def test_score_day_smoke():
    from app.data import pitching_caps
    # Pinned to "2025/2026" (the actual latest season with real GAMES data)
    # rather than seasons.current_season() (now always today's calendar
    # season, which has zero real Trackman rows yet).
    season = "2025/2026"
    pid = int(pitching_caps.lmu_pitchers(season).iloc[0]["PitcherId"])
    apps = pitching_caps._pitcher_velo_appearances(pid)
    date = str(apps.sort_values("game_date")["game_date"].iloc[-1])

    C.ensure_tables()
    C.seed_default_scoring()
    written = C.score_day(date, season=season)
    assert isinstance(written, int) and written >= 0


def test_player_and_team_totals(monkeypatch):
    cycle_id = "9999-smoke"
    p1, p2 = 999999004, 999999005
    play_date = "2026-03-04"
    try:
        C.set_team(p1, cycle_id, "Team 1", updated_by=1)
        C.set_team(p2, cycle_id, "Team 2", updated_by=1)
        C.upsert_daily([
            {"player_id": p1, "play_date": play_date, "metric": "strike_pct",
             "raw_value": 58.0, "points": 20, "source": "auto"},
            {"player_id": p1, "play_date": play_date, "metric": "bb_pct",
             "raw_value": 4.0, "points": 15, "source": "auto"},
            {"player_id": p2, "play_date": play_date, "metric": "strike_pct",
             "raw_value": 40.0, "points": -10, "source": "auto"},
        ], updated_by=1)

        pt = C.player_totals(cycle_id)
        assert int(pt.loc[pt["player_id"] == p1, "total"].iloc[0]) == 35
        assert int(pt.loc[pt["player_id"] == p2, "total"].iloc[0]) == -10

        tt = C.team_totals(cycle_id)
        assert int(tt.loc[tt["team"] == "Team 1", "total"].iloc[0]) == 35
        assert int(tt.loc[tt["team"] == "Team 2", "total"].iloc[0]) == -10
    finally:
        from app.db import get_engine
        from sqlalchemy import text
        with get_engine().begin() as c:
            for t in ("cauldron_daily", "cauldron_teams"):
                c.execute(text(f"DELETE FROM {t} WHERE player_id IN (:p1, :p2)"),
                          {"p1": p1, "p2": p2})
