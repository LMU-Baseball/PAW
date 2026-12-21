"""Player check-in: per-day pitches / top velo / FB avg / mix from Trackman
bullpens, live pens and games. No shared database: loaders are faked, and
the live-pen read runs against a throwaway SQLite file."""
import pandas as pd
import pytest
from sqlalchemy import create_engine

from app.data import live_bullpen as LB
from app.data import player_checkin as PC


def _df(rows):
    return pd.DataFrame(rows, columns=["date", "pitch_type", "velo"])


def test_summarize_counts_velo_and_mix():
    out = PC.summarize(_df([
        ("2026-12-01", "Fastball", 90.1), ("2026-12-01", "Fastball", 91.4),
        ("2026-12-01", "Slider", 80.0), ("2026-12-01", "Sinker", 120.0),
        ("2026-12-03", "ChangeUp", None),
    ]))
    day = out["2026-12-01"]
    assert day["pitches"] == 4
    assert day["top_velo"] == 91.4  # the 120 radar glitch is ignored
    assert day["fb_avg"] == 90.8
    assert day["mix"][0] == ("Fastball", 2)
    assert out["2026-12-03"] == {"pitches": 1, "top_velo": None, "fb_avg": None,
                                 "mix": [("ChangeUp", 1)]}


def test_summarize_empty():
    assert PC.summarize(_df([])) == {}
    assert PC.summarize(None) == {}


def test_headline_and_mix_line():
    sources = {"pen": {"pitches": 30, "top_velo": 90.0, "fb_avg": 88.0,
                       "mix": [("Fastball", 20), ("Slider", 10)]},
               "live": {"pitches": 5, "top_velo": 91.2, "fb_avg": None, "mix": [("Cutter", 5)]}}
    assert PC.headline(sources) == "35 pitches · 91.2"
    assert PC.mix_line(sources["pen"]) == "FB 20 · SL 10"


def test_throwing_days_merges_sources_and_survives_a_failing_one(monkeypatch):
    def pen(pid, first, last):
        return _df([("2026-12-02", "Fastball", 89.0)])

    def game(pid, first, last):
        raise RuntimeError("database down")

    def live(pid, first, last):
        return _df([("2026-12-02", "Slider", 79.0), ("2026-12-04", "Fastball", 88.0)])

    monkeypatch.setattr(PC, "_LOADERS", {"pen": pen, "live": live, "game": game})
    PC._throwing.cache_clear()
    out = PC.throwing_days(424242, "2026-12-01", "2026-12-07")
    assert set(out) == {"2026-12-02", "2026-12-04"}
    assert set(out["2026-12-02"]) == {"pen", "live"}
    assert out["2026-12-04"]["live"]["top_velo"] == 88.0


def test_demo_and_missing_player_have_nothing():
    assert PC.throwing_days(None, "2026-12-01", "2026-12-07") == {}
    assert PC.throwing_days(-9001, "2026-12-01", "2026-12-07") == {}


@pytest.fixture
def engine(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'lb.db'}")
    LB.ensure_tables(eng)
    return eng


def test_live_pitches_reads_saved_pen(engine):
    LB.save_pen(77, "2026-12-05", {1: {"script_type": "Velo"}},
                {1: [{"pitch_type": "Fastball", "velo": 90.5, "result": "Strike", "swinging": "No"},
                     {"pitch_type": "Cutter", "velo": 85.0, "result": "Ball", "swinging": "No"}]},
                engine=engine)
    df = PC._live_pitches(77, "2026-12-01", "2026-12-31", engine=engine)
    day = PC.summarize(df)["2026-12-05"]
    assert day["pitches"] == 2 and day["top_velo"] == 90.5 and day["fb_avg"] == 90.5
