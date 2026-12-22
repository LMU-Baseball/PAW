"""A report shown on the page with its download buttons under it, shared by
Game Center (postgame) and the Bullpen Dashboard (bullpen report). 2026-12-22
coaches: the report opens on load, instead of a separate PDF page."""
from __future__ import annotations

from urllib.parse import quote

from dash import html

from app.dashboards.shell import BLUE, CRIMSON, _btn_style

# The reports are laid out on an 8 x 10 inch page (app/reports/dark_report.PAGE).
_PAGE_W, _PAGE_H = 768, 960


def postgame_urls(game_id, pitcher_id) -> tuple[str, str]:
    base = f"/reports/pitcher/{quote(str(game_id), safe='')}/{int(pitcher_id)}"
    return base + ".html", base + ".pdf"


def game_zip_url(game_id) -> str:
    return f"/reports/pitching/{quote(str(game_id), safe='')}/all.zip"


def bullpen_urls(pitcher_id, session_date) -> tuple[str, str]:
    base = f"/reports/bullpen/{int(pitcher_id)}/{quote(str(session_date), safe='')}"
    return base + ".html", base + ".pdf"


def _link(text: str, href: str, color: str) -> html.A:
    return html.A(text, href=href, download="", className="paw-report-download",
                  style={**_btn_style(color), "textDecoration": "none",
                         "display": "inline-block"})


def report_view(page_url: str, pdf_url: str, *, extra: list | None = None) -> html.Div:
    """The report page in a frame, then Download PDF (plus any `extra` links)."""
    frame = html.Iframe(src=page_url, title="Report", className="paw-report-frame", style={
        "width": f"{_PAGE_W}px", "height": f"{_PAGE_H}px", "border": "1px solid #ddd",
        "borderRadius": "6px", "background": "#fff", "display": "block",
        "margin": "0 auto"})
    buttons = [_link("Download PDF", pdf_url, CRIMSON)]
    buttons += [_link(text, href, BLUE) for text, href in extra or []]
    return html.Div([
        html.Div(frame, style={"overflowX": "auto", "padding": "8px 0"}),
        html.Div(buttons, style={"display": "flex", "gap": "10px", "justifyContent": "center",
                                 "flexWrap": "wrap", "padding": "10px 0 18px"}),
    ])


def empty(message: str) -> html.Div:
    return html.Div(message, style={"padding": "12px", "color": "#555"})
