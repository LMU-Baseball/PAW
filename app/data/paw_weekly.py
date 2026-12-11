"""The weekly "All Things PAW" email to the account admins (2026-12-10 meeting;
admins only per Brad 2026-12-11 -- the coaches on PAW_ACCOUNT_ADMINS): Monday
7 AM Pacific, a summary of last week -- who signed up (flagging any non-LMU
email, so a stranger who got hold of a signup code stands out), who was
removed, who signed in, Forge activity, and the games and bullpens loaded.

Sent by the Forge worker (scripts/forge_transcode.py) next to the digests and
claimed per week in `paw_weekly_runs` the same way, so it goes out once.
Admins can turn it off on their account page.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from app.auth.mail import mail_enabled, send_mail
from app.auth.models import User, _reverify_exempt, is_lmu_email
from app.data import forge as F
from app.data.forge_digest import TZ, _base_url
from app.extensions import db

log = logging.getLogger(__name__)

WEEKDAY = 0  # Monday
HOUR = 7
GRACE = timedelta(hours=6)
BUSIEST_CHANNELS = 3


class PawWeeklyUser(db.Model):
    __tablename__ = "paw_weekly_users"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    muted = db.Column(db.Boolean, nullable=False, default=False)


class PawWeeklyRun(db.Model):
    __tablename__ = "paw_weekly_runs"

    slot = db.Column(db.String(32), primary_key=True)
    ran_at = db.Column(db.DateTime, nullable=False, default=F._now)
    sent = db.Column(db.Integer, nullable=False, default=0)


def is_muted(user_id: int) -> bool:
    state = db.session.get(PawWeeklyUser, user_id)
    return bool(state and state.muted)


def set_muted(user_id: int, muted: bool) -> None:
    state = db.session.get(PawWeeklyUser, user_id)
    if state is None:
        state = PawWeeklyUser(user_id=user_id)
        db.session.add(state)
    state.muted = bool(muted)
    db.session.commit()


def due_slot(now_utc: datetime | None = None) -> datetime | None:
    """This Monday 7 AM Pacific (aware) while inside the send window, else None."""
    now_utc = now_utc or F._now()
    local = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ)
    if local.weekday() != WEEKDAY:
        return None
    start = local.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    return start if start <= local < start + GRACE else None


def _utc(local: datetime) -> datetime:
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def data_counts(first: date, last: date) -> dict | None:
    """Games and bullpens loaded for [first, last] from the analytics tables,
    or None if they can't be read (the email still goes out without them)."""
    from app.data.hitting_caps import LMU_BATTER_TEAM
    from app.db import query_df
    params = {"t": LMU_BATTER_TEAM, "s": first.isoformat(), "e": last.isoformat()}
    try:
        games = query_df(
            "SELECT COUNT(DISTINCT GameID) AS games, COUNT(*) AS pitches FROM GAMES "
            "WHERE (PitcherTeam = :t OR BatterTeam = :t) AND Date BETWEEN :s AND :e", params)
        pens = query_df(
            "SELECT COUNT(DISTINCT Pitcher, Date) AS sessions, COUNT(*) AS pitches FROM BULLPEN "
            "WHERE Date BETWEEN :s AND :e", params)
    except Exception:
        log.exception("weekly PAW summary: analytics counts failed")
        return None
    return {"games": int(games.iloc[0]["games"] or 0),
            "game_pitches": int(games.iloc[0]["pitches"] or 0),
            "bullpens": int(pens.iloc[0]["sessions"] or 0),
            "bullpen_pitches": int(pens.iloc[0]["pitches"] or 0)}


def _plural(n: int, word: str) -> str:
    if n == 1:
        return f"1 {word}"
    return f"{n} {word}{'es' if word.endswith('ch') else 's'}"


def _account_line(u: User) -> str:
    role = {"coach": "coach", "recruit": "recruit"}.get(u.role, u.player_type or "player")
    notes = []
    if not is_lmu_email(u.email):
        notes.append("NOT AN LMU EMAIL")
    if u.email_verified_at is None:
        notes.append("email not confirmed yet")
    if not u.is_active:
        notes.append("since deleted")
    tail = f"  <-- {', '.join(notes)}" if notes else ""
    return f"  - {u.name} <{u.email}>, {role}{tail}"


