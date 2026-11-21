"""Leaderboard table presentation."""
from dash import dash_table, html
from dash.dash_table.Format import Format, Scheme, Symbol
from app.dashboards.process_board.tables import LEADER, MEETS, MISSES, _HEADER

TABLE_ID = "cframe-leaderboard-table"
_PCT = Format(precision=1, scheme=Scheme.fixed).symbol(Symbol.yes).symbol_suffix("%")
_DECIMAL = Format(precision=1, scheme=Scheme.fixed)
_TIME = Format(precision=2, scheme=Scheme.fixed)
COLS = [
    ("catcher", "Catcher"), ("pitches", "Pitches"), ("taken", "Taken"),
    ("called_strike_pct", "Called Strike%"), ("slaa", "SLAA"),
    ("sl_plus", "SL+"), ("stolen", "Strikes Stolen"), ("lost", "Strikes Lost"),
]


def render(frame):
    if frame.empty:
        return html.Div("No catcher pitches match these filters.", style={"padding": "20px", "textAlign": "center"})
    data = frame.to_dict("records")
    return dash_table.DataTable(
        id=TABLE_ID, columns=[{"name": label, "id": key, "type": "numeric" if key != "catcher" else "text"}
                              for key, label in COLS], data=data, sort_action="native",
        page_size=25, style_table={"overflowX": "auto"},
        style_header={"backgroundColor": "#9A0021", "color": "white", "fontWeight": "bold", "textAlign": "center"},
        style_cell={"padding": "8px", "textAlign": "center", "fontFamily": "Teko, sans-serif", "fontSize": "16px"},
        style_data_conditional=[{"if": {"row_index": "odd"}, "backgroundColor": "#f4f4f4"}],
    )


_ZONE_DIAGRAM_LABELS = {
    "Shadow - Top": "top", "Shadow - Bottom": "bottom",
    "Shadow - Left": "left", "Shadow - Right": "right",
    "Heart": "heart", "Chase / Waste": "outer", "Strike Rate": "total",
}


def _mini_zone(zone):
    kind = _ZONE_DIAGRAM_LABELS[zone]
    cells = []
    for row in range(7):
        for col in range(7):
            if kind == "top":
                active = row == 1 and 1 <= col <= 5
            elif kind == "bottom":
                active = row == 5 and 1 <= col <= 5
            elif kind == "left":
                active = col == 1 and 2 <= row <= 4
            elif kind == "right":
                active = col == 5 and 2 <= row <= 4
            elif kind == "heart":
                active = 2 <= row <= 4 and 2 <= col <= 4
            elif kind == "outer":
                active = not (1 <= row <= 5 and 1 <= col <= 5)
            else:
                active = False
            in_strike_zone = 1 <= row <= 5 and 1 <= col <= 5
            heart = 2 <= row <= 4 and 2 <= col <= 4
            cell_border = "1px solid #d4d4d4"
            if row == 1 and in_strike_zone and col <= 5:
                cell_border = "2px solid #333"
            if row == 5 and in_strike_zone and col <= 5:
                cell_border = "2px solid #333"
            if col == 1 and in_strike_zone and row <= 5:
                cell_border = "2px solid #333"
            if col == 5 and in_strike_zone and row <= 5:
                cell_border = "2px solid #333"
            if heart and (row in (2, 4) or col in (2, 4)):
                cell_border = "1px dashed #555"
            cells.append(html.Div(style={
                "width": "13px", "height": "13px", "boxSizing": "border-box",
                "backgroundColor": "#f2a900" if active else "#fff",
                "border": cell_border,
            }))
    return html.Div([
        html.Div(cells, style={"display": "grid", "gridTemplateColumns": "repeat(7, 13px)",
                               "gridTemplateRows": "repeat(7, 13px)", "position": "relative"}),
        html.Div(style={"width": 0, "height": 0, "margin": "3px auto 8px",
                        "borderLeft": "13px solid transparent", "borderRight": "13px solid transparent",
                        "borderTop": "9px solid #444"}),
    ], style={"width": "91px", "margin": "8px auto"})


