"""Tests for research/velo_fatigue/velo_fatigue.py on small synthetic frames."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "velo_fatigue"))
import velo_fatigue as vf  # noqa: E402


def _row(uid, game, pitcher, pno, inning=1, ptype="Fastball", velo=90.0, date="2025-03-01"):
    return {"PitchUID": uid, "GameID": game, "Date": date, "Time": f"7:{pno:02d}:00 PM",
            "GameType": "InSeason", "Pitcher": pitcher, "PitcherId": 1,
            "PitcherThrows": "Right", "PitchNo": pno, "Inning": inning,
            "PAofInning": 1, "PitchofPA": 1, "TaggedPitchType": ptype,
            "AutoPitchType": "Four-Seam", "RelSpeed": velo}


def test_dedupe_keeps_one_copy_and_drops_pitcher_conflicts():
    raw = pd.DataFrame([
        _row("a", "g1", "Smith, Al", 1),
        _row("a", "g1", "Smith, Al", 2),       # true duplicate -> keep one
        _row("b", "g1", "Smith, Al", 3),
        _row("b", "g1", "Jones, Bo", 3),       # pitcher conflict -> drop both
        _row("", "g2", "Smith, Al", 1),        # blank UIDs are distinct pitches
        _row("", "g2", "Smith, Al", 2),
        _row("c", "g3", "Smith, Al", 1, date=""),  # blank date -> dropped
    ])
    out, rep = vf.dedupe_games(raw)
    assert rep.blank_date_dropped == 1
    assert rep.dup_uids == 2
    assert rep.pitcher_conflict_uids == 1 and rep.pitcher_conflict_rows_dropped == 2
    assert rep.dup_rows_removed == 1
    assert rep.blank_uid_kept == 2
    assert len(out) == 3
    kept_a = out[out["PitchUID"] == "a"]
    assert len(kept_a) == 1 and kept_a["PitchNo"].iloc[0] == 1


def test_pitch_n_counts_all_types_and_fastball_flag():
    raw = pd.DataFrame([
        _row("1", "g1", "Smith, Al", 10, ptype="Slider", velo=80),
        _row("2", "g1", "Smith, Al", 12, ptype="Fastball"),
        _row("3", "g1", "Smith, Al", 15, ptype="Cutter", velo=86),
        _row("4", "g1", "Smith, Al", 20, ptype="Undefined"),   # auto says Four-Seam
    ])
    p, _ = vf.prepare_games(raw)
    assert p["pitch_n"].tolist() == [1, 2, 3, 4]
    assert p["fb"].tolist() == [False, True, False, True]


def test_rest_and_workload_use_games_and_pens():
    raw = pd.DataFrame([_row(str(i), "g1", "Smith, Al", i, date="2025-03-10") for i in range(1, 21)])
    p, _ = vf.prepare_games(raw)
    o = vf.outing_table(p)
    pens = pd.DataFrame({"Pitcher": ["Smith, Al", "Smith, Al"],
                         "Date": ["2025-03-07", "2025-02-01"], "pitches": [25, 30]})
    act = vf.activity_days(p, pens)
    o = vf.add_rest_and_workload(o, act)
    assert o["rest_any"].iloc[0] == 3
    assert np.isnan(o["rest_game"].iloc[0])
    assert o["load_7d"].iloc[0] == 25 and o["load_28d"].iloc[0] == 25


def test_flag_fires_on_a_clear_drop():
    rows, uid = [], 0
    for k in range(6):  # 5 normal prior outings + 1 with a big late drop
        d = f"2025-03-{1 + 5 * k:02d}"
        for n in range(1, 61):
            uid += 1
            v = 92.0 - 0.01 * n
            if k == 5 and n > 30:
                v -= 4.0
            rows.append(_row(str(uid), f"g{k}", "Smith, Al", n, inning=1 + n // 15, velo=v, date=d))
    p, _ = vf.prepare_games(pd.DataFrame(rows))
    fb = vf.fastballs(p)
    o = vf.outing_table(p)
    f = vf.add_decay(fb, o)
    vf.prime_team_slopes(f, fb["date"])
    res = vf.run_flag(fb, vf.FlagParams(threshold=2.0))
    last = res.sort_values("date").iloc[-1]
    assert last["fired"] and 31 <= last["first_fire_pitch"] <= 36
    assert not res.sort_values("date").iloc[:-1]["fired"].any()
