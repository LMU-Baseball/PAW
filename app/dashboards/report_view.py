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


def print_url(page_url: str) -> str:
    return page_url + "?print=1"


def report_view(page_url: str, pdf_url: str, *, extra: list | None = None,
                print_view: bool = False) -> html.Div:
    """The report page in a frame, then Download PDF (plus any `extra` links).
    On a screen narrower than the page, shell.py's fit script scales the whole
    frame down to the screen's width (2026-12-26, Brad: no sideways scroll).
    `print_view` adds a Print view button: the one page in a popup window that
    opens the browser's print dialog (2026-12-28 coaches, Bullpen Dashboard)."""
    frame = html.Iframe(src=page_url, title="Report", className="paw-report-frame", style={
        "width": f"{_PAGE_W}px", "height": f"{_PAGE_H}px", "border": "1px solid #ddd",
        "borderRadius": "6px", "background": "#fff", "display": "block",
        "transformOrigin": "0 0"})
    buttons = [_link("Download PDF", pdf_url, CRIMSON)]
    if print_view:
        buttons.append(html.A("Print view", href=print_url(page_url), target="_blank",
                              rel="noopener", className="paw-report-print",
                              style={**_btn_style(BLUE), "textDecoration": "none",
                                     "display": "inline-block"}))
    buttons += [_link(text, href, BLUE) for text, href in extra or []]
    return html.Div([
        html.Div(frame, className="paw-report-fit", **{"data-page-w": _PAGE_W, "data-page-h": _PAGE_H},
                 style={"width": "100%", "maxWidth": f"{_PAGE_W + 2}px", "margin": "8px auto",
                        "overflow": "hidden"}),
        html.Div(buttons, style={"display": "flex", "gap": "10px", "justifyContent": "center",
                                 "flexWrap": "wrap", "padding": "10px 0 18px"}),
    ])


def empty(message: str) -> html.Div:
    return html.Div(message, style={"padding": "12px", "color": "#555"})
