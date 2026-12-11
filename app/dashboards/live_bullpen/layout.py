"""Live Bullpens page: pick a pitcher and a date, then enter each set pitch by
pitch. Coaches edit; everyone else sees the same page read-only."""
from __future__ import annotations

from datetime import date

from dash import dcc, html
from flask_login import current_user

from app.data import live_bullpen as LB
from app.data import seasons
from app.dashboards import shell
from app.dashboards.live_bullpen import tables
from app.dashboards.pitching import selectors

_LABEL = {"color": shell.CRIMSON, "fontWeight": "bold", "fontSize": "13px",
          "display": "block", "marginBottom": "4px"}
_CARD = {"background": "rgba(255,255,255,.95)", "border": "1px solid #ddd", "borderRadius": "8px",
         "padding": "12px 14px", "boxShadow": "0 1px 4px rgba(0,0,0,.08)"}


def _is_coach() -> bool:
    return bool(getattr(current_user, "is_coach", False))


def _field(label, child) -> html.Div:
    return html.Div([html.Label(label, style=_LABEL), child])


def set_card(n: int, rows: list[dict], script_type, script_number, script_opts, editable: bool):
    controls = html.Div([
        _field("Script Type", dcc.Dropdown(
            id=f"lb-set{n}-type", options=[{"label": t, "value": t} for t in LB.SCRIPT_TYPES],
            value=script_type, disabled=not editable, placeholder="Pick a type",
            style={"minWidth": "170px"})),
        _field("Script", dcc.Dropdown(
            id=f"lb-set{n}-script", options=script_opts, value=script_number,
            disabled=not editable, placeholder="Built on the Bluff script",
            style={"minWidth": "220px"})),
    ], style={"display": "flex", "gap": "14px", "flexWrap": "wrap", "marginBottom": "10px"})
    add = html.Button("Add Row", id=f"lb-set{n}-add", n_clicks=0,
                      style={"backgroundColor": shell.BLUE, "color": "#fff", "border": "none",
                             "borderRadius": "4px", "padding": "6px 16px", "marginTop": "8px",
                             "cursor": "pointer", "display": "inline-block" if editable else "none"})
    return html.Div([
        html.H3(f"Set {n}", style={"color": shell.CRIMSON, "margin": "0 0 8px"}),
        controls,
        tables.set_table(n, rows, editable),
        add,
        html.Div(tables.summary_line(rows), id=f"lb-set{n}-summary"),
    ], style={**_CARD, "flex": "1 1 420px", "minWidth": "0"})


def serve_layout():
    if not current_user.is_authenticated:
        return html.Div("Please log in.")
    coach = _is_coach()
    own = getattr(current_user, "trackman_id", None)
    pitchers = selectors.pitcher_options(is_coach=coach, own_trackman_id=own,
                                         season=seasons.current_season())
    player = selectors.resolve_pitcher(None, is_coach=coach, own_trackman_id=own)
    if player not in {p["value"] for p in pitchers}:
        player = pitchers[0]["value"] if pitchers else None
    today = date.today().isoformat()
    pen = (LB.read_pen(player, today) if player is not None
           else {"sets": {n: {} for n in range(1, LB.N_SETS + 1)},
                 "pitches": {n: [] for n in range(1, LB.N_SETS + 1)}})
    saved = LB.pen_dates(player) if player is not None else []
    history = LB.velo_history(player, today) if player is not None else {}

    filters = html.Div([
        _field("Pitcher", dcc.Dropdown(id="lb-pitcher", options=pitchers, value=player,
                                       clearable=False, style={"minWidth": "220px"})),
        _field("Date", dcc.DatePickerSingle(id="lb-date", date=today, display_format="MM/DD/YYYY")),
        _field("Saved pens", dcc.Dropdown(id="lb-saved", options=[{"label": d, "value": d}
                                                                  for d in saved],
                                          placeholder="Open a saved pen",
                                          style={"minWidth": "180px"})),
    ], style={"display": "flex", "gap": "20px", "justifyContent": "center", "alignItems": "flex-end",
              "flexWrap": "wrap", "padding": "14px", "borderBottom": f"2px solid {shell.CRIMSON}"})

    sets = []
    for n in range(1, LB.N_SETS + 1):
        info = pen["sets"].get(n) or {}
        opts = LB.script_options(player, today, info.get("script_type")) if player is not None else []
        sets.append(set_card(n, pen["pitches"][n], info.get("script_type"),
                             info.get("script_number"), opts, coach))

    save_row = html.Div([
        html.Button("Save Pen", id="lb-save", n_clicks=0, style={
            "backgroundColor": shell.CRIMSON, "color": "#fff", "border": "none",
            "borderRadius": "4px", "padding": "10px 26px", "fontWeight": "bold",
            "fontSize": "15px", "cursor": "pointer", "textTransform": "uppercase",
            "letterSpacing": "1px", "display": "inline-block" if coach else "none"}),
        html.Div(id="lb-status", style={"color": shell.CRIMSON, "fontSize": "14px",
                                        "fontWeight": "bold", "marginTop": "8px"}),
    ], style={"padding": "4px 16px 28px", "textAlign": "center"})

    return html.Div([
        shell.header(back_href="/pitching", back_label="← Pitching"),
        html.H2("Live Bullpens", style={"textAlign": "center", "color": shell.CRIMSON,
                                        "fontFamily": "Teko, sans-serif", "fontSize": "40px",
                                        "margin": "16px 0 0", "letterSpacing": "2px"}),
        html.P("Game mound, hitter in the box. Coaches enter each pitch; save when the pen is done.",
               style={"textAlign": "center", "color": "#555", "margin": "2px 12px 6px"}),
        filters,
        html.Div(tables.history_line(history), id="lb-history",
                 style={"textAlign": "center", "padding": "10px"}),
        html.Div(sets, className="paw-chart-row",
                 style={"display": "flex", "gap": "16px", "padding": "6px 16px",
                        "alignItems": "flex-start"}),
        html.Div([html.H3("Total", style={"color": shell.CRIMSON, "margin": "0 0 6px"}),
                  html.Div(tables.totals(pen["pitches"]), id="lb-total")],
                 style={**_CARD, "margin": "16px"}),
        save_row,
    ])
