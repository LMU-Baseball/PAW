"""The Forge's email digest: at 5 PM and 10 PM Pacific, each person with new
unread Forge messages gets one email listing them (2026-12-10 meeting).

Who hears about what matches the unread badges: coaches get every channel
(team and recruits, not the coach test channel); a player or recruit only
their own channel. A message goes in at most one digest, and only messages
from the last day count, so nobody gets a backlog dump or the same unread
message twice. Nothing is sent when there's nothing new.

Run by the Forge worker (scripts/forge_transcode.py), which polls every 20 s;
`forge_digest_runs` records each slot so a restart or a second worker never
sends a slot twice. A slot the worker missed by more than GRACE (server down)
is skipped rather than sent late.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.exc import IntegrityError

from app.auth.mail import mail_enabled, send_mail
from app.auth.models import PITCHER_TYPES, User, _reverify_exempt
from app.data import forge as F
from app.extensions import db

log = logging.getLogger(__name__)

TZ = ZoneInfo("America/Los_Angeles")
SLOT_HOURS = (17, 22)
GRACE = timedelta(hours=2)
LOOKBACK = timedelta(hours=24)
PREVIEWS_PER_CHANNEL = 3
PREVIEW_CHARS = 120


class ForgeDigestUser(db.Model):
    """Per-person digest state: the newest post already emailed, and opt-out."""
    __tablename__ = "forge_digest_users"

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    last_post_id = db.Column(db.Integer, nullable=False, default=0)
    muted = db.Column(db.Boolean, nullable=False, default=False)
    sent_at = db.Column(db.DateTime)


class ForgeDigestRun(db.Model):
    __tablename__ = "forge_digest_runs"

    slot = db.Column(db.String(32), primary_key=True)
    ran_at = db.Column(db.DateTime, nullable=False, default=F._now)
    sent = db.Column(db.Integer, nullable=False, default=0)


def _base_url() -> str:
    return (os.getenv("PAW_BASE_URL") or "https://paw.lmubaseball.com").rstrip("/")


def gets_digests(user) -> bool:
    """Whether the account page offers the digest: people with a channel to hear about."""
    return bool(user.is_coach or getattr(user, "is_recruit", False)
                or (user.role == "player" and user.player_type in PITCHER_TYPES))


def is_muted(user_id: int) -> bool:
    state = db.session.get(ForgeDigestUser, user_id)
    return bool(state and state.muted)


def set_muted(user_id: int, muted: bool) -> None:
    state = db.session.get(ForgeDigestUser, user_id)
    if state is None:
        state = ForgeDigestUser(user_id=user_id, last_post_id=0)
        db.session.add(state)
    state.muted = bool(muted)
    db.session.commit()


def due_slot(now_utc: datetime | None = None) -> str | None:
    """The slot to send now ("2026-12-10 17:00" Pacific), or None between slots."""
    now_utc = now_utc or F._now()
    local = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ)
    for hour in SLOT_HOURS:
        start = local.replace(hour=hour, minute=0, second=0, microsecond=0)
        if start <= local < start + GRACE:
            return start.strftime("%Y-%m-%d %H:%M")
    return None


def _channels_for(user) -> list[F.ForgeChannel]:
    channels = [c for c in F.ForgeChannel.query.all() if not c.is_sandbox]
    if user.is_coach:
        return channels
    return [c for c in channels if c.user_id == user.id]


def unread_for(user, since_post_id: int, now_utc: datetime) -> list[F.ForgePost]:
    channels = _channels_for(user)
    if not channels:
        return []
    reads = {r.channel_id: r.last_read_post_id
             for r in F.ForgeRead.query.filter_by(user_id=user.id).all()}
    posts = (F.ForgePost.query
             .filter(F.ForgePost.channel_id.in_([c.id for c in channels]),
                     F.ForgePost.author_id != user.id,
                     F.ForgePost.deleted_at.is_(None),
                     F.ForgePost.id > since_post_id,
                     F.ForgePost.created_at >= now_utc - LOOKBACK)
             .order_by(F.ForgePost.id).all())
    return [p for p in posts if p.id > reads.get(p.channel_id, 0)]


def _preview(post: F.ForgePost) -> str:
    text = " ".join((post.body or "").split())
    if not text:
        text = (f"[file: {post.file.name}]" if post.file is not None
                else "[video]" if post.video_id else "[message]")
    if len(text) > PREVIEW_CHARS:
        text = text[:PREVIEW_CHARS - 1].rstrip() + "…"
    verb = "replied" if post.parent_id else "wrote"
    return f"{post.author.name} {verb}: {text}"


def compose(user, posts: list[F.ForgePost]) -> tuple[str, str]:
    by_channel: dict[int, list[F.ForgePost]] = {}
    for p in posts:
        by_channel.setdefault(p.channel_id, []).append(p)
    names = {c.id: c.name for c in F.ForgeChannel.query.filter(
        F.ForgeChannel.id.in_(by_channel)).all()}
    n = len(posts)
    subject = f"The Forge: {n} new message{'s' if n != 1 else ''}"
    lines = [f"Hi {user.name.split()[0]},", "",
             f"You have {n} new unread message{'s' if n != 1 else ''} in The Forge:", ""]
    for channel_id, items in sorted(by_channel.items(), key=lambda kv: names.get(kv[0], "").lower()):
        lines.append(f"{names.get(channel_id, 'Channel')} ({len(items)})")
        for p in items[-PREVIEWS_PER_CHANNEL:]:
            lines.append(f"  - {_preview(p)}")
        if len(items) > PREVIEWS_PER_CHANNEL:
            lines.append(f"  ...and {len(items) - PREVIEWS_PER_CHANNEL} more")
        lines.append("")
    base = _base_url()
    lines += [f"Open The Forge: {base}/forge/", "",
              f"To stop these emails, turn them off on your account page: {base}/account",
              "", "Go Lions,", "LMU Baseball"]
    return subject, "\n".join(lines)


def _recipients() -> list[User]:
    exempt = _reverify_exempt()
    muted = {s.user_id for s in ForgeDigestUser.query.filter_by(muted=True).all()}
    users = User.query.filter(User.is_active.is_(True), User.released_at.is_(None),
                              User.email_verified_at.isnot(None)).all()
    return [u for u in users if u.id not in muted and u.email not in exempt and gets_digests(u)]


def _claim(slot: str) -> ForgeDigestRun | None:
    if db.session.get(ForgeDigestRun, slot) is not None:
        return None
    run = ForgeDigestRun(slot=slot)
    db.session.add(run)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    return run


def run_due(now_utc: datetime | None = None) -> int:
    """Send the current slot's digests if they haven't gone out. Returns how
    many emails were sent (0 between slots, when email is off, or already sent)."""
    if not mail_enabled():
        return 0
    now_utc = now_utc or F._now()
    slot = due_slot(now_utc)
    if slot is None:
        return 0
    run = _claim(slot)
    if run is None:
        return 0
    sent = 0
    for user in _recipients():
        state = db.session.get(ForgeDigestUser, user.id)
        posts = unread_for(user, state.last_post_id if state else 0, now_utc)
        if not posts:
            continue
        subject, body = compose(user, posts)
        if not send_mail(user.email, subject, body):
            log.warning("forge digest to %s failed", user.email)
            continue
        if state is None:
            state = ForgeDigestUser(user_id=user.id)
            db.session.add(state)
        state.last_post_id = posts[-1].id
        state.sent_at = now_utc
        sent += 1
        db.session.commit()
    run.sent = sent
    db.session.commit()
    return sent
