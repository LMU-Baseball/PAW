"""Built on the Bluff's Week Plan tab: one week of the pitcher's program, arm
feel always on top, and the checklist for a tapped day dropping open under the
week (2026-12-22 coaches: Day Plan and Calendar merged into one Week Plan tab;
2026-12-28: just the current seven days, and the Pitching Grid is where the
days are programmed, so the build and day-type tools are gone).

Everyone can look at any pitcher's program. A pitcher ticks boxes and rates
arm feel only on their own; coaches can on anyone's. Callbacks
(splash_report/callbacks.py) re-check that.
"""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

import plotly.graph_objects as go
from dash import dcc, html
from flask_login import current_user

from app.dashboards.shell import BLUE, CRIMSON
from app.data import pitching_program as P
from app.data import player_checkin as PC
from app.data import splash_report as SR
from app.data.pitching_grid import GRID_WEEK_TYPE

_DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_TEKO = "Teko, Arial, sans-serif"
_CARD = {"background": "rgba(255,255,255,.96)", "border": "1px solid #ddd", "borderRadius": "8px",
         "padding": "12px 14px", "boxShadow": "0 1px 4px rgba(0,0,0,.08)"}
_BTN = {"border": "none", "borderRadius": "4px", "padding": "6px 14px", "cursor": "pointer",
        "fontWeight": "bold", "color": "#fff"}

GRID_URL = "/pitching-grid/"
LOW_DAY_NOTE = ("Rate your arm 1 or 2 on a Moderate or High day and that day switches to a "
                "low (Recovery) day right away. No need to submit anything.")


def can_log(player_id) -> bool:
    """Ticking boxes and arm feel: coaches for anyone, a pitcher for themselves."""
    if player_id is None or not current_user.is_authenticated:
        return False
    if getattr(current_user, "is_coach", False):
        return True
    own = getattr(current_user, "trackman_id", None)
    return own is not None and not SR.is_demo_player(player_id) and int(own) == int(player_id)


def week_of(d: date) -> date:
    return P.monday_of(d)


def default_window(player_id, today: date | None = None) -> str:
    """The week shown first (its Monday): this week, or the program's first
    week when it hasn't started yet."""
    today = today or date.today()
    start = P.program_start(player_id) if player_id is not None else None
    if start is not None and start > today:
        return week_of(start).isoformat()
    return week_of(today).isoformat()


def _btn(text, id_, color=BLUE, **style):
    return html.Button(text, id=id_, n_clicks=0, style={**_BTN, "backgroundColor": color, **style})


def _pill(template: str, kind: str) -> html.Span:
    color = P.KIND_COLORS.get(kind, "#888")
    return html.Span(template, style={
        "background": color, "color": "#fff", "borderRadius": "12px", "padding": "2px 12px",
        "fontWeight": "bold", "fontSize": "14px"})


# ---------------------------------- week -----------------------------------

def _cell(iso: str, day: dict | None, prog: tuple[int, int] | None, kind: str | None,
          *, selected: bool, today: bool, thrown: dict | None = None) -> html.Button:
    d = date.fromisoformat(iso)
    color = P.KIND_COLORS.get(kind, "#ddd")
    top = [html.Span(f"{_DAYS[d.weekday()].title()} {d.month}/{d.day}",
                     style={"fontWeight": "bold", "color": CRIMSON if today else "#555"})]
    if prog and prog[1] and d <= date.today():
        pct = round(100 * prog[0] / prog[1])
        top.append(html.Span(("✓ " if pct == 100 else "") + f"{pct}%",
                             style={"color": BLUE, "fontWeight": "bold", "float": "right"}))
    body = [html.Div(top)]
    if day:
        body.append(html.Div(day["template"], style={"fontFamily": _TEKO, "fontSize": "21px",
                                                     "lineHeight": "1.1", "marginTop": "2px",
                                                     "color": "#161616"}))
        if day.get("low_from"):
            body.append(html.Div(f"was {day['low_from']} · arm feel",
                                 style={"fontSize": "12px", "color": CRIMSON,
                                        "fontWeight": "bold"}))
        if day["week_type"] == GRID_WEEK_TYPE and day["note"]:
            body.append(html.Div(day["note"], title="From the Pitching Grid",
                                 style={"fontSize": "12px", "fontWeight": "bold",
                                        "color": "#161616"}))
        body += [html.Div(w, style={"fontSize": "12px", "color": "#333"}) for w in day["work"]]
    if thrown:
        body.append(html.Div("⚾ " + PC.headline(thrown), title="Thrown (Trackman / live pen)",
                             style={"fontSize": "12px", "fontWeight": "bold", "color": BLUE,
                                    "marginTop": "3px"}))
    return html.Button(body, id={"type": "prog-cell", "date": iso}, n_clicks=0, style={
        "textAlign": "left", "verticalAlign": "top", "background": "#fff", "cursor": "pointer",
        "border": f"2px solid {CRIMSON if selected else '#e2e2e2'}",
        "borderLeft": f"5px solid {color}", "borderRadius": "6px", "padding": "6px 8px",
        "minHeight": "92px", "width": "100%", "fontSize": "13px"})


