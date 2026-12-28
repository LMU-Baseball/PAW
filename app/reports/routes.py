"""Report download routes.

Every PDF route distinguishes three failure modes rather than collapsing them
into one 500:

- `ReportDataError`  -> 404. There is nothing to report on.
- `ReportEngineError` -> 503 + a readable message. The renderer is broken (no
  Chromium, missing shared libraries, out of memory, a wedged browser). This is
  an infrastructure fault, not a bad request, and it used to surface as an
  opaque "Internal Server Error" with the real cause lost.
"""
import io
import logging
import re
import zipfile

import pandas as pd
from flask import Blueprint, Response, abort, render_template, request
from flask_login import current_user, login_required

from app.auth.access import can_view_pitcher_report, can_view_bullpen
from app.data import pitching_caps
from app.data import bullpen as BULL
from app.reports.pdf import ReportEngineError
from app.reports import bullpen_report as _bullpen_report
from app.reports import pitcher_postgame as _pitcher_postgame
from app.reports.pitcher_postgame import ReportDataError, build_pitcher_postgame
from app.reports.bullpen_report import build_bullpen_report

log = logging.getLogger(__name__)

report_bp = Blueprint("reports", __name__, url_prefix="/reports")

_ENGINE_DOWN = (
    "The report engine is unavailable on this server, so the PDF could not be "
    "rendered. The data is fine -- this is a problem with the host, not the "
    "report. Details are in the server log."
)


def _engine_unavailable(exc: ReportEngineError, what: str) -> Response:
    """503 with a readable body instead of a bare 500."""
    log.error("report engine unavailable building %s: %s", what, exc)
    return Response("\n\n".join([_ENGINE_DOWN, f"({exc})", ""]),
                    status=503, mimetype="text/plain")


_NO_REPORT = ("<!DOCTYPE html><html><body style=\"font-family:Arial,sans-serif;"
              "color:#555;padding:24px\">{}</body></html>")


# The page is already one 8 x 10 in sheet (@page in dark_report.css), so the
# print view is the same page with the print dialog opened for it.
_PRINT_ON_LOAD = ("<script>window.addEventListener('load', function () "
                  "{ setTimeout(function () { window.print(); }, 300); });</script>")


def _report_page(build, *args, empty: str) -> Response:
    """The report as a web page, for Game Center and the Bullpen Dashboard to
    show in place (2026-12-22 coaches: the report opens on the page, with a
    PDF download under it). Only PAW's own pages may frame it."""
    try:
        body, status = build(*args), 200
    except ReportDataError:
        body, status = _NO_REPORT.format(empty), 404
    if status == 200 and request.args.get("print") == "1":
        body = body.replace("</body>", _PRINT_ON_LOAD + "</body>", 1)
    resp = Response(body, status=status, mimetype="text/html")
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Content-Security-Policy-Report-Only"] = "frame-ancestors 'self'"
    return resp


def _safe(text: str) -> str:
    """Filesystem-safe slug for a filename fragment."""
    return re.sub(r"[^0-9A-Za-z._-]+", "_", str(text)).strip("_") or "report"


@report_bp.route("/pitching")
@login_required
def pitching_landing():
    """Pick a recent game, then download any of that game's pitcher reports.

    A Season dropdown (default = current season, same convention as
    bullpen_landing) scopes the game list so last year's games don't clog it
    once this season has more than a game or two -- see pitching_caps.recent_games.
    """
    from app.data import seasons
    season = request.args.get("season") or seasons.current_season()
    if season not in seasons.available_seasons():
        season = seasons.current_season()
    s_b, e_b = seasons.season_bounds(season)

    games = pitching_caps.recent_games(limit=500, start=s_b, end=e_b)
    # GameID is an opaque string (numeric for warehouse-backfilled games,
    # composite like "20261013-LoyolaMarymount-Private-3" for cron/scrimmage
    # loads -- see pitching_caps.games_for_pitcher), so this is never int()-cast.
    game_id = request.args.get("game_id") or None
    sort = request.args.get("sort", "pitch")
    if sort not in ("pitch", "alpha"):
        sort = "pitch"

    selected = None
    pitchers = None
    if game_id is not None:
        match = games[games["game_id"] == game_id]
        if not match.empty:
            selected = match.iloc[0].to_dict()
        pitchers = pitching_caps.pitchers_for_game(game_id, sort=sort).to_dict("records")

    return render_template(
        "reports/pitching_landing.html",
        seasons=seasons.available_seasons(), season=season,
        games=games.to_dict("records"),
        game_id=game_id,
        selected_game=selected,
        pitchers=pitchers,
        sort=sort,
    )


@report_bp.route("/pitcher/<game_id>/<int:pitcher_id>.pdf")
@login_required
def pitcher_pdf(game_id: str, pitcher_id: int):
    if not can_view_pitcher_report(current_user, pitcher_id):
        abort(403)
    try:
        pdf = build_pitcher_postgame(game_id, pitcher_id)
    except ReportDataError:
        abort(404)
    except ReportEngineError as exc:
        return _engine_unavailable(exc, f"pitcher {pitcher_id} game {game_id}")
    return Response(
        pdf, mimetype="application/pdf",
        headers={"Content-Disposition":
                 f'attachment; filename="pitcher_{pitcher_id}_game_{game_id}.pdf"'},
    )


@report_bp.route("/pitcher/<game_id>/<int:pitcher_id>.html")
@login_required
def pitcher_page(game_id: str, pitcher_id: int):
    if not can_view_pitcher_report(current_user, pitcher_id):
        abort(403)
    return _report_page(_pitcher_postgame._build_html, game_id, pitcher_id,
                        empty="No postgame report for this pitcher in this game.")