def compose(slot_local: datetime, counts: dict | None) -> tuple[str, str]:
    start, end = _utc(slot_local - timedelta(days=7)), _utc(slot_local)
    first = (slot_local - timedelta(days=7)).date()
    last = (slot_local - timedelta(days=1)).date()
    week = f"{first:%b} {first.day} - {last:%b} {last.day}"

    signups = (User.query.filter(User.created_at >= start, User.created_at < end)
               .order_by(User.created_at).all())
    flagged = [u for u in signups if not is_lmu_email(u.email)]
    removed = (User.query.filter(User.removed_at >= start, User.removed_at < end)
               .order_by(User.removed_at).all())
    logins = dict(db.session.query(User.role, func.count(User.id))
                  .filter(User.last_login_at >= start, User.last_login_at < end)
                  .group_by(User.role).all())

    channels = {c.id: c for c in F.ForgeChannel.query.all() if not c.is_sandbox}
    posts = (F.ForgePost.query.filter(F.ForgePost.created_at >= start,
                                      F.ForgePost.created_at < end,
                                      F.ForgePost.deleted_at.is_(None),
                                      F.ForgePost.channel_id.in_(channels or [0])).all())
    videos = F.ForgeVideo.query.filter(F.ForgeVideo.created_at >= start,
                                       F.ForgeVideo.created_at < end,
                                       F.ForgeVideo.channel_id.in_(channels or [0])).all()
    files = F.ForgeFile.query.filter(F.ForgeFile.created_at >= start,
                                     F.ForgeFile.created_at < end,
                                     F.ForgeFile.channel_id.in_(channels or [0])).all()
    per_channel: dict[int, int] = {}
    for p in posts:
        per_channel[p.channel_id] = per_channel.get(p.channel_id, 0) + 1
    busiest = sorted(per_channel.items(), key=lambda kv: (-kv[1], channels[kv[0]].name.lower()))

    subject = f"All Things PAW: {week}"
    if flagged:
        subject += f" ({_plural(len(flagged), 'non-LMU sign-up')} to check)"

    lines = [f"All Things PAW, {week}", ""]
    if flagged:
        lines += [f"Check {'this sign-up' if len(flagged) == 1 else 'these sign-ups'}: "
                  f"{'it is' if len(flagged) == 1 else 'they are'} not from an LMU email. "
                  "If you don't recognize someone, delete the account on the Accounts page.", ""]

    lines.append(f"ACCOUNTS: {_plural(len(signups), 'new sign-up')}")
    lines += [_account_line(u) for u in signups]
    if removed:
        lines.append(f"  {_plural(len(removed), 'account')} deleted: "
                     + ", ".join(u.name for u in removed))
    lines.append(f"  Signed in this week: {_plural(logins.get('player', 0), 'player')}, "
                 f"{_plural(logins.get('coach', 0), 'coach')}"
                 + (f", {_plural(logins['recruit'], 'recruit')}" if logins.get("recruit") else ""))
    lines.append("")

    uplift = sum(1 for f in files if f.tag == "uplift")
    lines.append(f"THE FORGE: {_plural(len(posts), 'message')}, {_plural(len(videos), 'video')}, "
                 f"{_plural(len(files), 'file')}"
                 + (f" ({_plural(uplift, 'Uplift report')})" if uplift else ""))
    if busiest:
        lines.append("  Busiest channels: " + ", ".join(
            f"{channels[cid].name} ({n})" for cid, n in busiest[:BUSIEST_CHANNELS]))
    lines.append("")

    if counts is None:
        lines.append("DATA LOADED: couldn't be read this week.")
    else:
        lines.append(f"DATA LOADED: {_plural(counts['games'], 'game')} "
                     f"({_plural(counts['game_pitches'], 'pitch')}), "
                     f"{_plural(counts['bullpens'], 'bullpen')} "
                     f"({_plural(counts['bullpen_pitches'], 'pitch')})")
    base = _base_url()
    lines += ["", f"Accounts page: {base}/accounts", f"Open the PAW: {base}/", "",
              f"To stop these emails, turn them off on your account page: {base}/account"]
    return subject, "\n".join(lines)


def _recipients() -> list[User]:
    exempt = _reverify_exempt()
    muted = {s.user_id for s in PawWeeklyUser.query.filter_by(muted=True).all()}
    users = User.query.filter(User.role == "coach", User.is_active.is_(True),
                              User.released_at.is_(None),
                              User.email_verified_at.isnot(None)).all()
    return [u for u in users
            if u.can_manage_accounts and u.id not in muted and u.email not in exempt]


def _claim(slot: str) -> PawWeeklyRun | None:
    if db.session.get(PawWeeklyRun, slot) is not None:
        return None
    run = PawWeeklyRun(slot=slot)
    db.session.add(run)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    return run


def run_due(now_utc: datetime | None = None) -> int:
    """Send this week's summary if it's Monday morning and it hasn't gone out.
    Returns how many emails were sent."""
    if not mail_enabled():
        return 0
    slot_local = due_slot(now_utc)
    if slot_local is None:
        return 0
    run = _claim(slot_local.strftime("%Y-%m-%d %H:%M"))
    if run is None:
        return 0
    counts = data_counts((slot_local - timedelta(days=7)).date(),
                         (slot_local - timedelta(days=1)).date())
    subject, body = compose(slot_local, counts)
    sent = 0
    for user in _recipients():
        if send_mail(user.email, subject, body):
            sent += 1
        else:
            log.warning("weekly PAW summary to %s failed", user.email)
    run.sent = sent
    db.session.commit()
    return sent