def calendar_view(player_id, window_start: str, selected: str, *, open_day: bool = False,
                  is_coach: bool = False) -> html.Div:
    """One week, Monday to Sunday (2026-12-28 coaches: just the current seven
    days, not the month). With `open_day`, the selected day's checklist drops
    open under the week when the day is in it."""
    if player_id is None:
        return html.Div("Select a pitcher.")
    first = week_of(date.fromisoformat(window_start))
    last = first + timedelta(days=6)
    days = P.read_days(player_id, first, last)
    prog = P.progress(player_id, first, last)
    thrown = PC.throwing_days(player_id, first, last)
    kinds = {iso: P.get_template(d["template"], player_id)["kind"] for iso, d in days.items()}
    today = date.today().isoformat()
    head = [html.Div(d, style={"textAlign": "center", "fontWeight": "bold", "color": "#555",
                               "fontSize": "13px"}) for d in _DAYS]
    cells = []
    for i in range(7):
        iso = (first + timedelta(days=i)).isoformat()
        cells.append(_cell(iso, days.get(iso), prog.get(iso), kinds.get(iso),
                           selected=iso == selected, today=iso == today, thrown=thrown.get(iso)))
    drop = None
    if open_day and selected and first.isoformat() <= selected <= last.isoformat():
        drop = day_view(player_id, selected, is_coach=is_coach)
    if drop is not None:
        cells.append(html.Div(drop, className="paw-week-drop", style={"gridColumn": "1 / -1"}))
    span = (f"{first:%b} {first.day} – {last:%b} {last.day}" if first.month != last.month
            else f"{first:%b} {first.day} – {last.day}")
    title = html.Div(f"Week of {span}, {last.year}", style={
        "fontFamily": _TEKO, "fontSize": "28px", "textAlign": "center", "lineHeight": "1",
        "marginBottom": "6px"})
    grid = html.Div(head + cells, style={
        "display": "grid", "gridTemplateColumns": "repeat(7, minmax(96px, 1fr))",
        "gap": "6px", "minWidth": "700px"})
    legend = html.Div([html.Span([html.Span(style={
        "display": "inline-block", "width": "12px", "height": "12px", "borderRadius": "3px",
        "background": P.KIND_COLORS[k], "marginRight": "5px", "verticalAlign": "middle"}),
        P.KIND_LABELS[k]], style={"marginRight": "16px"}) for k in P.KINDS]
        + [html.Span("% = share of boxes ticked · ⚾ = pitches thrown · top velo · "
                     "tap a day for its checklist",
                     style={"color": BLUE, "fontWeight": "bold"})],
        style={"fontSize": "13px", "marginTop": "10px"})
    empty = None
    if not days:
        empty = html.Div(["No program this week yet.",
                          html.Span([" Coaches program the week on the ",
                                     html.A("Pitching Grid", href=GRID_URL), "."])
                          if getattr(current_user, "is_coach", False) else None],
                         style={"padding": "8px 0", "fontWeight": "bold", "color": CRIMSON})
    # The day-tap callback also listens to the open day's ‹ › ✕ buttons, and
    # Dash skips a callback whose inputs aren't on the page, so with no day
    # open (folded, an Off day) they stay here hidden or taps would do nothing.
    hidden = None if drop is not None else html.Div(
        [html.Button(id=i, n_clicks=0) for i in ("prog-prev-day", "prog-next-day",
                                                 "prog-close-day")],
        style={"display": "none"})
    return html.Div([title, empty, html.Div(grid, style={"overflowX": "auto"}), legend, hidden])


