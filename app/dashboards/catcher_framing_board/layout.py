"""Framing leaderboard, caught-stealing video log, and pitch location detail."""
from datetime import date

from dash import dcc, html
from flask_login import current_user

from app.data import catcher_framing_board as FB
from app.data import catcher_framing_page as FP
from app.data import catcher_process_board as CP
from app.data import seasons, velo_board
from app.dashboards import shell
from app.dashboards.catcher_framing_board import charts, tables
from app.dashboards.process_board.layout import process_header


def serve_layout():
    if not current_user.is_authenticated:
        return html.Div("Please log in.")
    season = seasons.season_label_for(date.today().isoformat())
    cycle = velo_board.velo_cycle_for_date(date.today())
    start, end = CP.cycle_bounds(season, cycle)
    types = CP.game_types(start, end)
    pitches = FB.filtered_pitches(season, cycle, types)
    games, series = CP.game_series_catalog(pitches)
    framing = FP.framing_board(pitches)
    names = sorted(framing["players"], key=lambda r: r["pitches"], reverse=True)
    names = [row["catcher"] for row in names]
    catcher = names[0] if names else None
    selected = FB.catcher_pitches(pitches, catcher)
    filters = html.Div([
        _dropdown("Season", "cframe-season",
                  [{"label": s, "value": s} for s in seasons.available_seasons()], season),
        _dropdown("Cycle", "cframe-cycle", [{"label": c, "value": c} for c in CP.CYCLES], cycle),
        _dropdown("Game Type", "cframe-game-types",
                  [{"label": t, "value": t} for t in types], types, multi=True),
        _dropdown("Series", "cframe-series-select",
                  [{"label": r.SeriesLabel, "value": r.series_id} for r in series.itertuples()],
                  [], multi=True, placeholder="All series"),
        _dropdown("Game", "cframe-game-select",
                  [{"label": r.GameLabel, "value": r.game_id} for r in games.itertuples()],
                  [], multi=True, placeholder="All games"),
        _dropdown("Batter Side", "cframe-batter-side", _opts(["All", "Left", "Right"]), "All"),
        _dropdown("Pitcher Hand", "cframe-pitcher-hand", _opts(["All", "Left", "Right"]), "All"),
        _dropdown("Pitch Type", "cframe-pitch-speed", _opts(["All", "Fastball", "Offspeed"]), "All"),
    ], style={"display": "flex", "gap": "18px", "justifyContent": "center", "alignItems": "flex-start",
              "flexWrap": "wrap", "padding": "14px", "borderBottom": f"2px solid {shell.CRIMSON}"})

    return html.Div([
        shell.header(back_href="/catching", back_label="← Catching"),
        process_header("ALL THINGS PROCESS", "Framing Leaderboard"),
        filters,
        html.H2("Framing Leaderboard", style={"textAlign": "center", "color": shell.CRIMSON}),
        tables.leaderboard_legend(),
        html.Div(tables.framing_table(framing), id="cframe-framing-board",
                 style={"padding": "0 18px 6px"}),
        html.P("SLAA is actual called strikes minus expected called strikes on located taken pitches; positive SLAA means more strikes than expected. "
               "SL+ is actual divided by expected called strikes, with 100 as expected average.",
               style={"textAlign": "center", "color": "#555", "fontSize": "14px", "margin": "4px 14px 20px"}),
        html.Div([html.Label("Selected catcher", style={"fontWeight": "bold"}),
                  dcc.Dropdown(id="cframe-catcher",
                               options=[{"label": n, "value": n} for n in names],
                               value=catcher, clearable=False, style={"minWidth": "250px"})],
                 style={"display": "flex", "gap": "10px", "alignItems": "center",
                        "justifyContent": "center", "padding": "10px"}),
        html.H3("Catcher Framing Detail", style={"textAlign": "center", "color": shell.CRIMSON}),
        html.Div([
            dcc.RadioItems(id="cframe-view-mode", options=[
                {"label": " Heat zones", "value": "heatmap"},
                {"label": " Exact pitches", "value": "pitches"}],
                value="pitches", inline=True, labelStyle={"marginRight": "18px"}),
            html.Div([html.Label("Show: ", style={"fontWeight": "bold"}),
                      dcc.Dropdown(id="cframe-event-filter", options=[
                          {"label": "Stolen and lost", "value": "All"},
                          {"label": "Strikes stolen", "value": "Stolen Strike"},
                          {"label": "Strikes lost", "value": "Lost Strike"}],
                          value="All", clearable=False, style={"minWidth": "180px"})],
                     id="cframe-event-filter-wrap",
                     style={"display": "flex", "alignItems": "center", "gap": "6px"}),
            html.Div([html.Span("Key: ", style={"fontWeight": "bold"}),
                      html.Span("●", style={"color": "#c62828", "fontSize": "21px", "verticalAlign": "middle"}),
                      html.Span(" Stolen", style={"color": "#c62828", "fontWeight": "bold", "marginRight": "14px"}),
                      html.Span("●", style={"color": "#1565c0", "fontSize": "21px", "verticalAlign": "middle"}),
                      html.Span(" Lost", style={"color": "#1565c0", "fontWeight": "bold"})],
                     id="cframe-event-legend",
                     title="Red balls mark strikes stolen; blue balls mark strikes lost."),
        ], style={"display": "flex", "gap": "16px", "alignItems": "center",
                  "justifyContent": "center", "flexWrap": "wrap", "padding": "12px 20px"}),
        dcc.Loading(dcc.Graph(id="cframe-location-graph",
            figure=charts.exact_framing_pitches(selected, f"Exact Pitch Locations — {catcher or 'Catcher'}"),
            config={"displayModeBar": False}), type="circle", color=shell.CRIMSON),
        html.Div([
            html.H3("Selected Pitch — Centerfield Camera",
                    style={"textAlign": "center", "color": shell.CRIMSON}),
            html.P("Click a pitch above to load its centerfield video.",
                   id="cframe-video-hint",
                   style={"textAlign": "center", "color": "#555"}),
            html.Video(id="cframe-video-player", controls=True, preload="metadata",
                       style={"display": "block", "width": "min(100%, 900px)",
                              "maxHeight": "520px", "margin": "0 auto 20px",
                              "backgroundColor": "#000", "borderRadius": "8px"}),
        ], style={"padding": "0 18px"}),
        html.H3("Framing by Attack Zone", style={"textAlign": "center", "color": shell.CRIMSON}),
        html.P("Taken pitches, SLAA, and called strike rate by location group.",
               style={"textAlign": "center", "color": "#555", "fontSize": "14px"}),
        html.Div(tables.zone_grid(FB.zone_breakdown(selected)), id="cframe-zone-grid"),
    ])


def _opts(values):
    return [{"label": x, "value": x} for x in values]


def _dropdown(label, component_id, options, value, multi=False, placeholder=None):
    return html.Div([html.Label(label, style={"fontWeight": "bold"}),
                     dcc.Dropdown(id=component_id, options=options, value=value,
                                  multi=multi, clearable=multi, placeholder=placeholder,
                                  style={"minWidth": "190px"})])
