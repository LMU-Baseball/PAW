"""Dash callbacks: selection -> stores -> reactive sidebar/session-dd/tab/trends."""
from __future__ import annotations

from dash import Input, Output, State
from flask_login import current_user

from app.data import bullpen as B
from app.dashboards import date_range as dr, report_view
from app.dashboards.bullpen import layout, selectors
from app.dashboards.bullpen.tabs import overlay, trends, video


def _resolve(pitcher_id):
    is_coach = bool(getattr(current_user, "is_coach", False))
    own = getattr(current_user, "trackman_id", None)
    return selectors.resolve_pitcher(pitcher_id, is_coach=is_coach, own_trackman_id=own)


def bullpen_report(pitcher_id, session_date):
    """The Bullpen Report tab: the picked session's one-pager, with Download
    PDF under it (2026-12-22 coaches: replaces Session Detail)."""
    if pitcher_id is None:
        return report_view.empty("Select a pitcher.")
    if not session_date:
        return report_view.empty("No bullpen sessions in this date range.")
    if session_date == selectors.ALL_SESSIONS:
        return report_view.empty("Pick one session to see its bullpen report.")
    return report_view.report_view(*report_view.bullpen_urls(pitcher_id, session_date),
                                   print_view=True)


def register_callbacks(dash_app) -> None:

    # Preset dropdown (or pitcher) change -> resolve the range + toggle the calendar.
    @dash_app.callback(
        Output("bp-daterange", "start_date"), Output("bp-daterange", "end_date"),
        Output("bp-cal-wrap", "style"),
        Input("bp-date-preset", "value"), Input("bp-pitcher-dd", "value"),
        prevent_initial_call=True,
    )
    def _on_preset(preset, pitcher_id):
        from dash import no_update
        show = {"display": "block" if preset == "custom" else "none", "marginTop": "6px"}
        if preset == "custom":
            return no_update, no_update, show
        pid = _resolve(pitcher_id)
        anchor = layout._bullpen_anchor(pid)
        s, e = dr.preset_range(preset, anchor)
        return max(str(s), layout.WINDOW_MIN), str(e), show

    # Date-range change -> refresh pitcher dropdown to only those with a bullpen
    # in range; keep the current selection if it's still valid, else fall back
    # to the first available pitcher (coach-only; players stay locked to self).
    @dash_app.callback(
        Output("bp-pitcher-dd", "options"), Output("bp-pitcher-dd", "value"),
        Input("bp-daterange", "start_date"), Input("bp-daterange", "end_date"),
        State("bp-pitcher-dd", "value"),
        prevent_initial_call=True,
    )
    def _on_daterange_pitchers(start, end, current_pitcher_id):
        is_coach = bool(getattr(current_user, "is_coach", False))
        own = getattr(current_user, "trackman_id", None)
        opts = selectors.pitcher_options(is_coach=is_coach, own_trackman_id=own,
                                         start=start, end=end)
        values = {o["value"] for o in opts}
        value = current_pitcher_id if current_pitcher_id in values else (
            opts[0]["value"] if opts else None)
        return opts, value

    # Pitcher or date-range change -> refresh session dropdown (default most-recent).
    @dash_app.callback(
        Output("bp-session-dd", "options"), Output("bp-session-dd", "value"),
        Input("bp-pitcher-dd", "value"),
        Input("bp-daterange", "start_date"), Input("bp-daterange", "end_date"),
        prevent_initial_call=True,
    )
    def _on_pitcher_or_range(pitcher_id, start, end):
        pid = _resolve(pitcher_id)
        if pid is None or not start or not end:
            return [], None
        opts = selectors.session_dropdown_options(B.session_options(pid, start, end))
        return opts, selectors.default_session_value(opts)

    # Any selection change -> selection store + sidebar.
    @dash_app.callback(
        Output("bp-selection", "data"), Output("bp-sidebar", "children"),
        Input("bp-pitcher-dd", "value"), Input("bp-session-dd", "value"),
        Input("bp-daterange", "start_date"), Input("bp-daterange", "end_date"),
    )
    def _on_selection(pitcher_id, session_date, start, end):
        pid = _resolve(pitcher_id)
        data = {"pitcher_id": pid, "session_date": session_date, "start": start, "end": end}
        return data, layout.sidebar(pid, start, end)

    # Tab or selection change -> render the active tab.
    @dash_app.callback(
        Output("bp-tab-content", "children"),
        Input("bp-tabs", "value"), Input("bp-selection", "data"),
    )
    def _render_tab(tab, sel):
        sel = sel or {}
        pid = _resolve(sel.get("pitcher_id"))
        if tab == "trends":
            return trends.render(pid, sel.get("start"), sel.get("end"))
        if tab == "video":
            return video.render(pid, sel.get("session_date"))
        if tab == "overlay":
            return overlay.render(pid, sel.get("start"), sel.get("end"))
        return bullpen_report(pid, sel.get("session_date"))