# ------------------------------- day checklist -----------------------------

def _box_button(key: str, label: str, on: bool, enabled: bool) -> html.Button:
    return html.Button(("✓" if on else "") + label, id={"type": "prog-box", "key": key},
                       n_clicks=0, disabled=not enabled, style={
        "background": BLUE if on else "#fff", "color": "#fff" if on else BLUE,
        "border": f"2px solid {BLUE}", "borderRadius": "6px", "padding": "2px 10px",
        "marginRight": "6px", "fontWeight": "bold", "minWidth": "30px",
        "cursor": "pointer" if enabled else "default"})


def _item_row(item: dict, checks: set, enabled: bool) -> html.Div:
    keys = item["keys"]
    done = all(k in checks for k in keys)
    if item["boxes"]:
        mark = html.Span("✓" if done else "", style={
            "display": "inline-flex", "alignItems": "center", "justifyContent": "center",
            "width": "26px", "height": "26px", "borderRadius": "50%", "flex": "none",
            "background": BLUE if done else "#fff", "border": f"2px solid {BLUE}",
            "color": "#fff", "fontWeight": "bold"})
    else:
        mark = html.Button("✓" if done else "", id={"type": "prog-box", "key": keys[0]},
                           n_clicks=0, disabled=not enabled, style={
            "width": "26px", "height": "26px", "borderRadius": "50%", "flex": "none",
            "background": BLUE if done else "#fff", "border": f"2px solid {BLUE}",
            "color": "#fff", "fontWeight": "bold", "padding": "0",
            "cursor": "pointer" if enabled else "default"})
    text = [html.Div(item["title"], style={"fontWeight": "bold"})]
    if item["rx"]:
        text.append(html.Div(item["rx"], style={"color": "#333"}))
    if item["note"]:
        text.append(html.Div(item["note"], style={"color": "#555", "fontSize": "13px"}))
    if item["boxes"]:
        text.append(html.Div([_box_button(f"{item['id']}:{b}", b, f"{item['id']}:{b}" in checks,
                                          enabled) for b in item["boxes"]],
                             style={"marginTop": "4px"}))
    return html.Div([mark, html.Div(text)], style={
        "display": "flex", "gap": "12px", "alignItems": "flex-start", "padding": "8px 0",
        "borderTop": "1px solid #eee"})


def _arm_row(arm_feel, enabled: bool, d: date | None = None, note: str = "") -> html.Div:
    """The 1-5 buttons, then an optional note on the rating; hovering the
    picked button shows its note (2026-12-28 coaches)."""
    buttons = [html.Button(str(n), id={"type": "prog-arm", "score": n}, n_clicks=0,
                           disabled=not enabled,
                           title=note if note and arm_feel == n else None, style={
        "flex": "1", "padding": "8px 0", "borderRadius": "6px", "fontWeight": "bold",
        "fontSize": "16px", "cursor": "pointer" if enabled else "default",
        "background": CRIMSON if arm_feel == n else "#fff",
        "color": "#fff" if arm_feel == n else "#161616", "border": "1px solid #ccc"})
        for n in P.ARM_FEEL]
    return html.Div([
        html.Div([html.Span("How does your arm feel? Rate it before you throw."),
                  html.Span(f"{d:%a} {d:%b} {d.day}" if d else "",
                            style={"color": CRIMSON})],
                 style={"fontWeight": "bold", "marginBottom": "6px", "display": "flex",
                        "justifyContent": "space-between", "gap": "8px", "flexWrap": "wrap"}),
        html.Div(buttons, style={"display": "flex", "gap": "8px"}),
        html.Div([html.Span(P.ARM_FEEL_ENDS[0]), html.Span(P.ARM_FEEL_ENDS[1])],
                 style={"display": "flex", "justifyContent": "space-between", "fontSize": "13px",
                        "color": "#555", "marginTop": "4px"}),
        dcc.Input(id="prog-arm-note", type="text", value=note, debounce=True,
                  disabled=not enabled, maxLength=P.ARM_NOTE_MAX,
                  placeholder="Add a note on your rating (optional)" if enabled else "",
                  style={"width": "100%", "marginTop": "8px", "padding": "6px 8px",
                         "border": "1px solid #ccc", "borderRadius": "6px",
                         "fontSize": "14px", "boxSizing": "border-box"}),
    ], style={**_CARD, "borderTop": f"3px solid {CRIMSON}"})


