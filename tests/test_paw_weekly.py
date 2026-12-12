"""The Monday "All Things PAW" summary to account admins: when it goes out, that it
goes once, and what it says (non-LMU sign-ups flagged). Throwaway SQLite app
DB; the analytics counts are stubbed; email goes to the console outbox."""
import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.auth import mail
from app.auth.models import User
from app.data import forge as F
from app.data import paw_weekly as W
from app.extensions import db
from config import Config

COUNTS = {"games": 2, "game_pitches": 301, "bullpens": 9, "bullpen_pitches": 1}


def _utc(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=W.TZ).astimezone(timezone.utc).replace(tzinfo=None)


def _slot_utc():
    """7:30 AM Pacific on the most recent Monday."""
    today = datetime.now(W.TZ).date()
    monday = today - timedelta(days=today.weekday())
    return _utc(monday.year, monday.month, monday.day, 7, 30)


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.delenv("FORGE_S3_BUCKET", raising=False)
    monkeypatch.delenv("PAW_MAIL_BACKEND", raising=False)
    monkeypatch.delenv("PAW_REVERIFY_EXEMPT_EMAILS", raising=False)
    monkeypatch.setenv("PAW_ACCOUNT_ADMINS", "coach@lmu.edu,coach2@lmu.edu")
    monkeypatch.setattr(W, "data_counts", lambda first, last: dict(COUNTS))
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    class TestConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + path.replace("\\", "/")

    application = create_app(TestConfig)
    long_ago = _slot_utc() - timedelta(days=60)
    with application.app_context():
        for email, name, role, kind in (("coach@lmu.edu", "Sean Coach", "coach", None),
                                        ("coach2@lmu.edu", "Robbie Coach", "coach", None),
                                        ("coach3@lmu.edu", "Ferg Coach", "coach", None),
                                        ("a@lmu.edu", "Adam Behrens", "player", "pitcher")):
            u = User(email=email, name=name, role=role, player_type=kind, created_at=long_ago)
            u.set_password("password123")
            u.mark_email_verified()
            db.session.add(u)
        db.session.commit()
        F.sync_channels()
    mail.outbox.clear()
    yield application
    with application.app_context():
        db.session.remove()
        db.engine.dispose()
    try:
        os.remove(path)
    except PermissionError:
        pass


@pytest.fixture()
def mail_on(monkeypatch):
    monkeypatch.setenv("PAW_MAIL_BACKEND", "console")
    mail.outbox.clear()
    return mail.outbox


def _user(email):
    return User.query.filter_by(email=email).one()


def _signup(email, name, role="player", days_before_slot=2, verified=True):
    u = User(email=email, name=name, role=role,
             player_type="pitcher" if role == "player" else None,
             created_at=_slot_utc() - timedelta(days=days_before_slot))
    u.set_password("password123")
    if verified:
        u.mark_email_verified()
    db.session.add(u)
    db.session.commit()
    return u


@pytest.mark.parametrize("local, due", [
    ((2026, 12, 14, 7, 0), True),     # Monday
    ((2026, 12, 14, 12, 59), True),
    ((2026, 12, 14, 6, 59), False),
    ((2026, 12, 14, 13, 0), False),
    ((2026, 12, 15, 7, 30), False),   # Tuesday
    ((2026, 7, 6, 7, 30), True),      # daylight time
])
def test_due_monday_7am_pacific_with_a_six_hour_window(local, due):
    assert (W.due_slot(_utc(*local)) is not None) == due


def test_only_account_admins_get_it_once_a_week(app, mail_on):
    with app.app_context():
        assert W.run_due(_slot_utc()) == 2
        assert W.run_due(_slot_utc() + timedelta(hours=2)) == 0
    assert {m["To"] for m in mail_on} == {"coach@lmu.edu", "coach2@lmu.edu"}


def test_non_lmu_signups_are_flagged_in_subject_and_body(app, mail_on):
    with app.app_context():
        _signup("new@lion.lmu.edu", "New Freshman")
        _signup("stranger@gmail.com", "Some Stranger")
        _signup("rec@gmail.com", "Rec Ruit", role="recruit", verified=False)
        _signup("old@gmail.com", "Last Month", days_before_slot=20)
        W.run_due(_slot_utc())
    msg = mail_on[0]
    assert "2 non-LMU sign-ups to check" in msg["Subject"]
    body = msg.get_content()
    assert "ACCOUNTS: 3 new sign-ups" in body
    assert "New Freshman <new@lion.lmu.edu>, pitcher\n" in body
    assert "Some Stranger <stranger@gmail.com>, pitcher  <-- NOT AN LMU EMAIL" in body
    assert "Rec Ruit <rec@gmail.com>, recruit  <-- NOT AN LMU EMAIL, email not confirmed yet" in body
    assert "Last Month" not in body
    assert "/accounts" in body and "/account" in body


