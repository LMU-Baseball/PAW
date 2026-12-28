"""Shared Dash shell: brand index_string, crimson header, constants, section helper.

A Dash page does not extend base.html, so the site's grey+palms background and
lion favicon live here (hardcoded — a Dash index_string cannot read base.html CSS
tokens; keep in sync with the site brand). See Memory §3c. This is the single
source for these values across ALL Dash dashboards (hitting, pitching, ...).
"""
from __future__ import annotations

import plotly.graph_objects as go
import plotly.io as pio
from dash import html
from flask_login import current_user

# Coaches never zoom, and on a phone a drag meant to scroll the page zoomed the
# chart instead. Every dashboard imports this module, so the default reaches all
# charts; hover tooltips still work.
pio.templates["paw"] = go.layout.Template(layout={
    "dragmode": False, "xaxis": {"fixedrange": True}, "yaxis": {"fixedrange": True}})
pio.templates.default = "plotly+paw"

CRIMSON = "#9A0021"
BANNER = "rgba(154,0,33,0.82)"
PHOTO_PLACEHOLDER = "/static/reports/lion.png"

_INDEX_STRING = """<!DOCTYPE html>
<html>
<head>
{%metas%}
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{%title%}</title>
<link rel="icon" type="image/png" href="/static/reports/lion.png">
{%css%}
<style>
  @font-face {
    font-family: "Teko"; font-weight: 400; font-display: swap;
    src: url("/static/reports/Teko-Regular.ttf") format("truetype");
  }
  @font-face {
    font-family: "Teko"; font-weight: 600; font-display: swap;
    src: url("/static/reports/Teko-SemiBold.ttf") format("truetype");
  }
  @font-face {
    font-family: "Teko"; font-weight: 700; font-display: swap;
    src: url("/static/reports/Teko-Bold.ttf") format("truetype");
  }
  @font-face {
    font-family: "Alfa Slab One"; font-weight: 400; font-display: swap;
    src: url("/static/brand/AlfaSlabOne-Regular.ttf") format("truetype");
  }
  @font-face {
    /* Kaushan Script (OFL), same file the Competitive Cauldron banner embeds
       into its SVG -- registered here as a normal page font too so any
       regular HTML text (not just an SVG wordmark) can use an aggressive
       cursive/script look, e.g. Built on the Bluff's page title. */
    font-family: "Cauldron Script"; font-weight: 400; font-display: swap;
    src: url("/static/brand/CauldronScript.ttf") format("truetype");
  }
  body {
    margin: 0; min-height: 100vh;
    background-color: #f5f5f5;
    background-image: url('/static/brand/palms-grey.png');
    background-repeat: no-repeat; background-position: center bottom;
    background-size: cover; background-attachment: fixed;
    font-family: 'Teko', sans-serif;
  }
  /* Dashboard shell (hitting/pitching/bullpen/catching/HitTrax practice):
     sidebar (player photo/KPIs) as one left column, filters and the
     tab/visuals area stacked in a right column -- as a grid (not flex) so
     phone can independently reorder title -> filters -> player info ->
     visuals below, rather than only being able to swap two flex items. */
  .paw-dash-row {
    display: grid;
    grid-template-areas: "sidebar filters" "sidebar content";
    /* With little in the content row (no outings, an empty tab) the tall
       sidebar used to stretch the filters row, opening a big gap above the
       tabs (2026-12-28 coaches). Extra height goes to the content row. */
    grid-template-rows: auto 1fr;
    align-items: start;
    gap: 16px;
    padding: 16px;
  }
  .paw-dash-sidebar { grid-area: sidebar; }
  .paw-dash-filters { grid-area: filters; }
  .paw-dash-content { grid-area: content; }
  /* Phone-only overrides (tablet/laptop/desktop untouched). Banner
     crest/title get a touch smaller so the branded headers don't overflow a
     narrow box. */
  @media (max-width: 720px) {
    /* Coach wants: title, then filters (what to pick), then player
       info/KPIs, then the visuals -- a phone showing the same order the
       page defaults to on the way down. */
    .paw-dash-row {
      grid-template-columns: 1fr !important;
      grid-template-areas: "filters" "sidebar" "content" !important;
    }
    /* A CSS Grid item defaults to min-width:auto -- it refuses to shrink
       below its content's natural width. A wide DataTable or chart inside
       .paw-dash-content (e.g. the bullpen Session Detail stats table, 14
       columns) was dragging the WHOLE grid row out past the viewport,
       which is what actually causes a phone to auto-zoom the entire page
       out to fit rather than just that one table -- overflowX:auto on the
       table itself doesn't help without this, since there was never a
       width constraint on its ancestors for that scrolling to kick in
       against. Mirrors the same fix already applied to .paw-video-media/
       .paw-video-table below. */
    .paw-dash-sidebar, .paw-dash-filters, .paw-dash-content { min-width: 0 !important; }
    .paw-banner-crest { height: 72px !important; }
    .paw-banner-title { font-size: 20px !important; letter-spacing: 4px !important; }
    .paw-header { padding: 0 14px !important; }
    .paw-header-brand-text { font-size: 22px !important; }
    /* Video tab: clip above the pitch table instead of a forced side-by-side
       row that needs horizontal scrolling to see either one. */
    .paw-video-row { flex-direction: column !important; }
    .paw-video-media, .paw-video-table { min-width: 0 !important; width: 100%; }
    /* Chart pairs (movement+location, spray+radial, etc.): one full-width
       chart per row instead of two squeezed side by side -- scrolling to see
       the second one beats both being unreadable. */
    .paw-chart-row { flex-direction: column !important; }
    .paw-chart-row > * { min-width: 0 !important; }
    .paw-chart-grid { grid-template-columns: 1fr !important; }
    .paw-chart-grid > * { min-width: 0 !important; }
    /* Dashboard tabs (dcc.Tabs mobile_breakpoint=0): rows of 2 or 3 instead
       of dcc's default tall one-per-line stack. */
    .paw-tabs-row { flex-wrap: wrap !important; }
    .paw-tabs-row .tab { font-size: 15px !important; padding: 6px 2px !important; }
    .paw-tabs-3col .tab { flex: 1 0 33% !important; }
    .paw-tabs-2col .tab { flex: 1 0 50% !important; }
  }
  /* Built on the Bluff's tabs (splash_report/layout.py TABS): every panel
     stays in the page; the wrapper's paw-show-<tab> class shows one. */
  .paw-tab-panel { display: none; }
  .paw-show-calendar .paw-tab-calendar,
  .paw-show-scripts .paw-tab-scripts,
  .paw-show-engine .paw-tab-engine,
  .paw-show-gas .paw-tab-gas,
  .paw-show-drills .paw-tab-drills { display: block; }
  .paw-bluff { max-width: 1480px; margin: 0 auto; padding: 0 16px; }
  .paw-carried-note { background: #fff7e0; border: 1px solid #e6c766; color: #6b5200;
                      border-radius: 8px; padding: 8px 14px; margin-bottom: 10px;
                      font-weight: bold; text-align: center; }
  .paw-day-col { max-width: 1100px; margin: 0 auto; }
  .paw-arm-panel { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
                   gap: 10px; margin-bottom: 10px; align-items: stretch; }
  @media (max-width: 720px) {
    .paw-arm-panel { grid-template-columns: minmax(0, 1fr); }
    /* The month grid scrolls sideways on a phone; the open checklist stays
       pinned to the screen instead of scrolling with it. */
    .paw-week-drop { position: sticky; left: 0; max-width: calc(100vw - 48px); }
  }
  .paw-gas-row { display: grid; grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr);
                 gap: 10px; align-items: start; }
  .paw-script-grid { display: grid; gap: 14px; align-items: start;
      grid-template-columns: repeat(auto-fill, minmax(max(280px, calc((100% - 28px) / 3)), 1fr)); }
  .paw-script-card .dash-spreadsheet-container, .paw-script-card .dash-spreadsheet-inner,
  .paw-script-card table.cell-table { width: 100% !important; }
  .paw-gas-row .dash-spreadsheet-container, .paw-gas-row .dash-spreadsheet-inner,
  .paw-gas-row table.cell-table { width: 100% !important; }
  /* Build the Engine: one card per metric, four across. */
  .paw-engine-row-title { font-family: Teko, sans-serif; font-size: 24px; color: #9A0021;
                          letter-spacing: 1px; margin: 4px 0 6px; text-transform: uppercase; }
  .paw-engine-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
                     gap: 12px; margin-bottom: 14px; }
  .paw-engine-card { background: #fff; border: 1px solid #e3e3e3; border-radius: 10px;
                     padding: 10px 12px 4px; box-shadow: 0 1px 4px rgba(0,0,0,.06); }
  .paw-engine-card-title { font-weight: bold; color: #9A0021; text-transform: uppercase;
                           font-size: 14px; margin-bottom: 4px; }
  .paw-engine-card-top { display: flex; align-items: center; gap: 10px; }
  .paw-engine-facts { flex: 1; min-width: 0; font-size: 14px; }
  .paw-engine-fact { display: flex; justify-content: space-between; gap: 6px;
                     border-bottom: 1px dotted #ddd; padding: 1px 0; }
  .paw-engine-fact-label { color: #777; }
  @media (max-width: 1250px) {
    .paw-engine-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  /* The player card above every Built on the Bluff tab: crimson ID panel
     with a slanted edge, vision and goals on white beside it. */
  .paw-hero { display: grid; gap: 14px 26px; align-items: center; position: relative;
              grid-template-columns: minmax(330px, auto) minmax(0, 1.2fr) minmax(0, 1fr);
              grid-template-areas: "left vision goals"; border-radius: 12px;
              padding: 16px 22px; margin: 0 0 14px; overflow: hidden;
              box-shadow: 0 3px 14px rgba(0,0,0,.16); }
  .paw-hero-left { grid-area: left; display: flex; align-items: center; gap: 16px; }
  .paw-hero-vision { grid-area: vision; }
  .paw-hero-goals { grid-area: goals; }
  .paw-hero-photo { position: relative; flex: none; }
  .paw-hero-photo img { width: 112px; height: 112px; object-fit: cover; display: block;
                        border-radius: 12px; border: 3px solid #fff;
                        background: rgba(255,255,255,.85); }
  .paw-hero-num { position: absolute; right: -8px; bottom: -8px; background: #0076A5;
                  color: #fff; font-family: Teko, sans-serif; font-size: 20px; line-height: 1;
                  padding: 4px 8px 2px; border-radius: 8px; border: 2px solid #fff; }
  .paw-hero-name { font-family: Teko, sans-serif; font-size: 40px; font-weight: 700;
                   line-height: .95; }
  .paw-hero-meta { font-size: 15px; margin-top: 2px; }
  .paw-hero-bio { font-size: 13px; margin-top: 2px; opacity: .8; }
  .paw-hero-kpis { display: flex; gap: 8px; margin-top: 10px; }
  .paw-hero-kpi { text-align: center; padding: 3px 12px; border-radius: 8px; }
  .paw-hero-kpi b { display: block; font-family: Teko, sans-serif; font-size: 24px;
                    line-height: 1.1; }
  .paw-hero-kpi span { font-size: 12px; }
  .paw-hero-label { font-family: Teko, sans-serif; font-size: 16px; letter-spacing: 3px;
                    text-transform: uppercase; margin-bottom: 4px; }
  .paw-hero-quote { font-size: 18px; font-weight: 600; line-height: 1.35; }
  .paw-hero-goals ul { list-style: none; margin: 0; padding: 0; display: flex;
                       flex-wrap: wrap; gap: 6px; }
  .paw-hero-goal { padding: 4px 12px; border-radius: 16px; font-weight: bold; font-size: 15px; }
  .paw-hero-goal-sub { display: block; font-weight: normal; font-size: 12px; opacity: .85; }
  .paw-hero-empty { font-style: italic; opacity: .75; }
  .paw-hero textarea { min-height: 96px; }
  .paw-hero { background: #fff; border-top: 4px solid #0076A5; }
  .paw-hero-left { background: linear-gradient(135deg, #9A0021, #6e0018);
      color: #fff; align-self: stretch; margin: -16px 0 -16px -22px; padding: 16px 52px 16px 22px;
      clip-path: polygon(0 0, 100% 0, calc(100% - 34px) 100%, 0 100%); }
  .paw-hero-kpi { background: rgba(255,255,255,.14);
                                  border: 1px solid rgba(255,255,255,.35); }
  .paw-hero-label { color: #0076A5; }
  .paw-hero-quote { color: #9A0021; }
  .paw-hero-goal { background: rgba(154,0,33,.07); color: #9A0021;
                                   border-left: 4px solid #9A0021; border-radius: 6px; }
  @media (max-width: 1100px) {
    .paw-hero { grid-template-columns: 1fr 1fr; grid-template-areas: "left left" "vision goals"; }
    .paw-hero-left { margin: -16px -22px 0; padding: 16px 22px;
                                     clip-path: none; }
  }
  @media (max-width: 720px) {
    .paw-bluff { padding: 0 8px; }
    .paw-gas-row, .paw-engine-grid { grid-template-columns: 1fr; }
    .paw-hero { grid-template-columns: 1fr; grid-template-areas: "left" "vision" "goals";
                padding: 14px; }
    .paw-hero-left { flex-wrap: wrap; }
    .paw-hero-left { margin: -14px -14px 0; padding: 14px; }
    .paw-hero-photo img { width: 84px; height: 84px; }
    .paw-hero-name { font-size: 32px; }
  }
  /* DataTable dropdown-presentation cells (Competitive Cauldron's Team/
     Captain columns, Built on the Bluff's script-type/pitch-design
     dropdowns): react-select's own bundled CSS sets `.Select { overflow:
     hidden }` unconditionally -- meant to clip the CLOSED control's own
     display value, but it also clips `.Select-menu-outer`, the open
     dropdown's popup, since that popup is an absolutely-positioned CHILD of
     this same `.Select` div. A dropdown cell near the bottom of a table (or
     the last row) then shows its "x"/caret as open but renders NONE of its
     option list -- 2026-09-27, Brad screenshot: "I cannot see the entire
     dropdown at the bottom." Scoped to `.is-open` only, so a CLOSED
     dropdown's own overflow-clipped display value is untouched. */
  .Select.is-open { overflow: visible !important; }
  /* Header account menu. Keep in sync with the same block in base.html. */
  .paw-menu { position: relative; }
  .paw-menu > summary {
    list-style: none; cursor: pointer; width: 42px; height: 42px; border-radius: 6px;
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 5px;
  }
  .paw-menu > summary::-webkit-details-marker { display: none; }
  .paw-menu > summary:hover, .paw-menu[open] > summary { background: rgba(255,255,255,.18); }
  .paw-menu > summary span { display: block; width: 22px; height: 2px; background: #fff; border-radius: 1px; }
  .paw-menu-panel {
    position: absolute; right: 0; top: calc(100% + 8px); z-index: 1000; min-width: 230px;
    background: #fff; color: #1a1a1a; border-radius: 8px; padding: 6px 0;
    box-shadow: 0 8px 24px rgba(0,0,0,.22); font-family: system-ui, sans-serif;
  }
  .paw-menu-who { padding: 10px 16px; font-size: 13px; color: #666; border-bottom: 1px solid #eee; }
  .paw-menu-who strong { display: block; font-size: 15px; color: #1a1a1a; }
  .paw-menu-panel form { margin: 0; }
  .paw-menu-panel a, .paw-menu-panel button {
    display: block; width: 100%; text-align: left; padding: 10px 16px; font-size: 15px;
    color: #1a1a1a !important; text-decoration: none; background: none; border: none; cursor: pointer;
    font-family: system-ui, sans-serif;
  }
  .paw-menu-panel a:hover, .paw-menu-panel button:hover { background: #f5f5f5; color: #9A0021 !important; }
  .paw-menu-panel .paw-menu-logout { border-top: 1px solid #eee; margin-top: 4px; }
  /* Same clipping bug, a layer further out -- and a real CSS limitation, not
     just a missing override. dash_table's internal `.dash-spreadsheet-
     container` sets `overflow-x: auto` (for wide tables' own horizontal
     scrollbar) and, since 2026-09-27, ALSO tries setting `overflow-y:
     visible !important` itself the moment a dropdown opens (Dash's own
     attempted fix for this exact bug) -- but per the CSS Overflow spec, "if
     one of overflow-x/overflow-y is visible and the other is not, the
     visible one computes to auto instead" (https://developer.mozilla.org/
     en-US/docs/Web/CSS/overflow). Any overflow-x:auto element is therefore
     UNABLE to ever have a real visible overflow-y, no matter how strongly
     it's forced -- confirmed live: even `element.style.setProperty
     ('overflow-y','visible','important')` from devtools still computed to
     "auto" while overflow-x stayed "auto". The only way out is for THIS
     element to give up its own horizontal scrollbar (both axes visible, so
     nothing here clips a dropdown popup in either direction); a wide grid
     just overflows into the page's own horizontal scroll instead of a
     nested one -- see grid.py's matching style_table (overflowX now
     "visible" too, not "auto") for the outer `.dash-table-container` layer
     of the same fix. 2026-09-27, Brad screenshot: "I cannot see the entire
     dropdown at the bottom." */
  .dash-spreadsheet-container { overflow: visible !important; }
</style>
</head>
<body>
{%app_entry%}
<footer>{%config%}{%scripts%}{%renderer%}</footer>
<script>
  /* A report frame keeps its printed page size (report_view.py); on a
     narrower screen scale the whole frame to the screen's width instead of
     scrolling it sideways. */
  (function () {
    function fit(w) {
      var f = w.querySelector("iframe");
      if (!f) return;
      var pw = +w.dataset.pageW || 768, ph = +w.dataset.pageH || 960;
      var s = Math.min(1, w.clientWidth / (pw + 2));
      f.style.transform = s < 1 ? "scale(" + s + ")" : "";
      w.style.height = Math.ceil((ph + 2) * s) + "px";
    }
    var ro = window.ResizeObserver ? new ResizeObserver(function (es) {
      es.forEach(function (e) { fit(e.target); });
    }) : null;
    function scan() {
      document.querySelectorAll(".paw-report-fit").forEach(function (w) {
        if (!w.dataset.fitWatched) { w.dataset.fitWatched = "1"; if (ro) ro.observe(w); }
        fit(w);
      });
    }
    new MutationObserver(scan).observe(document.documentElement, {childList: true, subtree: true});
    window.addEventListener("resize", scan);
  })();
  /* Print view opens the one-page report in its own small window. */
  document.addEventListener("click", function (e) {
    var a = e.target.closest && e.target.closest("a.paw-report-print");
    if (!a) return;
    var w = window.open(a.href, "paw-print", "width=820,height=1000");
    if (w) { e.preventDefault(); w.focus(); }
  });
  document.addEventListener("click", function (e) {
    document.querySelectorAll("details.paw-menu[open]").forEach(function (d) {
      if (!d.contains(e.target)) d.removeAttribute("open");
    });
  });
</script>
</body>
</html>"""