def arm_panel(player_id, iso: str) -> html.Div:
    """Top of the Week Plan, always showing: rate the selected day's arm feel,
    beside the last four weeks of ratings."""
    if player_id is None:
        return html.Div()
    d = date.fromisoformat(iso)
    log = P.read_log(player_id, d)
    return html.Div([_arm_row(log["arm_feel"], can_log(player_id), d, log["arm_note"]),
                     _arm_trend(player_id, d)], className="paw-arm-panel")


def day_view(player_id, iso: str, *, is_coach: bool):
    """The checklist that drops open under a tapped day: the day's type,
    what was thrown, and its boxes. An Off day (or nothing planned) has no
    checklist, so it opens nothing unless something was thrown that day."""
    if player_id is None:
        return None
    d = date.fromisoformat(iso)
    plan = P.checklist(player_id, d)
    week = P.week_number(player_id, d)
    nav_btn = {"background": "#fff", "border": "1px solid #ccc", "borderRadius": "6px",
               "padding": "4px 14px", "fontSize": "18px", "cursor": "pointer"}
    sub = []
    if plan and week:
        ab = plan["week_type"] if plan["week_type"] in ("A", "B") else None
        sub.append(f"Week {week}" + (f" · {ab} week" if ab else ""))
    header = html.Div([
        html.Button("‹", id="prog-prev-day", n_clicks=0, style=nav_btn),
        html.Div([html.Div(f"{d:%A}, {d:%b} {d.day}", style={"fontWeight": "bold",
                                                            "fontSize": "18px"}),
                  html.Div(sub, style={"color": "#555", "fontSize": "13px"}),
                  html.Div(_pill(plan["template"], plan["kind"]) if plan else None,
                           style={"marginTop": "4px"})],
                 style={"textAlign": "center"}),
        html.Div([html.Button("›", id="prog-next-day", n_clicks=0, style=nav_btn),
                  html.Button("✕", id="prog-close-day", n_clicks=0, title="Close",
                              style={**nav_btn, "marginLeft": "6px"})]),
    ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "center",
              "marginBottom": "10px"})
    parts = [header]
    if plan and plan.get("low_from"):
        parts.append(html.Div([html.Strong("Moved to a low day. "),
                               f"Arm feel was rated 1 or 2 on this {plan['low_from']} day."],
                              style={**_CARD, "borderLeft": f"5px solid {CRIMSON}",
                                     "marginBottom": "10px"}))
    if plan and plan["week_type"] == GRID_WEEK_TYPE and plan["note"]:
        parts.append(html.Div([html.Strong("Pitching Grid: "), plan["note"]],
                              style={**_CARD, "marginBottom": "10px"}))
    thrown = PC.throwing_days(player_id, d, d).get(iso)
    if thrown:
        parts.append(_thrown_card(thrown))
    if plan is None or plan["kind"] == "off":
        if not thrown:
            return None
        parts.append(html.Div("Off day." if plan else "Nothing planned for this day.",
                              style={"padding": "6px 0", "fontWeight": "bold"}))
    else:
        log = P.read_log(player_id, d)
        enabled = can_log(player_id)
        if plan["note"] and plan["week_type"] != GRID_WEEK_TYPE:
            parts.append(html.Div([html.Strong("Coach note: "), plan["note"]],
                                  style={**_CARD, "marginBottom": "10px"}))
        all_keys = [k for items in plan["sections"].values() for it in items for k in it["keys"]]
        done = sum(1 for k in all_keys if k in log["checks"])
        if plan["total"]:
            pct = round(100 * done / plan["total"])
            parts.append(html.Div([
                html.Div([html.Strong(f"{done} of {plan['total']} boxes"), html.Span(f"{pct}%")],
                         style={"display": "flex", "justifyContent": "space-between"}),
                html.Div(html.Div(style={"width": f"{pct}%", "height": "100%",
                                         "background": BLUE, "borderRadius": "4px"}),
                         style={"height": "8px", "background": "#e4e4e4", "borderRadius": "4px",
                                "marginTop": "4px"}),
            ], style={"marginBottom": "10px"}))
        for section, items in plan["sections"].items():
            keys = [k for it in items for k in it["keys"]]
            sec_done = sum(1 for k in keys if k in log["checks"])
            parts.append(html.Div([
                html.Div([html.Span(section.upper(), style={"fontFamily": _TEKO,
                                                            "fontSize": "22px"}),
                          html.Span(f"{sec_done} of {len(keys)}", style={"fontWeight": "bold",
                                                                        "color": "#555"})],
                         style={"display": "flex", "justifyContent": "space-between",
                                "alignItems": "center"}),
                *[_item_row(it, log["checks"], enabled) for it in items],
            ], style={**_CARD, "borderTop": f"3px solid {CRIMSON}", "marginBottom": "10px"}))
    return html.Div(parts, style={"background": "#f6f6f6", "border": f"2px solid {CRIMSON}",
                                  "borderRadius": "8px", "padding": "10px 12px",
                                  "margin": "2px 0 6px"})


