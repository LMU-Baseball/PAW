"""Data helpers for the combined stealing and framing catcher leaderboards."""
from __future__ import annotations

import pandas as pd

from app.data import catching as C
from app.data import catcher_framing_board as FB
from app.data import catching_caps
from app.data import video as videodata

STEAL_COLUMNS = ["catcher", "attempts", "caught", "cs_pct", "avg_pop",
                 "avg_exchange", "avg_throw", "avg_runner_speed", "kind"]

STEAL_METRICS = (
    ("cs_pct", "CS%", True, "pct"),
    ("avg_pop", "Avg Pop (s)", False, "time"),
    ("avg_exchange", "Avg Exchange (s)", False, "time"),
    ("avg_throw", "Avg Throw (mph)", True, "decimal"),
    ("avg_runner_speed", "Avg Runner Speed (ft/s)", True, "decimal"),
)


def _mean(series):
    values = pd.to_numeric(series, errors="coerce").dropna()
    return float(values.mean()) if not values.empty else None


def _steal_row(name, pitches):
    events = C.caught_stealing_events(pitches)
    attempts = len(events)
    caught = int(events["Caught"].sum()) if attempts else 0
    pop = _mean(events["pop_time"]) if attempts else None
    exchange = _mean(events["exchange_time"]) if attempts else None
    throw = _mean(events["throw_speed"]) if attempts else None
    # Runner speed is unavailable in this event data.
    return {
        "catcher": name, "attempts": attempts, "caught": caught,
        "cs_pct": round(100 * caught / attempts, 1) if attempts else None,
        "avg_pop": round(pop, 2) if pop is not None else None,
        "avg_exchange": round(exchange, 2) if exchange is not None else None,
        "avg_throw": round(throw, 1) if throw is not None else None,
        "avg_runner_speed": None,
        "kind": "catcher",
    }


def stealing_board(frame):
    """Return average, player, and total rows for caught-stealing metrics."""
    if frame.empty:
        empty = {key: None for key in STEAL_COLUMNS}
        empty.update(catcher="LMU Team Total", attempts=0, caught=0, kind="team_total")
        return {"average": dict(empty, catcher="Team Average", kind="team_average"),
                "players": [], "total": empty, "best": {}, "baseline": {}}
    names = frame.catcher_name.astype("string").str.split().str.join(" ")
    frame = frame.assign(catcher_name=names)
    players = [_steal_row(str(name), pitches)
               for name, pitches in frame.groupby("catcher_name", sort=True)
               if pd.notna(name) and str(name).strip()]
    player_df = pd.DataFrame(players)
    average = {key: _mean(player_df[key]) for key in STEAL_COLUMNS
               if key not in {"catcher", "kind"}}
    for key in ("attempts", "caught"):
        if average.get(key) is not None:
            average[key] = round(average[key], 1)
    for key in ("cs_pct", "avg_pop", "avg_exchange", "avg_throw", "avg_runner_speed"):
        if average.get(key) is not None:
            average[key] = round(average[key], 1 if key not in {"avg_pop", "avg_exchange"} else 2)
    average.update(catcher="Team Average", kind="team_average")

    total_row = _steal_row("LMU Team Total", frame)
    total_row["avg_runner_speed"] = None
    total_row["kind"] = "team_total"

    best = {}
    for key, _label, higher, _fmt in STEAL_METRICS:
        values = [row[key] for row in players if row.get(key) is not None]
        if values:
            best[key] = max(values) if higher else min(values)
    baseline = {key: total_row.get(key) for key, _label, _higher, _fmt in STEAL_METRICS}
    return {"average": average, "players": players, "total": total_row,
            "best": best, "baseline": baseline}


def framing_board(frame):
    """Build per-catcher framing lines plus arithmetic average and LMU total."""
    table = FB.leaderboard(frame)
    players = []
    for record in table.to_dict("records"):
        row = dict(record)
        row["strikes_stolen"] = row.pop("stolen")
        row["strikes_lost"] = row.pop("lost")
        row["net_strikes"] = row["strikes_stolen"] - row["strikes_lost"]
        row["kind"] = "catcher"
        players.append(row)
    if frame.empty:
        summary = {"taken": 0, "actual": 0, "slaa": 0.0, "sl_plus": None}
        located = frame
        stolen = lost = 0
    else:
        summary = catching_caps.slaa_summary(frame)
        located = C.add_framing_cols(frame)
        stolen = int((located.CallType == "Stolen Strike").sum())
        lost = int((located.CallType == "Lost Strike").sum())
    total = {
        "catcher": "LMU Team Total", "pitches": int(len(frame)),
        "taken": int(summary["taken"]),
        "called_strike_pct": round(100 * summary["actual"] / summary["taken"], 1)
        if summary["taken"] else None,
        "slaa": float(summary["slaa"]), "sl_plus": summary["sl_plus"],
        "strikes_stolen": stolen, "strikes_lost": lost,
        "net_strikes": stolen - lost, "kind": "team_total",
    }
    average = {}
    for key in ("pitches", "taken", "called_strike_pct", "slaa", "sl_plus",
                "strikes_stolen", "strikes_lost", "net_strikes"):
        vals = [r[key] for r in players if r.get(key) is not None]
        average[key] = round(float(sum(vals) / len(vals)), 1) if vals else None
    average.update(catcher="Team Average", kind="team_average")
    return {"players": players, "average": average, "total": total}


def caught_stealing_log(frame, catcher):
    """All caught-stealing events for one catcher, fastest PopTime first."""
    cols = ["game_date", "game_id", "inning", "pitch_no", "batter_name", "pitcher_name",
            "balls", "strikes", "pop_time", "exchange_time", "throw_speed", "pitch_uid"]
    if frame.empty or not catcher:
        return pd.DataFrame(columns=cols + list(videodata.URL_COL.values())
                            + ["batter_side", "pitcher_side"])
    events = FB.catcher_pitches(frame, catcher)
    events = events[events["play_result"] == "CaughtStealing"].copy()
    if events.empty:
        return pd.DataFrame(columns=cols + list(videodata.URL_COL.values())
                            + ["batter_side", "pitcher_side"])
    events["pop_time"] = pd.to_numeric(events["pop_time"], errors="coerce")
    events = events.sort_values(["pop_time", "game_date"], ascending=[True, False], na_position="last")
    try:
        urls = videodata.clip_urls(events["pitch_uid"].dropna().astype(str).tolist())
    except Exception:
        urls = {}
    for angle, url_col in videodata.URL_COL.items():
        events[url_col] = events["pitch_uid"].map(lambda uid: urls.get(str(uid), {}).get(angle))
    if "pitcher_throws" in events:
        events["pitcher_side"] = events["pitcher_throws"]
    else:
        events["pitcher_side"] = None
    return events
