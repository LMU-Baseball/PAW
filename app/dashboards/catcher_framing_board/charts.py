"""Called strike percentage heatmaps in catcher view."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from app.dashboards.catching.charts import _zone_frame
from app.dashboards.catching.charts import _base_axes, _hover_texts
from app.dashboards.shell import CRIMSON
from app.data import catching as C
from app.data import called_strike as CS


def zone_breakdown_figure(summary: pd.DataFrame, title: str) -> go.Figure:
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Called strike rate", "SLAA"),
                        horizontal_spacing=0.15)
    if summary.empty:
        fig.add_annotation(text="No taken pitches for this catcher and filter selection.",
                           x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
    else:
        d = summary[summary.zone != "Strike Rate"]
        labels = d.zone.tolist()
        n = d.taken.tolist()
        fig.add_trace(go.Bar(x=labels, y=d.called_strike_pct, name="Called strike %",
                             marker_color=CRIMSON,
                             customdata=np.array(n),
                             hovertemplate="%{x}<br>Called strike rate: %{y:.1f}%<br>Taken pitches: %{customdata}<extra></extra>"),
                      row=1, col=1)
        fig.add_trace(go.Bar(x=labels, y=d.slaa, name="SLAA",
                             marker_color="#444444", customdata=np.array(n),
                             hovertemplate="%{x}<br>SLAA: %{y:.1f}<br>Taken pitches: %{customdata}<extra></extra>"),
                      row=1, col=2)
        fig.update_yaxes(title_text="Called strike %", ticksuffix="%", row=1, col=1)
        fig.update_yaxes(title_text="Strikes above expected", row=1, col=2, zeroline=True)
    fig.update_layout(title=title, height=410, margin=dict(l=24, r=24, t=72, b=95),
                      showlegend=False, paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(255,255,255,.85)",
                      font=dict(family="Teko, sans-serif"))
    fig.update_xaxes(tickangle=-25)
    return fig

X_EDGES = [-40, -13.5, -10, -7.25, 7.25, 10, 13.5, 40]
Y_EDGES = [-25, -16, -13, -8.75, 8.75, 13, 16, 25]
EVENT_COLORS = {"Stolen Strike": "#c62828", "Lost Strike": "#1565c0"}


def exact_framing_pitches(frame: pd.DataFrame, title: str, event_filter="All") -> go.Figure:
    """Only the two called-pitch framing outcomes, with pitch-level hover details."""
    fig = go.Figure()
    _zone_frame(fig)
    if not frame.empty:
        d = C.add_framing_cols(frame) if "CallType" not in frame.columns else frame.copy()
        d = d[d.CallType.isin(EVENT_COLORS)]
        if event_filter in EVENT_COLORS:
            d = d[d.CallType == event_filter]
        for event, color in EVENT_COLORS.items():
            sub = d[d.CallType == event]
            if sub.empty:
                continue
            fig.add_trace(go.Scatter(
                x=sub["_x"], y=sub["_y"], mode="markers", name=event,
                marker=dict(color=color, size=10, symbol="circle",
                            line=dict(color="white", width=0.6)),
                customdata=sub["pitch_uid"].fillna("").astype(str).to_numpy(),
                hovertext=_hover_texts(sub), hoverinfo="text",
            ))
    if not fig.data:
        fig.add_annotation(text="No stolen or lost strikes match these filters.",
                           x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
    _base_axes(fig)
    fig.update_yaxes(scaleanchor="x", scaleratio=1, constrain="domain")
    fig.update_layout(title=title, height=460, margin=dict(l=20, r=20, t=48, b=20),
                      showlegend=True, legend=dict(orientation="h", x=0.5, xanchor="center", y=1.02),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(255,255,255,0.85)",
                      font=dict(family="Teko, sans-serif"))
    return fig


def strike_rate_heatmap(frame: pd.DataFrame, title: str) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Heatmap(
        x=[(a + b) / 2 for a, b in zip(X_EDGES, X_EDGES[1:])],
        y=[(a + b) / 2 for a, b in zip(Y_EDGES, Y_EDGES[1:])],
        z=[[np.nan] * 7 for _ in range(7)], colorscale=[[0, "#f3dce1"], [1, CRIMSON]],
        zmin=0, zmax=100, showscale=True, colorbar=dict(title="Called strike %", ticksuffix="%"),
        hoverongaps=False,
    ))
    _zone_frame(fig)
    if not frame.empty:
        taken = frame[CS.is_taken(frame)].copy()
        taken = taken[taken.plate_loc_side.notna() & taken.plate_loc_height.notna()]
        if not taken.empty:
            taken["x"] = -taken.plate_loc_side.astype(float) * 12
            taken["y"] = taken.plate_loc_height.astype(float) * 12 - 30
            taken["xi"] = pd.cut(taken.x, X_EDGES, labels=False, include_lowest=True)
            taken["yi"] = pd.cut(taken.y, Y_EDGES, labels=False, include_lowest=True)
            taken = taken.dropna(subset=["xi", "yi"])
            rates = np.full((7, 7), np.nan)
            counts = np.zeros((7, 7), dtype=int)
            for (yi, xi), cell in taken.groupby(["yi", "xi"], observed=True):
                n = len(cell)
                rate = 100 * CS.is_called_strike(cell).sum() / n
                rates[int(yi), int(xi)] = rate
                counts[int(yi), int(xi)] = n
            fig.data[0].z = rates.tolist()
            fig.data[0].text = [[f"{rates[y, x]:.1f}%<br>{counts[y, x]} taken pitches"
                                 if counts[y, x] else "No pitches" for x in range(7)]
                                for y in range(7)]
            fig.data[0].hovertemplate="%{text}<extra></extra>"
            fig.add_trace(go.Scatter(x=[0], y=[0], mode="text", text=["No taken pitches"],
                                     showlegend=False, hoverinfo="skip", textfont=dict(color="#777")))
    fig.update_xaxes(range=[-40, 40], visible=False, constrain="domain")
    fig.update_yaxes(range=[-25, 25], visible=False, constrain="domain", scaleanchor="x", scaleratio=1)
    fig.update_layout(title=title, height=400, margin=dict(l=8, r=20, t=48, b=8),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(255,255,255,.85)",
                      font=dict(family="Teko, sans-serif"))
    return fig
