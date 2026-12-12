"""Live Bullpen tables: the per-set pitch entry grid and the summaries."""
from __future__ import annotations

from dash import dash_table, html

from app.dashboards.shell import BLUE, CRIMSON
from app.data import live_bullpen as LB

_CELL = {"fontFamily": "Teko, Arial, sans-serif", "fontSize": "17px", "padding": "4px 8px",
         "textAlign": "center", "border": "1px solid #ddd", "minWidth": "70px"}
_HEADER = {"backgroundColor": CRIMSON, "color": "white", "fontWeight": "bold",
           "fontFamily": "Teko, Arial, sans-serif", "fontSize": "17px", "textAlign": "center"}


def _opts(values) -> list[dict]:
    return [{"label": v, "value": v} for v in values]


def padded_rows(rows: list[dict], minimum: int = LB.DEFAULT_ROWS) -> list[dict]:
    """Saved rows plus blank ones up to `minimum`, numbered from 1."""
    out = [dict(r) for r in rows or []]
    while len(out) < minimum:
        out.append(LB.blank_row())
    for i, r in enumerate(out, start=1):
        r["pitch_no"] = i
    return out


def set_table(set_number: int, rows: list[dict], editable: bool) -> dash_table.DataTable:
    return dash_table.DataTable(
        id=f"lb-set{set_number}-table",
        columns=[
            {"name": "#", "id": "pitch_no", "editable": False},
            {"name": "Script", "id": "cue", "editable": False},
            {"name": "Pitch Type", "id": "pitch_type", "presentation": "dropdown"},
            {"name": "Velo", "id": "velo", "type": "numeric"},
            {"name": "Ball/Strike", "id": "result", "presentation": "dropdown"},
            {"name": "Swinging?", "id": "swinging", "presentation": "dropdown"},
        ],
        data=padded_rows(rows),
        editable=editable,
        row_deletable=editable,
        dropdown={"pitch_type": {"options": _opts(LB.PITCH_TYPES)},
                  "result": {"options": _opts(LB.RESULTS)},
                  "swinging": {"options": _opts(LB.SWING)}},
        style_table={"overflowX": "auto"},
        style_header=_HEADER,
        style_cell=_CELL,
        style_cell_conditional=[{"if": {"column_id": "pitch_no"}, "minWidth": "36px",
                                 "width": "36px", "color": "#777"},
                                {"if": {"column_id": "cue"}, "color": "#777",
                                 "fontStyle": "italic"}],
        style_data_conditional=[
            {"if": {"filter_query": "{result} = 'Strike'", "column_id": "result"},
             "backgroundColor": "#f8dddd"},
            {"if": {"filter_query": "{result} = 'Ball'", "column_id": "result"},
             "backgroundColor": "#e1ebf7"},
        ],
        css=[{"selector": ".Select-menu-outer", "rule": "display: block !important"},
             {"selector": ".dash-spreadsheet td div", "rule": "justify-content: center"}],
    )


def _fmt(value, suffix=""):
    return "—" if value is None else f"{value}{suffix}"


def summary_line(rows: list[dict]) -> html.Div:
    s = LB.summarize(rows)
    parts = [("Pitches", _fmt(s["pitches"])), ("Strike %", _fmt(s["strike_pct"], "%")),
             ("Swings", _fmt(s["swings"])), ("Max velo", _fmt(s["max_velo"])),
             ("Avg velo", _fmt(s["avg_velo"]))]
    return html.Div([html.Span([html.Strong(f"{k}: "), v], style={"marginRight": "16px"})
                     for k, v in parts],
                    style={"fontSize": "15px", "padding": "6px 2px", "color": "#333"})


def history_line(history: dict) -> html.Div:
    if history.get("last") is None:
        return html.Div("No earlier live pens saved for this pitcher.",
                        style={"color": "#777", "fontSize": "14px"})
    return html.Div([
        html.Span([html.Strong("Last pen max: "),
                   f"{history['last']:.1f} ({history['last_date']})"],
                  style={"color": BLUE, "marginRight": "18px"}),
        html.Span([html.Strong("Best: "), f"{history['best']:.1f} ({history['best_date']})"],
                  style={"color": CRIMSON}),
    ], style={"fontSize": "15px"})


def totals(set_rows: dict) -> html.Div:
    every = [r for n in sorted(set_rows) for r in set_rows[n] or []]
    by_type = LB.by_pitch_type(every)
    table = dash_table.DataTable(
        columns=[{"name": "Pitch", "id": "pitch_type"}, {"name": "#", "id": "pitches"},
                 {"name": "Avg Velo", "id": "avg_velo"}, {"name": "Max Velo", "id": "max_velo"},
                 {"name": "Strike %", "id": "strike_pct"}, {"name": "Swings", "id": "swings"}],
        data=by_type, style_header=_HEADER, style_cell=_CELL, style_table={"overflowX": "auto"},
    ) if by_type else html.Div("No pitches entered yet.", style={"color": "#777"})
    return html.Div([summary_line(every), table])
