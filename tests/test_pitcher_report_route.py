"""Tests for the pitcher postgame PDF download route (auth + role gating)."""
from unittest.mock import patch

import pytest

from app import create_app
from app.auth.access import can_view_pitcher_report
from app.extensions import db
from app.auth.models import User
from config import Config


@pytest.fixture
def app_ctx(tmp_path):
    # NOTE: create_app() calls db.create_all() against the *default* config
    # (instance/paw_app.db) as its very last step, before we could override
    # SQLALCHEMY_DATABASE_URI via app.config.update() -- flask-sqlalchemy
    # then caches an engine bound to that default URI for this app object,
    # so a later config.update() would silently be ignored (and tests would
    # leak state into the real app DB across runs). Passing a TestConfig
    # subclass into create_app() up front, as tests/test_auth.py does,
    # avoids that.
    class TestConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"

    app = create_app(TestConfig)
    with app.app_context():
        coach = User(email="c@lmu.edu", name="Coach C", role="coach")
        coach.set_password("x")
        player = User(email="p@lmu.edu", name="Player P", role="player",
                      trackman_id=694990)
        player.set_password("x")
        db.session.add_all([coach, player])
        db.session.commit()
    return app


def _login(client, email):
    # NOTE: auth_bp is registered with no url_prefix, so the login route is
    # "/login", not "/auth/login".
    return client.post("/login", data={"email": email, "password": "x"},
                       follow_redirects=True)


def test_anonymous_gets_401_or_redirect(app_ctx):
    client = app_ctx.test_client()
    resp = client.get("/reports/pitcher/166/1.pdf")
    assert resp.status_code in (302, 401)


def test_coach_gets_pdf(app_ctx):
    client = app_ctx.test_client()
    _login(client, "c@lmu.edu")
    with patch("app.reports.routes.build_pitcher_postgame", return_value=b"%PDF-mock"):
        resp = client.get("/reports/pitcher/166/1.pdf")
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data.startswith(b"%PDF-")
    # Deliver as a real file download (not inline in the browser tab), so the
    # "Download Report" button actually saves a file.
    assert resp.headers["Content-Disposition"].startswith("attachment")
    assert 'filename="pitcher_1_game_166.pdf"' in resp.headers["Content-Disposition"]


# --------------------------- can_view_pitcher_report unit tests ------------

class _StubUser:
    """Minimal stand-in for the attributes can_view_pitcher_report reads."""
    def __init__(self, is_authenticated=True, role="player", trackman_id=None):
        self.is_authenticated = is_authenticated
        self.role = role
        self.trackman_id = trackman_id


# NOTE: can_view_pitcher_report imports pitcher_tm_id_for *inside* the function
# body (`from app.data.pitching_caps import pitcher_tm_id_for`), so the name is
# resolved from app.data.pitching_caps at call time -- that is the correct patch
# target (patching app.auth.access.pitcher_tm_id_for would have no effect,
# since no such module-level name exists there). pitching_caps.pitcher_tm_id_for
# is identity (raw pitcher_id == trackman_id), but these tests still stub it to
# keep the gate's comparison logic under test independent of that fact.
def test_can_view_anonymous_is_false():
    assert can_view_pitcher_report(_StubUser(is_authenticated=False), 1) is False


def test_can_view_coach_is_true(monkeypatch):
    def _boom(pid):  # pragma: no cover - the report gate must not hit the warehouse
        raise AssertionError("view gate must not query pitcher_tm_id_for")
    monkeypatch.setattr("app.data.pitching_caps.pitcher_tm_id_for", _boom)
    assert can_view_pitcher_report(_StubUser(role="coach"), 1) is True


def test_can_view_player_is_true_for_any_pitcher(monkeypatch):
    # Team-transparent VIEW: a player may view ANY pitcher's report, and the
    # gate no longer needs to resolve the pitcher's trackman id at all.
    def _boom(pid):  # pragma: no cover - must not be consulted anymore
        raise AssertionError("view gate must not query pitcher_tm_id_for")
    monkeypatch.setattr("app.data.pitching_caps.pitcher_tm_id_for", _boom)
    assert can_view_pitcher_report(
        _StubUser(role="player", trackman_id=694990), 1) is True
    assert can_view_pitcher_report(
        _StubUser(role="player", trackman_id=None), 1) is True


# --------------------------- route-level player access ---------------------

def test_player_gets_pdf_for_any_pitcher(app_ctx, monkeypatch):
    # Team-transparent: a player may download ANY pitcher's report (view = read;
    # write access to boards/notes stays coach-only elsewhere).
    monkeypatch.setattr("app.data.pitching_caps.pitcher_tm_id_for", lambda pid: 111111)
    client = app_ctx.test_client()
    _login(client, "p@lmu.edu")
    with patch("app.reports.routes.build_pitcher_postgame", return_value=b"%PDF-mock"):
        resp = client.get("/reports/pitcher/166/1.pdf")
    assert resp.status_code == 200
    assert resp.mimetype == "application/pdf"
    assert resp.data.startswith(b"%PDF-")


