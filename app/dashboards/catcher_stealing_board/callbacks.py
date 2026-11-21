"""Caught-stealing leaderboard filters."""
from dash import Input, Output, State

from app.data import catcher_framing_board as FB
from app.data import catcher_framing_page as FP
from app.data import catcher_process_board as CP
from app.data import video as videodata
from app.dashboards.catcher_framing_board import tables
from app.dashboards.video import component as videotab


def register_callbacks(app):
    @app.callback(Output("csboard-game-types", "options"), Output("csboard-game-types", "value"),
                  Input("csboard-season", "value"), Input("csboard-cycle", "value"),
                  prevent_initial_call=True)
    def _window_changed(season, cycle):
        types = CP.game_types(*CP.cycle_bounds(season, cycle))
        return ([{"label": t, "value": t} for t in types], types)

    @app.callback(Output("csboard-game-select", "options"),
                  Output("csboard-game-select", "value"),
                  Output("csboard-series-select", "options"),
                  Output("csboard-series-select", "value"),
                  Input("csboard-season", "value"), Input("csboard-cycle", "value"),
                  Input("csboard-game-types", "value"),
                  State("csboard-game-select", "value"),
                  State("csboard-series-select", "value"))
    def _game_series_options(season, cycle, game_types, picked_games, picked_series):
        pitches = FB.filtered_pitches(season, cycle, game_types)
        games, series = CP.game_series_catalog(pitches)
        game_options = [{"label": r.GameLabel, "value": r.game_id} for r in games.itertuples()]
        series_options = [{"label": r.SeriesLabel, "value": r.series_id} for r in series.itertuples()]
        valid_games = {option["value"] for option in game_options}
        valid_series = {option["value"] for option in series_options}
        return (game_options, [x for x in (picked_games or []) if x in valid_games],
                series_options, [x for x in (picked_series or []) if x in valid_series])

    @app.callback(Output("csboard-table-wrap", "children"),
                  Output("csboard-catcher", "options"), Output("csboard-catcher", "value"),
                  Output("csboard-log-wrap", "children"),
                  Input("csboard-season", "value"), Input("csboard-cycle", "value"),
                  Input("csboard-game-types", "value"), Input("csboard-batter-side", "value"),
                  Input("csboard-pitcher-hand", "value"), Input("csboard-pitch-speed", "value"),
                  Input("csboard-game-select", "value"), Input("csboard-series-select", "value"),
                  Input("csboard-catcher", "value"))
    def _update(season, cycle, game_types, batter_side, pitcher_hand, pitch_speed,
                game_ids, series_ids, catcher):
        pitches = FB.filtered_pitches(season, cycle, game_types, batter_side, pitcher_hand,
                                      pitch_speed, game_ids, series_ids)
        board = FP.stealing_board(pitches)
        catcher_frame = FB.leaderboard(pitches)
        names = catcher_frame.sort_values("pitches", ascending=False).catcher.tolist()
        options = [{"label": n, "value": n} for n in names]
        catcher = catcher if catcher in names else (names[0] if names else None)
        return (tables.stealing_leaderboard_table(board, "csboard-leaderboard"),
                options, catcher, tables.caught_stealing_log(FP.caught_stealing_log(pitches, catcher)))

    videotab.register_callbacks(app, "cslog", default_angle="HomeBehind",
                                angles=videodata.CATCHER_ANGLES)
