"""Filtering and single-catcher framing views."""
from dash import Input, Output, State, no_update

from app.data import catcher_framing_board as FB
from app.data import catcher_framing_page as FP
from app.data import catcher_process_board as CP
from app.data import video as videodata
from app.dashboards.catcher_framing_board import charts, tables


def register_callbacks(app):
    @app.callback(Output("cframe-video-player", "src"),
                  Output("cframe-video-hint", "children"),
                  Input("cframe-location-graph", "clickData"),
                  prevent_initial_call=True)
    def _load_centerfield_video(click_data):
        if not click_data or not click_data.get("points"):
            return no_update, no_update
        point = click_data["points"][0]
        pitch_uid = point.get("customdata")
        if isinstance(pitch_uid, (list, tuple)):
            pitch_uid = pitch_uid[0] if pitch_uid else None
        if not pitch_uid:
            return "", "This pitch does not have a video identifier."
        urls = videodata.clip_urls([str(pitch_uid)])
        centerfield = urls.get(str(pitch_uid), {}).get("Broadcast")
        if not centerfield:
            return "", "No centerfield video is available for this pitch."
        return centerfield, "Centerfield video for the selected pitch."

    @app.callback(Output("cframe-game-select", "options"),
                  Output("cframe-game-select", "value"),
                  Output("cframe-series-select", "options"),
                  Output("cframe-series-select", "value"),
                  Input("cframe-season", "value"), Input("cframe-cycle", "value"),
                  Input("cframe-game-types", "value"),
                  State("cframe-game-select", "value"),
                  State("cframe-series-select", "value"))
    def _game_series_options(season, cycle, game_types, picked_games, picked_series):
        pitches = FB.filtered_pitches(season, cycle, game_types)
        games, series = CP.game_series_catalog(pitches)
        game_options = [{"label": r.GameLabel, "value": r.game_id} for r in games.itertuples()]
        series_options = [{"label": r.SeriesLabel, "value": r.series_id} for r in series.itertuples()]
        valid_games = {option["value"] for option in game_options}
        valid_series = {option["value"] for option in series_options}
        return (game_options, [x for x in (picked_games or []) if x in valid_games],
                series_options, [x for x in (picked_series or []) if x in valid_series])

    @app.callback(Output("cframe-game-types", "options"), Output("cframe-game-types", "value"),
                  Input("cframe-season", "value"), Input("cframe-cycle", "value"),
                  prevent_initial_call=True)
    def _window_changed(season, cycle):
        types = CP.game_types(*CP.cycle_bounds(season, cycle))
        return ([{"label": t, "value": t} for t in types], types)

    @app.callback(Output("cframe-event-filter-wrap", "style"),
                  Output("cframe-event-legend", "style"),
                  Input("cframe-view-mode", "value"))
    def _pitch_controls(view_mode):
        style = {"display": "flex", "alignItems": "center", "gap": "6px"} \
            if view_mode == "pitches" else {"display": "none"}
        legend = {"display": "flex", "alignItems": "center"} \
            if view_mode == "pitches" else {"display": "none"}
        return style, legend

    @app.callback(Output("cframe-catcher", "options"), Output("cframe-catcher", "value"),
                  Output("cframe-location-graph", "figure"),
                  Output("cframe-zone-grid", "children"),
                  Input("cframe-season", "value"), Input("cframe-cycle", "value"),
                  Input("cframe-game-types", "value"), Input("cframe-batter-side", "value"),
                  Input("cframe-pitcher-hand", "value"), Input("cframe-pitch-speed", "value"),
                  Input("cframe-game-select", "value"), Input("cframe-series-select", "value"),
                  Input("cframe-catcher", "value"), Input("cframe-view-mode", "value"),
                  Input("cframe-event-filter", "value"))
    def _update(season, cycle, game_types, batter_side, pitcher_hand, pitch_speed,
                game_ids, series_ids, catcher, view_mode, event_filter):
        pitches = FB.filtered_pitches(season, cycle, game_types, batter_side, pitcher_hand,
                                      pitch_speed, game_ids, series_ids)
        board = FB.leaderboard(pitches)
        names = board.sort_values("pitches", ascending=False).catcher.tolist()
        options = [{"label": n, "value": n} for n in names]
        catcher = catcher if catcher in names else (names[0] if names else None)
        selected = FB.catcher_pitches(pitches, catcher)
        if view_mode == "pitches":
            figure = charts.exact_framing_pitches(
                selected, f"Exact Pitch Locations — {catcher or 'Catcher'}", event_filter)
        else:
            figure = charts.strike_rate_heatmap(selected, catcher or "Catcher")
        breakdown = FB.zone_breakdown(selected)
        return options, catcher, figure, tables.zone_grid(breakdown)

    @app.callback(Output("cframe-framing-board", "children"),
                  Input("cframe-season", "value"), Input("cframe-cycle", "value"),
                  Input("cframe-game-types", "value"), Input("cframe-batter-side", "value"),
                  Input("cframe-pitcher-hand", "value"), Input("cframe-pitch-speed", "value"),
                  Input("cframe-game-select", "value"), Input("cframe-series-select", "value"))
    def _update_framing_board(season, cycle, game_types, batter_side, pitcher_hand, pitch_speed,
                             game_ids, series_ids):
        pitches = FB.filtered_pitches(season, cycle, game_types, batter_side, pitcher_hand,
                                      pitch_speed, game_ids, series_ids)
        return tables.framing_table(FP.framing_board(pitches))
