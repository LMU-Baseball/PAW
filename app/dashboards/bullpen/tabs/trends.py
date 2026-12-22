"""Development Trends tab: strike % per pitch type across sessions
(2026-12-22 coaches: velo is tracked in live pens and spin is set aside)."""
from __future__ import annotations

from dash import dcc, html

from app.data import bullpen as B
from app.dashboards.bullpen import charts

_MUTED = {"padding": "12px", "color": "#555"}
METRIC = "strikepct"


def body(df, metric=METRIC):
    if df is None or df.empty:
        return html.Div("No bullpen data in this date range.", style=_MUTED)
    if df["date"].nunique() < 2:
        return html.Div("Only one session in range — trends need ≥2 sessions.", style=_MUTED)
    return dcc.Graph(figure=charts.trend_small_multiples(df, metric), style={"height": "auto"},
                     config={"responsive": True})


def render(pitcher_id, start, end) -> html.Div:
    if pitcher_id is None:
        return html.Div("Select a pitcher.", style=_MUTED)
    df = B.trend_by_session(int(pitcher_id), start, end)
    title = html.Div("STRIKE % BY PITCH TYPE", style={
        "fontFamily": "Teko, sans-serif", "fontSize": "22px", "padding": "4px 0"})
    return html.Div([title, html.Div(id="bp-trend-body", children=body(df))])
