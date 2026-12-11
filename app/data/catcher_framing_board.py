"""Savant-inspired catcher framing leaderboard built from LMU GAMES pitches."""
from __future__ import annotations

import pandas as pd

from app.data import called_strike as CS
from app.data import catcher_process_board as CP
from app.data import catching as C
from app.data import catching_caps


def filtered_pitches(season, cycle, game_types=None, batter_side="All",
                     pitcher_hand="All", pitch_speed="All", game_ids=None,
                     series_ids=None):
    start, end = CP.cycle_bounds(season, cycle)
    frame = CP._pitches(start, end).copy()
    if frame.empty:
        return frame
    selected = set(game_types or [])
    if selected:
        frame = frame[frame.game_type.isin(selected)]
    if series_ids and not frame.empty:
        games, _series = CP.game_series_catalog(frame)
        game_ids_for_series = set(games.loc[games.series_id.isin(series_ids), "game_id"])
        frame = frame[frame.game_id.astype(str).isin(game_ids_for_series)]
    if game_ids and not frame.empty:
        frame = frame[frame.game_id.astype(str).isin({str(g) for g in game_ids})]
    if batter_side in {"Left", "Right"}:
        frame = frame[frame.batter_side == batter_side]
    if pitcher_hand in {"Left", "Right"}:
        frame = frame[frame.pitcher_throws == pitcher_hand]
    if pitch_speed in {"Fastball", "Offspeed"}:
        frame = frame[frame.tagged_pitch_type.map(C.PITCH_SPEED_MAP).fillna("Offspeed") == pitch_speed]
    return frame


def leaderboard(frame):
    columns = ["catcher", "pitches", "taken", "called_strike_pct", "slaa", "sl_plus", "stolen", "lost"]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    rows = []
    names = frame.catcher_name.astype("string").str.split().str.join(" ")
    for name, pitches in frame.assign(catcher_name=names).groupby("catcher_name", sort=True):
        if pd.isna(name) or not str(name).strip():
            continue
        taken = pitches[CS.is_taken(pitches)]
        taken = taken[taken.plate_loc_side.notna() & taken.plate_loc_height.notna()]
        actual = int(CS.is_called_strike(taken).sum())
        summary = catching_caps.slaa_summary(pitches)
        located = C.add_framing_cols(pitches)
        rows.append({"catcher": str(name), "pitches": len(pitches), "taken": len(taken),
                     "called_strike_pct": round(100 * actual / len(taken), 1) if len(taken) else None,
                     "slaa": summary["slaa"], "sl_plus": summary["sl_plus"],
                     "stolen": int((located.CallType == "Stolen Strike").sum()),
                     "lost": int((located.CallType == "Lost Strike").sum())})
    return pd.DataFrame(rows, columns=columns).sort_values("slaa", ascending=False, na_position="last")


def catcher_pitches(frame, catcher):
    if frame.empty or not catcher:
        return frame.iloc[0:0]
    names = frame.catcher_name.astype("string").str.split().str.join(" ")
    return frame.loc[names == catcher]


ZONE_ORDER = ["Shadow - Top", "Shadow - Bottom", "Shadow - Left",
              "Shadow - Right", "Heart", "Chase / Waste"]


def zone_breakdown(frame):
    """Savant-inspired attack-zone summary; rates/SLAA use taken pitches only."""
    cols = ["zone", "taken", "called_strikes", "called_strike_pct", "slaa"]
    rows = []
    if frame.empty:
        return pd.DataFrame(columns=cols)
    f = frame[CS.is_taken(frame)].copy()
    f = f[f.plate_loc_side.notna() & f.plate_loc_height.notna()]
    if f.empty:
        return pd.DataFrame(columns=cols)
    x = -f.plate_loc_side.astype(float) * 12
    y = f.plate_loc_height.astype(float) * 12 - 30
    ax, ay = x.abs(), y.abs()
    names = pd.Series("Waste", index=f.index, dtype="object")
    names.loc[(ax <= 20.5) & (ay <= 25.5)] = "Chase / Waste"
    shadow = (ax <= 13.5) & (ay <= 15.125) & ~((ax <= 7.25) & (ay <= 8.75))
    names.loc[shadow & (ay > 8.75) & (y > 0)] = "Shadow - Top"
    names.loc[shadow & (ay > 8.75) & (y <= 0)] = "Shadow - Bottom"
    names.loc[shadow & (ax > 7.25) & (ay <= 8.75) & (x < 0)] = "Shadow - Left"
    names.loc[shadow & (ax > 7.25) & (ay <= 8.75) & (x >= 0)] = "Shadow - Right"
    names.loc[(ax <= 7.25) & (ay <= 8.75)] = "Heart"
    f["_zone_group"] = names
    for zone in ZONE_ORDER:
        sub = f[f["_zone_group"] == zone]
        n = len(sub)
        strikes = int(CS.is_called_strike(sub).sum())
        expected = float(CS.expected_called_strikes(sub).sum()) if n else 0.0
        rows.append({"zone": zone, "taken": n, "called_strikes": strikes,
                     "called_strike_pct": round(100 * strikes / n, 1) if n else None,
                     "slaa": round(strikes - expected, 1) if n else None})
    total = len(f)
    strikes = int(CS.is_called_strike(f).sum())
    expected = float(CS.expected_called_strikes(f).sum())
    rows.insert(0, {"zone": "Strike Rate", "taken": total, "called_strikes": strikes,
                    "called_strike_pct": round(100 * strikes / total, 1) if total else None,
                    "slaa": round(strikes - expected, 1)})
    return pd.DataFrame(rows, columns=cols)
