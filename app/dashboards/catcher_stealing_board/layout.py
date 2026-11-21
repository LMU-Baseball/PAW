"""Caught-stealing leaderboard page."""
from datetime import date

from dash import dcc, html
from flask_login import current_user

from app.data import catcher_framing_board as FB
from app.data import catcher_framing_page as FP
from app.data import catcher_process_board as CP
from app.data import seasons, velo_board
from app.data import video as videodata
from app.dashboards import shell
from app.dashboards.process_board.layout import process_header
from app.dashboards.catcher_framing_board import tables
from app.dashboards.video import component as videotab


def serve_layout():
    if not current_user.is_authenticated:
        return html.Div("Please log in.")
    season = seasons.season_label_for(date.today().isoformat())
    cycle = velo_board.velo_cycle_for_date(date.today())
    start, end = CP.cycle_bounds(season, cycle)
    types = CP.game_types(start, end)
    pitches = FB.filtered_pitches(season, cycle, types)
    games, series = CP.game_series_catalog(pitches)
    framing = FB.leaderboard(pitches)
    catcher_options = [{"label": n, "value": n}
                       for n in framing.sort_values("pitches", ascending=False).catcher.tolist()]
    catcher = catcher_options[0]["value"] if catcher_options else None
    return html.Div([
        shell.header(back_href="/catching", back_label="â† Catching"),
        process_header("ALL THINGS PROCESS", "Caught Stealing Leaderboard"),
        html.Div([
            _dropdown("Season", "csboard-season",
                      [{"label": s, "value": s} for s in seasons.available_seasons()], season),
            _dropdown("Cycle", "csboard-cycle", [{"label": c, "value": c} for c in CP.CYCLES], cycle),
            _dropdown("Game Type", "csboard-game-types",
                      [{"label": t, "value": t} for t in types], types, multi=True),
            _dropdown("Series", "csboard-series-select",
                      [{"label": r.SeriesLabel, "value": r.series_id} for r in series.itertuples()],
                      [], multi=True, placeholder="All series"),
            _dropdown("Game", "csboard-game-select",
                      [{"label": r.GameLabel, "value": r.game_id} for r in games.itertuples()],
                      [], multi=True, placeholder="All games"),
            _dropdown("Batter Side", "csboard-batter-side", _opts(["All", "Left", "Right"]), "All"),
            _dropdown("Pitcher Hand", "csboard-pitcher-hand", _opts(["All", "Left", "Right"]), "All"),
            _dropdown("Pitch Type", "csboard-pitch-speed", _opts(["All", "Fastball", "Offspeed"]), "All"),
        ], style={"display": "flex", "gap": "18px", "justifyContent": "center", "alignItems": "flex-start",
                  "flexWrap": "wrap", "padding": "14px", "borderBottom": f"2px solid {shell.CRIMSON}"}),
        tables.leaderboard_legend(),
        html.Div(tables.stealing_leaderboard_table(FP.stealing_board(pitches), "csboard-leaderboard"),
                 id="csboard-table-wrap", style={"padding": "10px 18px"}),
        html.Div([html.Label("Selected catcher", style={"fontWeight": "bold"}),
                  dcc.Dropdown(id="csboard-catcher", options=catcher_options,
                               value=catcher, clearable=False, style={"minWidth": "250px"})],
                 style={"display": "flex", "gap": "10px", "alignItems": "center",
                        "justifyContent": "center", "padding": "10px"}),
        html.H2("Caught Stealing Video Log", style={"textAlign": "center", "color": shell.CRIMSON}),
        html.P("Every logged caught-stealing play for the selected catcher, ordered from fastest to slowest Pop Time. Select a row to load its video when available.",
               style={"textAlign": "center", "color": "#555", "fontSize": "14px", "margin": "0 14px 10px"}),
        html.Div([
            html.Div(tables.caught_stealing_log(FP.caught_stealing_log(pitches, catcher)),
                     id="csboard-log-wrap", style={"flex": "1.3", "minWidth": "420px"}),
            html.Div(videotab.media_panel("cslog", videodata.CATCHER_ANGLES),
                     style={"flex": "1", "minWidth": "420px"}),
        ], style={"display": "flex", "gap": "16px", "alignItems": "flex-start",
                  "flexWrap": "wrap", "padding": "0 16px 20px"}),
    ])


def _opts(values):
    return [{"label": x, "value": x} for x in values]


def _dropdown(label, component_id, options, value, multi=False, placeholder=None):
    from dash import dcc
    return html.Div([html.Label(label, style={"fontWeight": "bold"}),
                     dcc.Dropdown(id=component_id, options=options, value=value,
                                  multi=multi, clearable=multi, placeholder=placeholder,
                                  style={"minWidth": "190px"})])
