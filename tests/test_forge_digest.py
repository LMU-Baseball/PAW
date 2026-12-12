"""The Forge's 5 PM / 10 PM digest emails: who gets what, once per slot, never
twice for the same message. Throwaway SQLite app DB; email goes to the console
outbox, never SES."""
import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

from app import create_app
from app.auth import mail
from app.auth.models import User
from app.data import forge as F
from app.data import forge_digest as D
from app.extensions import db
from config import Config


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.delenv("FORGE_S3_BUCKET", raising=False)
    monkeypatch.delenv("PAW_MAIL_BACKEND", raising=False)
    monkeypatch.delenv("PAW_REVERIFY_EXEMPT_EMAILS", raising=False)
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    class TestConfig(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + path.replace("\\", "/")

    application = create_app(TestConfig)
    with application.app_context():
        for email, name, role, kind in (("coach@lmu.edu", "Sean Coach", "coach", None),
                                        ("a@lmu.edu", "Adam Behrens", "player", "pitcher"),
                                        ("b@lmu.edu", "Ryan Bresaw", "player", "both"),
                                        ("h@lmu.edu", "Cam Casado", "player", "position"),
                                        ("rec@gmail.com", "Rec Ruit", "recruit", None)):
            u = User(email=email, name=name, role=role, player_type=kind)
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


def _chan(email):
    return F.channel_of(_user(email)).id


def _post(author_email, channel_email, body="hi"):
    return F.add_post(_chan(channel_email), _user(author_email), body).id


def _slot(hour, day_offset=0):
    """Five past a slot hour, Pacific, today -- always within a day of the
    posts the test just wrote, so the 24 h look-back keeps them."""
    local = datetime.now(D.TZ).replace(hour=hour, minute=5, second=0, microsecond=0)
    local += timedelta(days=day_offset)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def _sent(outbox):
    return {m["To"]: m for m in outbox}


def _utc(y, mo, d, h, mi):
    return datetime(y, mo, d, h, mi, tzinfo=D.TZ).astimezone(timezone.utc).replace(tzinfo=None)


@pytest.mark.parametrize("local, slot", [
    ((2026, 12, 10, 17, 0), "2026-12-10 17:00"),
    ((2026, 12, 10, 18, 59), "2026-12-10 17:00"),
    ((2026, 12, 10, 16, 59), None),
    ((2026, 12, 10, 19, 0), None),
    ((2026, 12, 10, 22, 10), "2026-12-10 22:00"),
    ((2026, 12, 10, 23, 59), "2026-12-10 22:00"),
    ((2026, 7, 1, 17, 10), "2026-07-01 17:00"),  # daylight time
])
def test_due_slot_is_5pm_and_10pm_pacific_with_a_two_hour_window(local, slot):
    assert D.due_slot(_utc(*local)) == slot


def test_player_hears_only_about_their_own_channel_coach_about_all(app, mail_on):
    with app.app_context():
        coach2 = User(email="coach2@lmu.edu", name="Robbie Coach", role="coach")
        coach2.set_password("password123")
        coach2.mark_email_verified()
        db.session.add(coach2)
        db.session.commit()
        _post("a@lmu.edu", "a@lmu.edu", "Thanks coach")
        _post("coach2@lmu.edu", "a@lmu.edu", "Nice work on the slider")
        _post("coach@lmu.edu", "b@lmu.edu", "Send me your pen video")
        _post("rec@gmail.com", "rec@gmail.com", "Hi from high school")
        F.add_post(F.sandbox_channel().id, _user("coach@lmu.edu"), "testing")
        assert D.run_due(_slot(17)) == 4
    sent = _sent(mail_on)
    assert set(sent) == {"a@lmu.edu", "b@lmu.edu", "coach@lmu.edu", "coach2@lmu.edu"}
    a = sent["a@lmu.edu"].get_content()
    assert "Nice work on the slider" in a and "pen video" not in a and "Thanks coach" not in a
    coach = sent["coach@lmu.edu"].get_content()
    assert "Thanks coach" in coach and "Hi from high school" in coach and "testing" not in coach
    assert "Adam Behrens (2)" in coach and "Rec Ruit (1)" in coach
    assert "Send me your pen video" in sent["coach2@lmu.edu"].get_content()
    assert "/forge/" in coach and "/account" in coach
    assert sent["a@lmu.edu"]["Subject"] == "The Forge: 1 new message"


def test_recruit_hears_about_their_own_channel(app, mail_on):
    with app.app_context():
        _post("coach@lmu.edu", "rec@gmail.com", "Welcome to LMU")
        D.run_due(_slot(17))
    assert "Welcome to LMU" in _sent(mail_on)["rec@gmail.com"].get_content()


def test_a_slot_sends_once_and_a_message_is_never_emailed_twice(app, mail_on):
    with app.app_context():
        _post("coach@lmu.edu", "a@lmu.edu", "first note")
        assert D.run_due(_slot(17)) == 1
        assert D.run_due(_slot(17) + timedelta(minutes=30)) == 0
        assert D.run_due(_slot(22)) == 0
        second = db.session.get(F.ForgePost, _post("coach@lmu.edu", "a@lmu.edu", "second note"))
        # Inside tomorrow's 24 h look-back whatever time of day the test runs.
        second.created_at = _slot(17, day_offset=1) - timedelta(hours=1)
        db.session.commit()
        assert D.run_due(_slot(17, day_offset=1)) == 1
    last = mail_on[-1].get_content()
    assert "second note" in last and "first note" not in last


def test_read_muted_and_old_messages_are_left_out(app, mail_on):
    with app.app_context():
        read = _post("coach@lmu.edu", "a@lmu.edu", "already seen")
        F.mark_read(_user("a@lmu.edu").id, _chan("a@lmu.edu"), read)
        old = db.session.get(F.ForgePost, _post("coach@lmu.edu", "b@lmu.edu", "stale"))
        old.created_at = F._now() - timedelta(days=3)
        db.session.commit()
        _post("a@lmu.edu", "a@lmu.edu", "for the coaches")
        D.set_muted(_user("coach@lmu.edu").id, True)
        assert D.run_due(_slot(17)) == 0
    assert not mail_on


def test_nothing_sent_and_slot_not_used_up_while_email_is_off(app):
    with app.app_context():
        _post("coach@lmu.edu", "a@lmu.edu", "note")
        assert D.run_due(_slot(17)) == 0
        assert D.ForgeDigestRun.query.count() == 0


def test_unverified_and_inactive_accounts_get_nothing(app, mail_on):
    with app.app_context():
        _user("a@lmu.edu").email_verified_at = None
        _user("b@lmu.edu").is_active = False
        db.session.commit()
        _post("coach@lmu.edu", "a@lmu.edu", "note")
        _post("coach@lmu.edu", "b@lmu.edu", "note")
        assert D.run_due(_slot(17)) == 0


def _login(app, email):
    c = app.test_client()
    c.post("/login", data={"email": email, "password": "password123"})
    return c


def test_account_page_toggle_for_pitchers_coaches_and_recruits_only(app):
    assert b"Forge emails" in _login(app, "a@lmu.edu").get("/account").data
    assert b"Forge emails" in _login(app, "coach@lmu.edu").get("/account").data
    assert b"Forge emails" not in _login(app, "h@lmu.edu").get("/account").data
    rec = _login(app, "rec@gmail.com")
    assert b"Forge emails" in rec.get("/account").data
    rec.post("/account/email-settings", data={"save_emails": "1"})
    with app.app_context():
        assert D.is_muted(_user("rec@gmail.com").id)
    rec.post("/account/email-settings", data={"digest": "y", "save_emails": "1"})
    with app.app_context():
        assert not D.is_muted(_user("rec@gmail.com").id)


def test_posting_in_your_channel_counts_as_reading_what_came_before(app, mail_on):
    with app.app_context():
        _post("coach@lmu.edu", "a@lmu.edu", "Nice work")
        _post("a@lmu.edu", "a@lmu.edu", "Thanks coach")
        D.run_due(_slot(17))
    assert "a@lmu.edu" not in _sent(mail_on)
