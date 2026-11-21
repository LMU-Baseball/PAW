"""Catcher receiving and throwing leaderboard over LMU GAMES pitches."""
from __future__ import annotations

import pandas as pd

from app.data import catching as C
from app.data import catching_caps
from app.data import process_board as PB
from app.data.cache import cached
from app.data.seasons import season_bounds
from app.db import query_df

CYCLES = PB.CYCLES
MIN_TAKEN_FOR_LEADER = 50
MIN_STEAL_ATTEMPTS_FOR_LEADER = 1

# (key, label, higher_is_better, minimum sample column)
METRICS = (
    ("strikes_stolen", "Strikes Stolen", True, "taken"),
    ("strikes_lost", "Strikes Lost", False, "taken"),
    ("slaa", "SLAA", True, "taken"),
    ("sl_plus", "SL+", True, "taken"),
    ("net_strikes", "Net Strikes", True, "taken"),
    ("lost_pct", "Lost Strike%", False, "taken"),
    ("cs_pct", "CS%", True, "attempts"),
    ("avg_pop", "Avg Pop (s)", False, "attempts"),
    ("avg_exchange", "Avg Exchange (s)", False, "attempts"),
    ("avg_throw", "Avg Throw (mph)", True, "attempts"),
)


def cycle_bounds(season: str, cycle: str) -> tuple[str, str]:
    return PB.cycle_bounds(season, cycle)


@cached
def _pitches(start: str, end: str) -> pd.DataFrame:
    return query_df(
        "SELECT Catcher AS catcher_name, CatcherId AS catcher_id, "
        "GameID AS game_id, PitchUID AS pitch_uid, Date AS game_date, COALESCE(GameType, 'Untyped') AS game_type, "
        "HomeTeam AS home_team, AwayTeam AS away_team, "
        "PlateLocSide AS plate_loc_side, PlateLocHeight AS plate_loc_height, "
        "TaggedPitchType AS tagged_pitch_type, PitchCall AS pitch_call, "
        "Pitcher AS pitcher_name, Batter AS batter_name, Inning AS inning, "
        "Balls AS balls, Strikes AS strikes, PitchNo AS pitch_no, "
        "BatterSide AS batter_side, PitcherThrows AS pitcher_throws, "
        "RelSpeed AS rel_speed, "
        "PlayResult AS play_result, PopTime AS pop_time, ExchangeTime AS exchange_time, "
        "ThrowSpeed AS throw_speed "
        "FROM GAMES WHERE PitcherTeam = :team AND CatcherId IS NOT NULL "
        "AND Date BETWEEN :start AND :end ORDER BY GameID, PitchNo",
        {"team": catching_caps.LMU_PITCHER_TEAM, "start": str(start), "end": str(end)},
    )


def game_types(start: str, end: str) -> list[str]:
    df = _pitches(start, end)
    return sorted(df["game_type"].dropna().unique().tolist()) if not df.empty else []