def _thrown_card(thrown: dict[str, dict]) -> html.Div:
    """What the pitcher actually threw that day, one line per source."""
    rows = []
    for source, label in PC.SOURCES:
        s = thrown.get(source)
        if not s:
            continue
        stats = [html.Strong(f"{s['pitches']} pitches")]
        if s["top_velo"] is not None:
            stats.append(html.Span(f" · top {s['top_velo']:.1f}"))
        if s["fb_avg"] is not None:
            stats.append(html.Span(f" · FB avg {s['fb_avg']:.1f}"))
        rows.append(html.Div([
            html.Div(label, style={"fontWeight": "bold", "color": CRIMSON, "fontSize": "13px"}),
            html.Div(stats),
            html.Div(PC.mix_line(s), style={"color": "#555", "fontSize": "13px"}),
        ], style={"padding": "6px 0", "borderTop": "1px solid #eee"}))
    return html.Div([
        html.Div([html.Span("THROWN", style={"fontFamily": _TEKO, "fontSize": "22px"}),
                  html.Span("from Trackman and live pens", style={"color": "#555",
                                                                 "fontSize": "13px"})],
                 style={"display": "flex", "justifyContent": "space-between",
                        "alignItems": "center"}),
        *rows,
    ], style={**_CARD, "borderTop": f"3px solid {BLUE}", "marginBottom": "10px"})


_FEEL_COLOR = {1: "#c0193a", 2: "#e0663a", 3: "#d9a400", 4: "#6aa84f", 5: "#3E9B5B"}


def hover_note(note: str) -> str:
    """A rating's note under its score in the trend's hover box, wrapped so a
    long one stays readable."""
    if not note:
        return ""
    lines, line = [], ""
    for word in note.split():
        if line and len(line) + len(word) > 40:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    return "<br>" + "<br>".join(escape(x) for x in lines)


