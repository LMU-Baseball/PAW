import pandas as pd

from app.data import catcher_process_board as CP
from app.data import catcher_framing_board as FB
from app.data.process_board import LMU_PITCHER_TEAM


def test_game_series_catalog_groups_consecutive_games_and_splits_separate_sets():
    pitches = pd.DataFrame({
        "game_id": ["g1", "g2", "g3", "g4"],
        "game_date": ["2026-03-01", "2026-03-02", "2026-03-04", "2026-03-10"],
        "home_team": [LMU_PITCHER_TEAM] * 4,
        "away_team": ["OPP"] * 4,
        "game_type": ["Game"] * 4,
    })

    games, series = CP.game_series_catalog(pitches)

    assert games.set_index("game_id").loc["g1", "series_id"] == \
        games.set_index("game_id").loc["g2", "series_id"]
    assert games.set_index("game_id").loc["g2", "series_id"] == \
        games.set_index("game_id").loc["g3", "series_id"]
    assert games.set_index("game_id").loc["g3", "series_id"] != \
        games.set_index("game_id").loc["g4", "series_id"]
    assert len(series) == 2
    assert "3 games" in series.iloc[1]["SeriesLabel"]


def test_framing_pitches_intersect_game_and_series_filters(monkeypatch):
    pitches = pd.DataFrame({
        "game_id": ["g1", "g2", "g3", "g4"],
        "game_date": ["2026-03-01", "2026-03-02", "2026-03-04", "2026-03-10"],
        "home_team": [LMU_PITCHER_TEAM] * 4,
        "away_team": ["OPP"] * 4,
        "game_type": ["Game"] * 4,
        "batter_side": ["Left"] * 4,
        "pitcher_throws": ["Right"] * 4,
        "tagged_pitch_type": ["FourSeamFastBall"] * 4,
    })
    games, _series = CP.game_series_catalog(pitches)
    series_id = games.set_index("game_id").loc["g1", "series_id"]
    monkeypatch.setattr(CP, "cycle_bounds", lambda _season, _cycle: ("start", "end"))
    monkeypatch.setattr(CP, "_pitches", lambda _start, _end: pitches.copy())

    selected = FB.filtered_pitches("season", "cycle", ["Game"], game_ids=["g2"],
                                   series_ids=[series_id])

    assert selected["game_id"].tolist() == ["g2"]
