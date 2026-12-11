"""Catcher receiving and throwing leaderboard over LMU GAMES pitches."""
from __future__ import annotations

import pandas as pd

from app.data import catching_caps
from app.data import process_board as PB
from app.data.cache import cached
from app.db import query_df

CYCLES = PB.CYCLES
MIN_TAKEN_FOR_LEADER = 50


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