def zone_grid(summary):
    """Compact six-zone matrix modelled on Savant's zone-by-zone summary."""
    if summary.empty:
        return html.Div("No located taken pitches for this catcher and filter selection.",
                        style={"padding": "20px", "textAlign": "center"})
    rows = {r["zone"]: r for r in summary.to_dict("records")}
    zones = ["Strike Rate", "Shadow - Top", "Shadow - Bottom", "Shadow - Left",
             "Shadow - Right", "Heart", "Chase / Waste"]
    cards = []
    for zone in zones:
        row = rows.get(zone, {})
        slaa = row.get("slaa")
        tint = "#f8dddd" if slaa is not None and slaa > 0 else "#e1ebf7" if slaa is not None and slaa < 0 else "#f1f1f1"
        cards.append(html.Div([
            html.H4("Totals" if zone == "Strike Rate" else zone,
                    style={"margin": "4px 0", "minHeight": "34px", "fontSize": "17px"}),
            _mini_zone(zone),
            html.Table([
                html.Thead(html.Tr([html.Th("#"), html.Th("SLAA"), html.Th("Strike %")])),
                html.Tbody(html.Tr([
                    html.Td(f"{row.get('taken', 0):,}"),
                    html.Td("—" if slaa is None else f"{slaa:+.1f}", style={"backgroundColor": tint}),
                    html.Td("—" if row.get("called_strike_pct") is None else f"{row['called_strike_pct']:.1f}%"),
                ])),
            ], style={"width": "100%", "borderCollapse": "collapse", "fontSize": "14px"}),
        ], style={"minWidth": "175px", "flex": "1 0 175px", "textAlign": "center",
                  "borderRight": "1px solid #bbb", "padding": "4px 6px"}))
    return html.Div(cards, style={"display": "flex", "overflowX": "auto", "border": "1px solid #888",
                                 "backgroundColor": "rgba(255,255,255,.92)", "margin": "12px 16px 30px",
                                 "padding": "6px 0"})


_AVERAGE_ROW = "#4A4A4A"
_TOTAL_ROW = "#246A8A"


def leaderboard_legend():
    """Explain the same leaderboard colors used on the hitter board."""
    def swatch(color, label):
        return html.Span([
            html.Span(style={"display": "inline-block", "width": "14px", "height": "14px",
                             "backgroundColor": color, "border": "1px solid #bbb",
                             "verticalAlign": "middle", "marginRight": "6px"}),
            label,
        ], style={"marginRight": "18px", "whiteSpace": "nowrap"})

    return html.Div([
        swatch(LEADER, "Team leader"),
        swatch(MEETS, "At or better than LMU Team Average"),
        swatch(MISSES, "Worse than LMU Team Average"),
    ], style={"display": "flex", "flexWrap": "wrap", "gap": "6px", "fontSize": "14px",
              "padding": "8px 20px", "justifyContent": "center"})


def _summary_rows(players, average, total):
    return ([dict(average, kind="team_average")] +
            [dict(r, kind="catcher") for r in players] +
            [dict(total, kind="team_total")])