def test_quiet_week_has_no_flag_and_reports_forge_and_data(app, mail_on):
    with app.app_context():
        when = _slot_utc() - timedelta(days=1)
        for body in ("one", "two"):
            p = F.add_post(F.channel_of(_user("a@lmu.edu")).id, _user("coach@lmu.edu"), body)
            p.created_at = when
        F.add_post(F.sandbox_channel().id, _user("coach@lmu.edu"), "test").created_at = when
        _user("a@lmu.edu").last_login_at = when
        _user("coach@lmu.edu").last_login_at = when
        db.session.commit()
        W.run_due(_slot_utc())
    msg = mail_on[0]
    assert "check" not in msg["Subject"]
    body = msg.get_content()
    assert "ACCOUNTS: 0 new sign-ups" in body
    assert "Signed in this week: 1 player, 1 coach" in body
    assert "THE FORGE: 2 messages, 0 videos, 0 files" in body
    assert "Busiest channels: Adam Behrens (2)" in body
    assert "DATA LOADED: 2 games (301 pitches), 9 bullpens (1 pitch)" in body


def test_still_sent_when_analytics_counts_fail(app, mail_on, monkeypatch):
    monkeypatch.setattr(W, "data_counts", lambda first, last: None)
    with app.app_context():
        assert W.run_due(_slot_utc()) == 2
    assert "DATA LOADED: couldn't be read this week." in mail_on[0].get_content()


def test_muted_players_and_unverified_coaches_get_nothing(app, mail_on):
    with app.app_context():
        W.set_muted(_user("coach@lmu.edu").id, True)
        _user("coach2@lmu.edu").email_verified_at = None
        db.session.commit()
        assert W.run_due(_slot_utc()) == 0


def test_nothing_sent_and_week_not_used_up_while_email_is_off(app):
    with app.app_context():
        assert W.run_due(_slot_utc()) == 0
        assert W.PawWeeklyRun.query.count() == 0


def test_new_accounts_record_when_they_signed_up(app):
    app.test_client().post("/register", data={
        "name": "Fresh Player", "email": "fresh@lmu.edu", "password": "password123",
        "confirm": "password123", "player_type": ["pitcher"]})
    with app.app_context():
        u = _user("fresh@lmu.edu")
        assert u.created_at is not None and F._now() - u.created_at < timedelta(minutes=1)


def _login(app, email):
    c = app.test_client()
    c.post("/login", data={"email": email, "password": "password123"})
    return c


def test_account_page_toggle_is_admins_only(app):
    assert b"Weekly summary" not in _login(app, "a@lmu.edu").get("/account").data
    not_admin = _login(app, "coach3@lmu.edu")
    assert b"Weekly summary" not in not_admin.get("/account").data
    not_admin.post("/account/email-settings", data={"save_emails": "1"})
    with app.app_context():
        assert not W.is_muted(_user("coach3@lmu.edu").id)
    coach = _login(app, "coach@lmu.edu")
    assert b"Weekly summary" in coach.get("/account").data
    coach.post("/account/email-settings", data={"save_emails": "1"})
    with app.app_context():
        assert W.is_muted(_user("coach@lmu.edu").id)
    coach.post("/account/email-settings", data={"weekly": "y", "save_emails": "1"})
    with app.app_context():
        assert not W.is_muted(_user("coach@lmu.edu").id)


def test_player_health_lists_arm_feel_lowest_first(app, mail_on, monkeypatch):
    from app.data import pitching_program as P
    monkeypatch.setattr(W, "pitcher_name", lambda pid: "Kaczynski, Joe")
    slot = W.due_slot(_slot_utc())
    mon = (slot - timedelta(days=7)).date()
    with app.app_context():
        _user("a@lmu.edu").trackman_id = 501
        db.session.commit()
        P.set_arm_feel(501, mon, 4)
        P.set_arm_feel(501, mon + timedelta(days=1), 2)
        P.set_arm_feel(777, mon + timedelta(days=2), 5)
        P.set_arm_feel(-9001, mon, 1)            # the Bluff demo player
        P.set_arm_feel(501, mon - timedelta(days=1), 1)  # the week before
        W.run_due(_slot_utc())
    body = mail_on[0].get_content()
    tue = mon + timedelta(days=1)
    assert "PLAYER HEALTH: arm feel (1 = sore, 5 = great), 2 pitchers logged" in body
    assert (f"  - Adam Behrens: low 2 (Tue {tue.month}/{tue.day}), avg 3.0, 2 days\n"
            "  - Kaczynski, Joe: low 5") in body


def test_player_health_when_nothing_logged(app, mail_on):
    with app.app_context():
        W.run_due(_slot_utc())
    assert "PLAYER HEALTH: no arm-feel ratings logged this week." in mail_on[0].get_content()


def test_one_save_button_sets_forge_and_weekly_together(app):
    from app.data import forge_digest as D
    coach = _login(app, "coach@lmu.edu")
    page = coach.get("/account").data
    assert page.count(b"Save email settings") == 1
    assert b"Save weekly setting" not in page and b"Save email setting<" not in page
    coach.post("/account/email-settings", data={"weekly": "y", "save_emails": "1"})
    with app.app_context():
        uid = _user("coach@lmu.edu").id
        assert D.is_muted(uid) and not W.is_muted(uid)
    coach.post("/account/email-settings", data={"digest": "y", "save_emails": "1"})
    with app.app_context():
        assert not D.is_muted(uid) and W.is_muted(uid)