# --- the report as a page (2026-12-22): Game Center / Bullpen Dashboard frame it ---

def test_report_pages_render_html_framable_only_by_paw(app_ctx):
    client = app_ctx.test_client()
    assert client.get("/reports/pitcher/166/1.html").status_code in (302, 401)
    _login(client, "p@lmu.edu")
    with patch("app.reports.pitcher_postgame._build_html", return_value="<html>pg</html>"):
        resp = client.get("/reports/pitcher/166/1.html")
    assert resp.status_code == 200 and resp.mimetype == "text/html"
    assert resp.get_data(as_text=True) == "<html>pg</html>"
    assert resp.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in resp.headers["Content-Security-Policy-Report-Only"]
    with patch("app.reports.bullpen_report._build_html", return_value="<html>bp</html>"):
        resp = client.get("/reports/bullpen/1/2026-12-01.html")
    assert resp.status_code == 200 and resp.get_data(as_text=True) == "<html>bp</html>"
    # Every other page still refuses to be framed.
    assert client.get("/pitching").headers["X-Frame-Options"] == "DENY"


def test_report_page_with_no_data_says_so(app_ctx):
    from app.reports.pitcher_postgame import ReportDataError
    client = app_ctx.test_client()
    _login(client, "c@lmu.edu")
    with patch("app.reports.pitcher_postgame._build_html", side_effect=ReportDataError("x")):
        resp = client.get("/reports/pitcher/166/1.html")
    assert resp.status_code == 404 and "No postgame report" in resp.get_data(as_text=True)


def test_game_center_and_bullpen_open_on_the_report_with_downloads(app_ctx):
    from flask_login import login_user
    from app.dashboards.bullpen import callbacks as bp_cb, selectors
    from app.dashboards.pitching import callbacks as pit_cb
    from app.dashboards import date_range as dr
    with app_ctx.test_request_context("/"):
        login_user(User.query.filter_by(email="c@lmu.edu").one())
        out = str(pit_cb.postgame_report(1, "20261121-LoyolaMarymount-Private-1"))
        assert "/reports/pitcher/20261121-LoyolaMarymount-Private-1/1.html" in out
        assert "/reports/pitcher/20261121-LoyolaMarymount-Private-1/1.pdf" in out
        assert "all.zip" in out and "Download PDF" in out
        assert "Pick one outing" in str(pit_cb.postgame_report(1, dr.ALL_IN_RANGE))
        bp = str(bp_cb.bullpen_report(1, "2026-12-01"))
        assert "/reports/bullpen/1/2026-12-01.html" in bp and "Download PDF" in bp
        assert "Pick one session" in str(bp_cb.bullpen_report(1, selectors.ALL_SESSIONS))
        assert "No outings in this date range" in str(pit_cb.postgame_report(1, None))
        assert "No bullpen sessions" in str(bp_cb.bullpen_report(1, None))
        login_user(User.query.filter_by(email="p@lmu.edu").one())
        assert "all.zip" not in str(pit_cb.postgame_report(1, "g1"))


def test_report_frame_is_marked_to_fit_the_screen():
    from app.dashboards import report_view
    from app.dashboards.shell import index_string
    view = report_view.report_view("/r.html", "/r.pdf")
    wrap = view.children[0]
    assert wrap.className == "paw-report-fit" and "overflowX" not in wrap.style
    assert wrap.to_plotly_json()["props"]["data-page-w"] == 768
    assert ".paw-report-fit" in index_string() and "scale(" in index_string()


def test_bullpen_print_view_opens_the_one_page_with_the_print_dialog(app_ctx):
    from flask_login import login_user
    from app.dashboards.bullpen import callbacks as bp_cb
    from app.dashboards.pitching import callbacks as pit_cb
    from app.dashboards.shell import index_string
    with app_ctx.test_request_context("/"):
        login_user(User.query.filter_by(email="c@lmu.edu").one())
        bp = str(bp_cb.bullpen_report(1, "2026-12-01"))
        assert "/reports/bullpen/1/2026-12-01.html?print=1" in bp and "paw-report-print" in bp
        assert "paw-report-print" not in str(pit_cb.postgame_report(1, "g1"))
    assert "a.paw-report-print" in index_string() and "window.open" in index_string()
    client = app_ctx.test_client()
    _login(client, "c@lmu.edu")
    with patch("app.reports.bullpen_report._build_html", return_value="<html><body>bp</body></html>"):
        plain = client.get("/reports/bullpen/1/2026-12-01.html").get_data(as_text=True)
        printed = client.get("/reports/bullpen/1/2026-12-01.html?print=1").get_data(as_text=True)
    assert "window.print" not in plain
    assert "window.print" in printed and printed.endswith("</body></html>")


def test_dashboard_grid_gives_spare_height_to_the_content_row():
    """With no outings the tall player card used to stretch the filters row
    and push the tabs far down the page (2026-12-28 coaches)."""
    from app.dashboards.shell import index_string
    css = index_string()
    row = css[css.index(".paw-dash-row {"):]
    assert "grid-template-rows: auto 1fr;" in row[:row.index("}")]