@report_bp.route("/pitching/<game_id>/all.zip")
@login_required
def pitching_all_zip(game_id: str):
    """Download every viewable LMU pitcher report for a game as one ZIP.

    Uses the same LMU-only picker list and the same per-pitcher access gate as
    the individual downloads, so a coach gets the whole game and a player gets
    only their own outing. Reports build one at a time (cached after the first
    build), so the first "Download All" for a game can take several seconds.
    """
    sort = request.args.get("sort", "pitch")
    if sort not in ("pitch", "alpha"):
        sort = "pitch"

    pitchers = pitching_caps.pitchers_for_game(game_id, sort=sort).to_dict("records")
    viewable = [p for p in pitchers
                if can_view_pitcher_report(current_user, p["player_id"])]
    if not viewable:
        abort(404)

    buf = io.BytesIO()
    used_names: set[str] = set()
    written = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in viewable:
            try:
                pdf = build_pitcher_postgame(game_id, p["player_id"])
            except ReportDataError:
                continue  # skip non-LMU / no-data pitchers rather than failing all
            except ReportEngineError as exc:
                # Don't keep looping: a broken renderer fails every pitcher, and
                # swallowing it would return an empty zip -> a misleading 404.
                return _engine_unavailable(exc, f"game {game_id} zip")
            name = f"{_safe(p['display_name'])}.pdf"
            if name in used_names:  # dedupe identical display names
                name = f"{_safe(p['display_name'])}_{p['player_id']}.pdf"
            used_names.add(name)
            zf.writestr(name, pdf)
            written += 1

    if written == 0:
        abort(404)

    # Friendly zip name: LMU_pitching_<date>_vs_<opp>.zip when context is available.
    zip_name = f"LMU_pitching_reports_game_{game_id}.zip"
    try:
        ctx = pitching_caps.game_context(game_id)
        opp = ctx["away_team"] if ctx["lmu_is_home"] else ctx["home_team"]
        zip_name = f"LMU_pitching_{_safe(ctx['game_date'])}_vs_{_safe(opp)}.zip"
    except Exception:  # noqa: BLE001 -- name is cosmetic; never fail the download
        pass

    buf.seek(0)
    return Response(
        buf.getvalue(), mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


@report_bp.route("/bullpen")
@login_required
def bullpen_landing():
    """Pick an LMU pitcher, then download a bullpen session report.

    Team-transparent VIEW: every account (coach or player) sees the full LMU
    pitcher list and may download any bullpen report (the PDF gate is view-open
    too). WRITE access to the boards/notes stays coach-only elsewhere.

    A Season dropdown (default = current season) scopes the pitcher list to
    pitchers with a bullpen in that academic year, and the session list to that
    season's sessions.
    """
    from datetime import date
    from app.data import seasons
    # Bullpen data (unlike GAMES) lands well before any game is played, so this
    # defaults to today's real calendar season -- same fix and rationale as
    # Velo Board/Cauldron. See
    # docs/superpowers/specs/2026-08-25-post-slaa-fixes-design.md §4.
    todays_season = seasons.season_label_for(date.today().isoformat())
    season = request.args.get("season") or todays_season
    if season not in seasons.available_seasons():
        season = todays_season
    s_b, e_b = seasons.season_bounds(season)

    pitchers = BULL.lmu_bullpen_pitchers(start=s_b, end=e_b)
    from app.data import lmu_roster
    pitchers = lmu_roster.union_with_roster(
        pitchers, season, ("pitcher",), "pitcher_id", "pitcher")
    # union_with_roster's placeholder rows have no `sessions` column, so the
    # concat upcasts the whole column to float (NaN for placeholders, "1.0"
    # instead of "1" for real counts) -- both show wrong in the dropdown.
    if not pitchers.empty:
        pitchers["sessions"] = pd.to_numeric(
            pitchers["sessions"], errors="coerce").fillna(0).astype(int)
    pid = request.args.get("pitcher_id", type=int)
    sessions = None
    selected = None
    if pid is not None and can_view_bullpen(current_user, pid):
        match = pitchers[pitchers["pitcher_id"] == pid]
        if not match.empty:
            selected = match.iloc[0].to_dict()
            # Only this season's sessions (sessions_for is all-time).
            sessions = [r for r in BULL.sessions_for(pid).to_dict("records")
                        if s_b <= str(r["date"]) <= e_b]
    return render_template(
        "reports/bullpen_landing.html",
        seasons=seasons.available_seasons(), season=season,
        pitchers=pitchers.to_dict("records"), pitcher_id=pid,
        selected=selected, sessions=sessions,
        data_max_date=BULL.bullpen_data_max_date(),
    )


@report_bp.route("/bullpen/<int:pitcher_id>/<date>.html")
@login_required
def bullpen_page(pitcher_id: int, date: str):
    if not can_view_bullpen(current_user, pitcher_id):
        abort(403)
    return _report_page(_bullpen_report._build_html, pitcher_id, date,
                        empty="No bullpen report for this session.")


@report_bp.route("/bullpen/<int:pitcher_id>/<date>.pdf")
@login_required
def bullpen_pdf(pitcher_id: int, date: str):
    if not can_view_bullpen(current_user, pitcher_id):
        abort(403)
    try:
        pdf = build_bullpen_report(pitcher_id, date)
    except ReportDataError:
        abort(404)
    except ReportEngineError as exc:
        return _engine_unavailable(exc, f"bullpen {pitcher_id} {date}")
    return Response(
        pdf, mimetype="application/pdf",
        headers={"Content-Disposition":
                 f'attachment; filename="bullpen_{pitcher_id}_{_safe(date)}.pdf"'},
    )