def _conditional_styles(players, metrics, baseline, minimum_sample=None):
    styles = [
        {"if": {"filter_query": "{kind} = 'team_average'"},
         "backgroundColor": _AVERAGE_ROW, "color": "white", "fontWeight": "bold"},
        {"if": {"filter_query": "{kind} = 'team_total'"},
         "backgroundColor": _TOTAL_ROW, "color": "white", "fontWeight": "bold"},
    ]
    for key, _label, higher, _fmt in metrics:
        values = [r[key] for r in players if r.get(key) is not None]
        eligible = players
        sample_ok = ""
        metric_sample = (minimum_sample.get(key) if isinstance(minimum_sample, dict)
                         else minimum_sample)
        if metric_sample:
            sample_key, floor = metric_sample
            eligible = [r for r in players if (r.get(sample_key) or 0) >= floor]
            sample_ok = f"{{{sample_key}}} >= {floor} && "
        eligible_values = [r[key] for r in eligible if r.get(key) is not None]
        if not values or not eligible_values:
            continue
        mean = baseline.get(key)
        if mean is None:
            mean = sum(values) / len(values)
        best = max(eligible_values) if higher else min(eligible_values)
        base = f"{{kind}} = 'catcher' && {{{key}}} is num && {{{key}}}"
        leader_base = f"{{kind}} = 'catcher' && {sample_ok}{{{key}}} is num && {{{key}}}"
        better = ">=" if higher else "<="
        worse = "<=" if higher else ">="
        styles.append({"if": {"filter_query": f"{base} {worse} {mean!r}",
                              "column_id": key}, "backgroundColor": MISSES})
        styles.append({"if": {"filter_query": f"{base} {better} {mean!r}",
                              "column_id": key}, "backgroundColor": MEETS})
        styles.append({"if": {"filter_query": f"{leader_base} = {best!r}",
                              "column_id": key}, "backgroundColor": LEADER,
                       "fontWeight": "bold"})
    return styles


def _leaderboard_table(table_id, columns, rows, players, metrics, sample_key=None):
    return dash_table.DataTable(
        id=table_id, columns=columns,
        data=rows, sort_action="none", column_selectable=False,
        style_table={"overflowX": "auto"},
        style_header=_HEADER,
        style_cell={"fontFamily": "Teko, Arial, sans-serif", "fontSize": "16px",
                    "padding": "6px 10px", "textAlign": "center", "border": "1px solid #ddd"},
        style_cell_conditional=[{"if": {"column_id": "catcher"}, "textAlign": "left",
                                 "fontWeight": "bold", "minWidth": "160px"}],
        style_data_conditional=_conditional_styles(players, metrics, rows[0], sample_key),
    )


def stealing_table(board):
    return stealing_leaderboard_table(board, "cframe-stealing-table")


def stealing_leaderboard_table(board, table_id):
    from app.data.catcher_framing_page import STEAL_METRICS

    shown_metrics = [("cs_pct", "Caught Stealing %", True, "pct"),
                     ("avg_pop", "Avg Pop (s)", False, "time"),
                     ("avg_exchange", "Avg Exchange (s)", False, "time"),
                     ("avg_throw", "Avg Throw (mph)", True, "decimal"),
                     ("avg_runner_speed", "Avg Runner Speed (ft/s)", True, "decimal")]
    formats = {"pct": _PCT, "time": _TIME, "decimal": _DECIMAL, "count": None}
    columns = [{"name": "Catcher", "id": "catcher", "type": "text"},
               {"name": "SB Attempts", "id": "attempts", "type": "numeric"},
               {"name": "Caught", "id": "caught", "type": "numeric"}]
    for key, label, _higher, fmt in shown_metrics:
        col = {"name": label, "id": key, "type": "numeric"}
        if formats[fmt]:
            col["format"] = formats[fmt]
        columns.append(col)
    players = sorted(board["players"], key=lambda r: (r.get("cs_pct") is None, -(r.get("cs_pct") or 0)))
    average = dict(board["average"], caught=None)
    rows = _summary_rows(players, average, board["total"])
    # Runner speed is contextual (opponents faced), so don't color it as catcher skill.
    highlights = [m for m in STEAL_METRICS if m[0] != "avg_runner_speed"]
    sample_by_metric = {key: ("attempts", 1) for key, *_ in highlights}
    return _leaderboard_table(table_id, columns, rows, players, highlights, sample_by_metric)