def index_string() -> str:
    return _INDEX_STRING


def header(back_href: str | None = None, back_label: str | None = None) -> html.Div:
    """Site header (matches base.html): logo -> home, wordmark, optional back-link,
    account menu."""
    brand_children = [
        html.Img(src="/static/reports/lmu.png",
                 style={"height": "40px", "width": "auto", "display": "block"}),
        html.Span("The Paw", className="paw-header-brand-text", style={
            "fontFamily": "Teko, sans-serif", "fontWeight": "700", "fontSize": "30px",
            "lineHeight": "1", "letterSpacing": "1px", "textTransform": "uppercase",
            "color": "#fff", "whiteSpace": "nowrap"}),
    ]
    brand = html.A(brand_children, href="/",
                   style={"display": "flex", "alignItems": "center", "gap": "12px",
                          "textDecoration": "none"})
    left = [brand]
    if back_href:
        left.append(html.A(back_label or "← Back", href=back_href, style={
            "color": "#fff", "textDecoration": "underline", "fontSize": "14px",
            "marginLeft": "18px"}))
    right = html.Span()
    if current_user.is_authenticated:
        items = [
            html.Div([html.Strong(current_user.name), current_user.role],
                     className="paw-menu-who"),
            html.A("My account", href="/account"),
            html.A("Change password", href="/change-password"),
        ]
        if getattr(current_user, "can_manage_accounts", False):
            items.append(html.A("Account management", href="/accounts"))
        items.append(html.Form([html.Button("Log out", type="submit")],
                               action="/logout", method="POST", className="paw-menu-logout"))
        right = html.Details([
            html.Summary([html.Span(), html.Span(), html.Span()], **{"aria-label": "Menu"}),
            html.Div(items, className="paw-menu-panel"),
        ], className="paw-menu")
    return html.Div([html.Div(left, style={"display": "flex", "alignItems": "center"}),
                     right], className="paw-header", style={
        "background": BANNER, "color": "#fff", "padding": "0 20px", "height": "64px",
        "display": "flex", "alignItems": "center", "justifyContent": "space-between",
        "boxShadow": "0 2px 8px rgba(0,0,0,.15)"})