def _arm_trend(player_id, d: date) -> html.Div:
    """Arm feel for the four weeks up to the selected day. A dot with a note
    is drawn bigger; hovering it shows the note."""
    first = d - timedelta(days=27)
    log = P.arm_feel_log(player_id, first, d)
    notes = P.arm_notes(player_id, first, d)
    head = html.Div([html.Span("ARM FEEL · LAST 4 WEEKS", style={"fontFamily": _TEKO,
                                                                  "fontSize": "22px"}),
                     html.Span(f"avg {sum(log.values()) / len(log):.1f}" if log else "",
                               style={"color": "#555", "fontWeight": "bold"})],
                    style={"display": "flex", "justifyContent": "space-between",
                           "alignItems": "center"})
    if not log:
        body = html.Div("No ratings yet. Rate arm feel on the checklist each throwing day.",
                        style={"color": "#888", "fontStyle": "italic", "padding": "8px 0"})
    else:
        xs = sorted(log)
        ys = [log[x] for x in xs]
        fig = go.Figure(go.Scatter(
            x=xs, y=ys, mode="lines+markers", line=dict(color="#bbb", width=2),
            marker=dict(size=[15 if x in notes else 11 for x in xs],
                        color=[_FEEL_COLOR[y] for y in ys],
                        line=dict(color=["#161616" if x in notes else "#fff" for x in xs],
                                  width=1)),
            customdata=[hover_note(notes.get(x, "")) for x in xs],
            hovertemplate="%{x|%a %b %-d}: %{y}%{customdata}<extra></extra>"))
        fig.update_layout(
            height=170, margin=dict(l=26, r=8, t=8, b=24), showlegend=False,
            paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(255,255,255,0.9)",
            font=dict(family="Teko, sans-serif", size=13),
            xaxis=dict(range=[first.isoformat(), (d + timedelta(days=1)).isoformat()],
                       showgrid=False, tickformat="%b %-d"),
            yaxis=dict(range=[0.5, 5.5], tickvals=[1, 2, 3, 4, 5], gridcolor="#eee"))
        body = dcc.Graph(figure=fig, config={"displayModeBar": False},
                         style={"height": "170px"})
    foot = f"1 = {P.ARM_FEEL_ENDS[0]} · 5 = {P.ARM_FEEL_ENDS[1]} · hover a dot to read its note"
    return html.Div([head, body, html.Div(foot, style={"fontSize": "12px", "color": "#666"})],
                    style={**_CARD, "borderTop": f"3px solid {CRIMSON}", "marginBottom": "10px"})


def panels(player_id, *, is_coach: bool) -> list:
    """The Week Plan tab plus the stores it shares with its callbacks, which
    redraw it from the stores; the first paint is drawn here directly, with
    today's checklist open."""
    from app.dashboards.splash_report.layout import tab_panel
    today = date.today().isoformat()
    window = default_window(player_id)
    calendar = html.Div([
        html.Div([
            html.Span("WEEK PLAN", style={"fontFamily": _TEKO, "fontSize": "30px",
                                          "color": CRIMSON}),
            html.Div([_btn("← Prev week", "prog-prev-weeks", BLUE),
                      _btn("This week", "prog-today", BLUE),
                      _btn("Next week →", "prog-next-weeks", BLUE),
                      html.A("Pitching Grid", href=GRID_URL, style={
                          **_BTN, "backgroundColor": CRIMSON, "textDecoration": "none",
                          "display": "inline-block"})],
                     style={"display": "flex", "gap": "6px", "flexWrap": "wrap"}),
        ], style={"display": "flex", "justifyContent": "space-between", "alignItems": "center",
                  "flexWrap": "wrap", "gap": "8px", "marginBottom": "8px"}),
        html.Div(calendar_view(player_id, window, today, open_day=True, is_coach=is_coach),
                 id="prog-calendar"),
    ], style=_CARD)
    return [
        dcc.Store(id="prog-selected", data=today),
        dcc.Store(id="prog-open", data=True),
        dcc.Store(id="prog-window", data=window),
        dcc.Store(id="prog-refresh", data=0),
        html.Div(id="prog-status", style={"color": CRIMSON, "fontWeight": "bold",
                                          "textAlign": "center", "minHeight": "20px"}),
        tab_panel("calendar", html.Div([
            html.Div(arm_panel(player_id, today), id="prog-arm"),
            calendar,
            html.Div(LOW_DAY_NOTE, className="paw-low-day-note",
                     style={"fontSize": "13px", "color": "#555", "textAlign": "center",
                            "padding": "10px 4px 4px"}),
        ], className="paw-day-col")),
    ]