def framing_table(board):
    from app.data import catcher_process_board as CP

    players = [dict(r) for r in board.get("players", [])]
    players.sort(key=lambda r: (r.get("slaa") is None, -(r.get("slaa") or 0)))
    total = dict(board.get("total", {}))
    average = dict(board.get("average", {}))
    for key in ("taken", "strikes_stolen", "strikes_lost", "net_strikes"):
        average[key] = None
    total.update(catcher="LMU Team Total", kind="team_total")
    columns = [
        {"name": "Catcher", "id": "catcher", "type": "text"},
        {"name": "Pitches Caught", "id": "pitches", "type": "numeric"},
        {"name": "Taken", "id": "taken", "type": "numeric"},
        {"name": "Called Strike %", "id": "called_strike_pct", "type": "numeric", "format": _PCT},
        {"name": "SLAA", "id": "slaa", "type": "numeric", "format": _DECIMAL},
        {"name": "SL+", "id": "sl_plus", "type": "numeric", "format": _PCT},
        {"name": "Strikes Stolen", "id": "strikes_stolen", "type": "numeric"},
        {"name": "Strikes Lost", "id": "strikes_lost", "type": "numeric"},
        {"name": "Net Strikes", "id": "net_strikes", "type": "numeric"},
    ]
    rows = _summary_rows(players, average, total)
    metrics = [
        ("called_strike_pct", "Called Strike %", True, "pct"),
        ("slaa", "SLAA", True, "decimal"),
        ("sl_plus", "SL+", True, "pct"),
        ("strikes_stolen", "Strikes Stolen", True, "count"),
        ("strikes_lost", "Strikes Lost", False, "count"),
        ("net_strikes", "Net Strikes", True, "count"),
    ]
    return _leaderboard_table("cframe-framing-table", columns, rows, players, metrics,
                              ("taken", CP.MIN_TAKEN_FOR_LEADER))


def caught_stealing_log(frame):
    if frame.empty:
        return html.Div("No caught stealing plays for this catcher and filter selection.",
                        style={"padding": "16px", "color": "#555"})
    import pandas as pd
    from app.data import video as videodata

    d = frame.copy()
    d["game_date"] = pd.to_datetime(d["game_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    for key in ("pop_time", "exchange_time", "throw_speed"):
        d[key] = pd.to_numeric(d[key], errors="coerce").round(2)
    cols = [
        {"name": "Date", "id": "game_date"}, {"name": "Game", "id": "game_id"},
        {"name": "Inn", "id": "inning"}, {"name": "Pitch", "id": "pitch_no"},
        {"name": "Batter", "id": "batter_name"}, {"name": "Pop (s)", "id": "pop_time", "type": "numeric", "format": _TIME},
        {"name": "Exchange (s)", "id": "exchange_time", "type": "numeric", "format": _TIME},
        {"name": "Throw (mph)", "id": "throw_speed", "type": "numeric", "format": _DECIMAL},
        {"name": "pitch_uid", "id": "pitch_uid"},
        {"name": "batter_side", "id": "batter_side"},
        {"name": "pitcher_side", "id": "pitcher_side"},
    ] + [{"name": col, "id": col} for col in videodata.URL_COL.values()]
    records = d.to_dict("records")
    return dash_table.DataTable(
        id="cslog-video-table", columns=cols, data=records,
        hidden_columns=["pitch_uid", "batter_side", "pitcher_side", *videodata.URL_COL.values()],
        page_action="none", sort_action="none", fixed_rows={"headers": True},
        style_table={"maxHeight": "480px", "overflowY": "auto", "overflowX": "auto"},
        style_header={"backgroundColor": "#161616", "color": "white", "fontWeight": "bold"},
        style_cell={"fontFamily": "Teko, Arial, sans-serif", "fontSize": "15px",
                    "padding": "5px 8px", "textAlign": "center"},
        style_data_conditional=[
            {"if": {"state": "active"}, "backgroundColor": "#e7eef8",
             "border": "1px solid #246A8A"},
        ],
    )