def section(title: str) -> html.H3:
    return html.H3(title, style={"color": CRIMSON})


BLUE = "#0076A5"  # site brand blue (base.html --blue)


def _btn_style(bg: str) -> dict:
    return {"backgroundColor": bg, "color": "#fff", "border": "none",
            "borderRadius": "4px", "padding": "10px 26px", "fontWeight": "bold",
            "fontSize": "15px", "cursor": "pointer", "textTransform": "uppercase",
            "letterSpacing": "1px"}


def edit_save_buttons(edit_id: str, save_id: str, status_id: str,
                      extra: list | None = None) -> html.Div:
    """A centered row of coach controls: an "Edit" button (unlocks the grid),
    a "Save" button (persists + re-locks), any `extra` buttons, and a status
    line beneath. Shared by the velo board and cauldron so both read the same.
    The Edit/Save wiring (toggling the grid's `editable`) lives in each board's
    callbacks."""
    row = [
        html.Button("Edit", id=edit_id, n_clicks=0, style=_btn_style(BLUE)),
        html.Button("Save", id=save_id, n_clicks=0, style=_btn_style(CRIMSON)),
    ]
    if extra:
        row.extend(extra)
    return html.Div([
        html.Div(row, style={"display": "flex", "justifyContent": "center",
                             "gap": "12px", "flexWrap": "wrap"}),
        html.Div(id=status_id, style={"color": CRIMSON, "fontSize": "14px",
                                      "fontWeight": "bold", "marginTop": "8px"}),
    ], style={"padding": "14px 16px 20px", "textAlign": "center"})
