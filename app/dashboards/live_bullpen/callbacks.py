"""Live Bullpens interactivity. Every write re-checks that the viewer is a
coach; the page only hides the controls."""
from __future__ import annotations

from dash import Input, Output, State, no_update
from flask_login import current_user

from app.data import live_bullpen as LB
from app.dashboards.live_bullpen import tables

SETS = range(1, LB.N_SETS + 1)


def _is_coach() -> bool:
    return bool(getattr(current_user, "is_coach", False))


def renumbered(rows):
    """Rows numbered 1..n, or None when they already are."""
    rows = rows or []
    if all(r.get("pitch_no") == i for i, r in enumerate(rows, start=1)):
        return None
    return [{**r, "pitch_no": i} for i, r in enumerate(rows, start=1)]


def load(pitcher, pen_date):
    """Everything the page shows for one pitcher + date."""
    if pitcher is None or not pen_date:
        empty = tables.padded_rows([])
        return ([empty] * LB.N_SETS, [None] * LB.N_SETS, [None] * LB.N_SETS, [], {})
    pen = LB.read_pen(pitcher, pen_date)
    data = [tables.padded_rows(pen["pitches"][n]) for n in SETS]
    types = [pen["sets"][n]["script_type"] for n in SETS]
    scripts = [pen["sets"][n]["script_number"] for n in SETS]
    saved = [{"label": d, "value": d} for d in LB.pen_dates(pitcher)]
    return data, types, scripts, saved, LB.velo_history(pitcher, pen_date)


def save(pitcher, pen_date, types, scripts, set_data, updated_by=None) -> str:
    if pitcher is None or not pen_date:
        return "Pick a pitcher and a date first."
    sets = {n: {"script_type": types[i], "script_number": scripts[i]}
            for i, n in enumerate(SETS)}
    pitches = {n: set_data[i] or [] for i, n in enumerate(SETS)}
    try:
        count = LB.save_pen(pitcher, pen_date, sets, pitches, updated_by=updated_by)
    except ValueError as e:
        return f"Not saved: {e}"
    return f"Saved {count} pitch{'es' if count != 1 else ''} for {pen_date}."


def fill_from_script(script_number, pitcher, pen_date, rows, prefill):
    """Picking a script fills the set's pitch types, but never over anything
    a coach typed. Returns (rows, prefill) or no_update for both."""
    if not _is_coach() or not LB.untouched(rows, prefill):
        return no_update, no_update
    filled = LB.script_rows(pitcher, pen_date, script_number)
    return tables.padded_rows(filled), [r["pitch_type"] for r in filled]


def register_callbacks(app) -> None:
    @app.callback(
        *[Output(f"lb-set{n}-table", "data") for n in SETS],
        *[Output(f"lb-set{n}-type", "value") for n in SETS],
        *[Output(f"lb-set{n}-script", "value") for n in SETS],
        Output("lb-saved", "options"),
        Output("lb-history", "children"),
        Output("lb-status", "children"),
        *[Output(f"lb-set{n}-prefill", "data") for n in SETS],
        Input("lb-pitcher", "value"),
        Input("lb-date", "date"),
        prevent_initial_call=True,
    )
    def _on_pick(pitcher, pen_date):
        data, types, scripts, saved, history = load(pitcher, pen_date)
        return (*data, *types, *scripts, saved, tables.history_line(history), "",
                *[[] for _ in SETS])

    @app.callback(Output("lb-date", "date"), Input("lb-saved", "value"),
                  prevent_initial_call=True)
    def _open_saved(value):
        return value or no_update

    for n in SETS:
        @app.callback(Output(f"lb-set{n}-script", "options"),
                      Input("lb-pitcher", "value"), Input("lb-date", "date"),
                      Input(f"lb-set{n}-type", "value"))
        def _script_options(pitcher, pen_date, script_type):
            return LB.script_options(pitcher, pen_date, script_type)

        @app.callback(Output(f"lb-set{n}-table", "data", allow_duplicate=True),
                      Output(f"lb-set{n}-prefill", "data", allow_duplicate=True),
                      Input(f"lb-set{n}-script", "value"),
                      State("lb-pitcher", "value"), State("lb-date", "date"),
                      State(f"lb-set{n}-table", "data"),
                      State(f"lb-set{n}-prefill", "data"),
                      prevent_initial_call=True)
        def _fill_from_script(script_number, pitcher, pen_date, rows, prefill):
            return fill_from_script(script_number, pitcher, pen_date, rows, prefill)

        @app.callback(Output(f"lb-set{n}-table", "data", allow_duplicate=True),
                      Input(f"lb-set{n}-add", "n_clicks"),
                      State(f"lb-set{n}-table", "data"),
                      prevent_initial_call=True)
        def _add_row(n_clicks, rows):
            if not n_clicks or not _is_coach():
                return no_update
            rows = list(rows or [])
            return rows + [{**LB.blank_row(), "pitch_no": len(rows) + 1}]

        @app.callback(Output(f"lb-set{n}-table", "data", allow_duplicate=True),
                      Output(f"lb-set{n}-summary", "children"),
                      Output(f"lb-set{n}-table", "dropdown"),
                      Input(f"lb-set{n}-table", "data"),
                      prevent_initial_call=True)
        def _on_rows(rows):
            fixed = renumbered(rows)
            return ((no_update if fixed is None else fixed), tables.summary_line(rows or []),
                    tables.dropdowns(rows or []))

    @app.callback(Output("lb-total", "children"),
                  *[Input(f"lb-set{n}-table", "data") for n in SETS])
    def _total(*set_data):
        return tables.totals({n: rows or [] for n, rows in zip(SETS, set_data)})

    @app.callback(
        Output("lb-status", "children", allow_duplicate=True),
        Output("lb-saved", "options", allow_duplicate=True),
        Input("lb-save", "n_clicks"),
        State("lb-pitcher", "value"),
        State("lb-date", "date"),
        *[State(f"lb-set{n}-type", "value") for n in SETS],
        *[State(f"lb-set{n}-script", "value") for n in SETS],
        *[State(f"lb-set{n}-table", "data") for n in SETS],
        prevent_initial_call=True,
    )
    def _on_save(n_clicks, pitcher, pen_date, *rest):
        if not n_clicks or not _is_coach():
            return no_update, no_update
        k = LB.N_SETS
        types, scripts, set_data = list(rest[:k]), list(rest[k:2 * k]), list(rest[2 * k:])
        message = save(pitcher, pen_date, types, scripts, set_data,
                       updated_by=getattr(current_user, "id", None))
        saved = ([{"label": d, "value": d} for d in LB.pen_dates(pitcher)]
                 if pitcher is not None else no_update)
        return message, saved
