"""Dash dashboards mounted on the Flask server, protected by Flask-Login.

Hitting (game + HitTrax practice), pitching, and catching Dash modules are
registered here. All /dash/* routes require login.
"""
import logging
import threading

from flask import redirect, request, url_for
from flask_login import current_user

log = logging.getLogger(__name__)

# Guards the cauldron boot-seed (below) to AT MOST ONCE PER PROCESS, not once
# per register_dashboards()/create_app() call. In production each gunicorn
# worker process calls create_app() exactly once, so this doesn't change
# production behavior. In tests, create_app() is invoked dozens of times per
# process -- without this guard every one of those pays a ~2s RDS round-trip
# for ensure_tables()+seed_default_scoring(), even though the config already
# persists in RDS after the first seed.
_CAULDRON_SEEDED = False


def register_dashboards(server):
    _protect_dash_routes(server)
    from app.dashboards.hitting import build_hitting_dash
    build_hitting_dash(server)
    from app.dashboards.pitching import build_pitching_dash
    build_pitching_dash(server)
    from app.dashboards.catching import build_catching_dash
    build_catching_dash(server)
    from app.dashboards.hitting_practice import build_hitting_practice_dash
    build_hitting_practice_dash(server)
    from app.dashboards.game_log import build_game_log_dash
    build_game_log_dash(server)
    from app.dashboards.pitcher_game_log import build_pitcher_game_log_dash
    build_pitcher_game_log_dash(server)
    from app.dashboards.catcher_game_log import build_catcher_game_log_dash
    build_catcher_game_log_dash(server)
    from app.dashboards.bullpen.index import build_bullpen_dash
    build_bullpen_dash(server)
    from app.dashboards.velo_board.index import build_velo_board_dash
    build_velo_board_dash(server)
    from app.dashboards.process_board.index import build_process_board_dash
    build_process_board_dash(server)
    from app.dashboards.hitter_process_board.index import build_hitter_process_board_dash
    build_hitter_process_board_dash(server)
    from app.dashboards.catcher_framing_board.index import build_catcher_framing_board_dash
    build_catcher_framing_board_dash(server)
    from app.dashboards.catcher_stealing_board.index import build_catcher_stealing_board_dash
    build_catcher_stealing_board_dash(server)
    from app.dashboards.cauldron.index import build_cauldron_dash
    build_cauldron_dash(server)
    from app.dashboards.splash_report.index import build_splash_report_dash
    build_splash_report_dash(server)
    _serialize_dash_setup(server)

    # Best-effort: seed cauldron_scoring so a fresh deploy's board isn't inert
    # (empty scoring config -> no grid columns, score_day is a no-op). The
    # seed is idempotent (ON DUPLICATE KEY UPDATE metric=metric) -- calling it
    # again would never clobber a coach's tuned thresholds/points -- but it's
    # still gated to once per PROCESS (not once per create_app() call) purely
    # to avoid paying a redundant RDS round-trip every time create_app() runs
    # (dozens of times per test-suite process). Wrapped so a DB hiccup at
    # boot (e.g. RDS briefly unreachable) never crashes app startup, mirroring
    # warmup.py's swallow-and-log-lazily posture -- the flag is left False on
    # failure so the NEXT create_app() in this process retries the seed.
    global _CAULDRON_SEEDED
    if not _CAULDRON_SEEDED:
        try:
            from app.data import cauldron
            cauldron.ensure_tables()
            cauldron.seed_default_scoring()
            _CAULDRON_SEEDED = True
        except Exception:
            log.warning("cauldron scoring seed failed at startup", exc_info=True)


def _protect_dash_routes(server):
    """Require a logged-in user for anything under /dash/."""
    @server.before_request
    def _require_login_for_dash():
        if request.path.startswith("/dash/") and not current_user.is_authenticated:
            return redirect(url_for("auth.login", next=request.path))


def _serialize_dash_setup(server):
    """Dash 4.4.1's `_setup_server` (run as a before_request hook by every
    Dash app) marks itself done on its FIRST line, then builds the library
    registry. Under gunicorn's threaded workers, a parallel request landing
    in that gap skips setup and 500s with '"dash" is not a registered
    library' -- seen on a phone's first page load right after a restart
    (2026-09-27). Holding a lock until the first run finishes makes those
    requests wait instead; after that it's a plain flag check."""
    lock = threading.Lock()
    funcs = server.before_request_funcs.setdefault(None, [])
    for i, func in enumerate(funcs):
        if getattr(func, "__name__", "") == "_setup_server":
            funcs[i] = _run_once_under(lock, func)


def _run_once_under(lock, setup):
    done = False

    def _setup_server():
        nonlocal done
        if done:
            return
        with lock:
            if not done:
                setup()
                done = True

    return _setup_server