def game_series_catalog(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build individual-game and consecutive-series options from a pitch frame.

    Games against the same opponent, at the same site, and with the same game
    type are grouped into a series when dates are no more than two days apart.
    """
    game_cols = ["game_id", "game_date", "GameLabel", "series_id"]
    series_cols = ["series_id", "SeriesLabel"]
    if frame.empty:
        return pd.DataFrame(columns=game_cols), pd.DataFrame(columns=series_cols)

    games = PB.games_in(frame).copy()
    details = (frame[["game_id", "home_team", "away_team", "game_type"]]
               .drop_duplicates("game_id").copy())
    games["game_id"] = games["game_id"].astype(str)
    details["game_id"] = details["game_id"].astype(str)
    games = games.merge(details, on="game_id", how="left")
    lmu_home = games["home_team"] == PB.LMU_PITCHER_TEAM
    games["opponent"] = games["away_team"].where(lmu_home, games["home_team"]).fillna("?")
    games["site"] = lmu_home.map({True: "vs", False: "@"})
    games["_date"] = pd.to_datetime(games["game_date"], errors="coerce")
    games["game_type"] = games["game_type"].fillna("Untyped").astype(str)
    games = games.sort_values(["opponent", "site", "game_type", "_date", "game_id"])

    series_rows = []
    games["series_id"] = ""
    for (_opponent, _site, _kind), group in games.groupby(
            ["opponent", "site", "game_type"], sort=False, dropna=False):
        current = []
        previous = None
        groups = []
        for index, row in group.iterrows():
            day = row["_date"]
            if current and previous is not None and (day - previous).days > 2:
                groups.append(current)
                current = []
            current.append(index)
            previous = day
        if current:
            groups.append(current)

        for indexes in groups:
            subset = games.loc[indexes]
            first = subset["_date"].min().strftime("%Y-%m-%d")
            last = subset["_date"].max().strftime("%Y-%m-%d")
            opponent = str(subset.iloc[0]["opponent"])
            site = str(subset.iloc[0]["site"])
            kind = str(subset.iloc[0]["game_type"])
            series_id = f"{opponent}|{site}|{kind}|{first}"
            games.loc[indexes, "series_id"] = series_id
            dates = first if first == last else f"{first} - {last}"
            label = f"{dates} {site} {opponent} ({len(subset)} games)"
            if kind != "Untyped":
                label += f" - {kind}"
            series_rows.append({"series_id": series_id, "SeriesLabel": label,
                                "_date": subset["_date"].min()})

    series = pd.DataFrame(series_rows, columns=series_cols + ["_date"])
    series = series.sort_values("_date", ascending=False).drop(columns="_date").reset_index(drop=True)
    games = games.sort_values(["_date", "game_id"], ascending=[False, False])
    return games[game_cols].reset_index(drop=True), series


def strike_locations(season: str, cycle: str, game_types_selected,
                     catcher: str | None, call_type: str,
                     batter_side: str = "All") -> pd.DataFrame:
    """Return located stolen/lost strikes for one catcher or the whole team."""
    if call_type not in {"Stolen Strike", "Lost Strike"}:
        return pd.DataFrame()
    start, end = cycle_bounds(season, cycle)
    frame = _pitches(start, end)
    selected = set(game_types_selected or [])
    if selected and not frame.empty:
        frame = frame[frame["game_type"].isin(selected)]
    if batter_side in {"Left", "Right"} and not frame.empty:
        frame = frame[frame["batter_side"] == batter_side]
    if catcher and catcher != "LMU Team Total" and not frame.empty:
        names = frame["catcher_name"].astype("string").str.split().str.join(" ")
        frame = frame.loc[names == catcher]
    if frame.empty:
        return frame
    if call_type == "Stolen Strike":
        frame = frame[frame["pitch_call"] == "StrikeCalled"]
    else:
        frame = frame[frame["pitch_call"] == "BallCalled"]
    frame = frame.loc[
        frame["plate_loc_side"].notna() & frame["plate_loc_height"].notna()
    ]
    if frame.empty:
        return frame
    located = C.add_framing_cols(frame)
    return located.loc[
        (located["CallType"] == call_type)
        & located["plate_loc_side"].notna()
        & located["plate_loc_height"].notna()
    ]


def _rate(numerator: int, denominator: int):
    return round(100.0 * numerator / denominator, 1) if denominator else None


def _row(name: str, pitches: pd.DataFrame) -> dict:
    framing = C.framing_table(pitches)
    located = pitches
    if not pitches.empty:
        located = C.add_framing_cols(pitches)
        located = located[located["plate_loc_side"].notna()
                          & located["plate_loc_height"].notna()]
    slaa = catching_caps.slaa_summary(pitches)
    stealing = C.caught_stealing_summary(pitches)
    events = C.caught_stealing_events(pitches)
    row = {
        "catcher": name,
        "pitches": int(len(pitches)),
        "taken": int(slaa["taken"]),
        "attempts": int(stealing["attempts"]),
        "strikes_stolen": int((located["CallType"] == "Stolen Strike").sum()) if not located.empty else 0,
        "strikes_lost": int((located["CallType"] == "Lost Strike").sum()) if not located.empty else 0,
        "slaa": float(slaa["slaa"]),
        "sl_plus": slaa["sl_plus"],
        "net_strikes": int(framing["net_strikes"]),
        "lost_pct": framing["steal_pct"],
        "cs_pct": stealing["cs_pct"],
        "avg_pop": stealing["avg_pop"],
        "avg_exchange": None,
        "avg_throw": None,
    }
    if not events.empty:
        exchanges = events["exchange_time"].dropna()
        throws = events["throw_speed"].dropna()
        row["avg_exchange"] = round(float(exchanges.mean()), 2) if not exchanges.empty else None
        row["avg_throw"] = round(float(throws.mean()), 1) if not throws.empty else None
    return row


def _eligible(row: dict, sample: str) -> bool:
    if sample == "taken":
        return row["taken"] >= MIN_TAKEN_FOR_LEADER
    return row["attempts"] >= MIN_STEAL_ATTEMPTS_FOR_LEADER


def board(season: str, cycle: str, game_types_selected=None,
          batter_side: str = "All") -> dict:
    start, end = cycle_bounds(season, cycle)
    frame = _pitches(start, end)
    selected = set(game_types_selected or [])
    if selected and not frame.empty:
        frame = frame[frame["game_type"].isin(selected)]
    if batter_side in {"Left", "Right"} and not frame.empty:
        frame = frame[frame["batter_side"] == batter_side]

    rows = []
    if not frame.empty:
        names = frame["catcher_name"].astype("string").str.split().str.join(" ")
        frame = frame.assign(catcher_name=names)
        for name, pitches in frame.groupby("catcher_name", sort=True):
            if pd.notna(name) and str(name).strip():
                rows.append(_row(str(name), pitches))

    total = _row("LMU Team Total", frame) if not frame.empty else {
        "catcher": "LMU Team Total", "pitches": 0, "taken": 0, "attempts": 0,
        **{key: None for key, _label, _higher, _sample in METRICS},
    }
    total["kind"] = "team_total"
    for row in rows:
        row["kind"] = "catcher"

    best = {}
    for key, _label, higher, sample in METRICS:
        eligible = [r[key] for r in rows if _eligible(r, sample) and r.get(key) is not None]
        if eligible:
            best[key] = max(eligible) if higher else min(eligible)
    baseline = {key: total.get(key) for key, _label, _higher, _sample in METRICS}
    return {"total": total, "catchers": rows,
            "best": best, "baseline": baseline}
