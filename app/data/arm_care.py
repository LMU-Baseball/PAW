"""Lions Arm Care (Robbie's rehab tracker, added to PAW 2026-12-28): the
rehab group's throwing plans, their arm check-ins before and after throwing,
and a coach-kept rehab profile per pitcher.

The pitchers are the Pitching Grid's "Rehab" group, and their throwing plan
is their grid row, so coaches program rehab throwing in one place and it also
lands in Built on the Bluff's Week Plan. Robbie's app had both the roster and
the schedule typed into its code; here neither is, so the code holds no
athlete or injury details.

Health details stay narrow: a coach sees every rehab pitcher; a pitcher sees
only himself, and nobody else signed in sees the page at all.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.data import pitching_grid as G
from app.extensions import db

REHAB_GROUP = "Rehab"
PHASES = ("pre", "post")
STATUSES = ("program", "injured")
PROCEDURES = ("", "Non-surgical", "Minor surgery", "Major surgery")
PROFILE_FIELDS = ("status", "injury", "procedure", "surgeryDate", "trainer", "notes")
NOTE_MAX = 1000
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")


class ArmCheckin(db.Model):
    """One arm score (1-5) before or after a day's throwing. A coach's Remove
    hides it (deleted_at) rather than erasing what a pitcher reported."""
    __tablename__ = "arm_care_checkins"

    id = db.Column(db.Integer, primary_key=True)
    pitcher = db.Column(db.String(64), nullable=False, index=True)
    day = db.Column(db.Date, nullable=False)
    phase = db.Column(db.String(8), nullable=False)
    score = db.Column(db.Integer, nullable=False)
    completed = db.Column(db.Boolean)
    notes = db.Column(db.Text, nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False)
    created_by = db.Column(db.Integer)
    deleted_at = db.Column(db.DateTime)
    deleted_by = db.Column(db.Integer)


class ArmProfile(db.Model):
    __tablename__ = "arm_care_profiles"

    pitcher = db.Column(db.String(64), primary_key=True)
    status = db.Column(db.String(16))
    injury = db.Column(db.Text)
    procedure = db.Column(db.String(40))
    surgery_date = db.Column(db.String(10))
    trainer = db.Column(db.String(200))
    notes = db.Column(db.Text)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


class Invalid(ValueError):
    """A check-in or profile a person needs to fix; the message is for them."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ------------------------------ who is in rehab -----------------------------

def rehab_pitchers() -> list[dict]:
    """The grid rows in the Rehab group, by name."""
    rows = [p for p in G.pitchers() if p.get("group") == REHAB_GROUP and not p.get("hidden")]
    return sorted(rows, key=lambda p: p["name"].lower())


def visible_pitchers(user) -> list[dict]:
    """Every rehab pitcher for a coach; a pitcher only himself."""
    rows = rehab_pitchers()
    if getattr(user, "is_coach", False):
        return rows
    me = getattr(user, "trackman_id", None)
    return [p for p in rows if me is not None and p["id"] == str(me)]


def _roster_names() -> dict[str, str]:
    """{grid id: "First Last"} from the season roster the grid itself uses."""
    from app.data import pitching_caps
    try:
        df = pitching_caps.lmu_pitchers()
    except Exception:  # noqa: BLE001 -- a warehouse hiccup must not blank the page
        return {}
    out = {}
    for r in df.itertuples():
        last, _, first = str(r.Pitcher).partition(",")
        out[str(int(r.PitcherId))] = f"{first.strip()} {last.strip()}".strip()
    return out


def _photo(p: dict, full: str) -> str:
    try:
        from app.data import roster_media
        return roster_media.player_info(G.player_id_of(p["id"]), full)["photo_url"]
    except Exception:  # noqa: BLE001 -- a missing headshot shows the initial instead
        return ""


# ------------------------------- the schedule -------------------------------

def _tab(d: date) -> str:
    return f"{MONTHS[d.month - 1]} ({1 if d.day <= 15 else 2})"


def _season_tabs() -> list[str]:
    out, d = [], G.START
    while d <= G.END:
        if _tab(d) not in out:
            out.append(_tab(d))
        d += timedelta(days=1)
    return out


def schedule(rows: list[dict]) -> dict:
    """The shape Robbie's page reads (window.GRID): every season day for
    each pitcher, with his grid workload and its conditioning."""
    all_throws = G.throws()
    tabs = _season_tabs()
    names = _roster_names()
    players = {}
    for p in rows:
        mine = all_throws.get(p["id"], {})
        codes = G.compute(mine)
        days, d = [], G.START
        while d <= G.END:
            k = d.isoformat()
            code = codes.get(k, "")
            days.append({"date": k, "tab": _tab(d), "throw": mine.get(k) or None,
                         "code": code or None, "sprint": G.rx(code, d) if code else None})
            d += timedelta(days=1)
        full = names.get(p["id"]) or p["name"]
        players[p["id"]] = {"name": p["name"], "full": full, "last": p["name"],
                            "photo": _photo(p, full), "tabs": tabs, "days": days}
    return {"tabs": tabs, "order": [p["id"] for p in rows], "players": players}


# -------------------------------- check-ins ---------------------------------

def _day(value) -> date:
    try:
        d = date.fromisoformat(str(value))
    except ValueError:
        raise Invalid("That day could not be read.") from None
    if not (G.START <= d <= G.END):
        raise Invalid("That day is outside this season.")
    return d


def save_checkin(pitcher: str, day, phase: str, score, completed=None, notes="",
                 by=None) -> ArmCheckin:
    """One score per pitcher, day and phase: sending it again replaces it."""
    if phase not in PHASES:
        raise Invalid("Pick pre-throw or post-throw.")
    try:
        score = int(score)
    except (TypeError, ValueError):
        score = 0
    if not 1 <= score <= 5:
        raise Invalid("Pick an arm score from 1 to 5.")
    d = _day(day)
    row = (ArmCheckin.query.filter_by(pitcher=pitcher, day=d, phase=phase)
           .filter(ArmCheckin.deleted_at.is_(None)).first())
    if row is None:
        row = ArmCheckin(pitcher=pitcher, day=d, phase=phase)
        db.session.add(row)
    row.score = score
    row.completed = None if phase == "pre" or completed is None else bool(completed)
    row.notes = str(notes or "").strip()[:NOTE_MAX]
    row.created_at, row.created_by = _now(), by
    db.session.commit()
    return row


def _live(pitchers):
    return (ArmCheckin.query.filter(ArmCheckin.pitcher.in_(list(pitchers)))
            .filter(ArmCheckin.deleted_at.is_(None)))


def status(pitchers) -> dict:
    """{pitcher: {day: [phases]}}: which check-ins exist, no scores."""
    out: dict = {}
    for c in _live(pitchers).all():
        out.setdefault(c.pitcher, {}).setdefault(c.day.isoformat(), []).append(c.phase)
    return out


def checkins(pitchers) -> list[dict]:
    rows = _live(pitchers).order_by(ArmCheckin.day, ArmCheckin.phase.desc()).all()
    return [{"id": c.id, "player": c.pitcher, "date": c.day.isoformat(), "phase": c.phase,
             "score": c.score, "completed": None if c.completed is None else int(c.completed),
             "notes": c.notes or "", "created_at": c.created_at.timestamp()} for c in rows]


def remove_checkin(cid: int, pitchers, by=None) -> bool:
    row = _live(pitchers).filter(ArmCheckin.id == cid).first()
    if row is None:
        return False
    row.deleted_at, row.deleted_by = _now(), by
    db.session.commit()
    return True


# --------------------------------- profiles ---------------------------------

def _profile_dict(r: ArmProfile) -> dict:
    return {"status": r.status or "", "injury": r.injury or "", "procedure": r.procedure or "",
            "surgeryDate": r.surgery_date or "", "trainer": r.trainer or "",
            "notes": r.notes or ""}


def profiles(pitchers) -> dict:
    return {r.pitcher: _profile_dict(r)
            for r in ArmProfile.query.filter(ArmProfile.pitcher.in_(list(pitchers))).all()}


def save_profile(pitcher: str, data: dict, by=None) -> dict:
    clean = {k: str(data.get(k) or "").strip()[:NOTE_MAX] for k in PROFILE_FIELDS}
    if clean["status"] not in STATUSES:
        clean["status"] = ""
    if clean["procedure"] not in PROCEDURES:
        clean["procedure"] = ""
    if clean["surgeryDate"]:
        try:
            date.fromisoformat(clean["surgeryDate"])
        except ValueError:
            raise Invalid("The surgery / clearance date could not be read.") from None
    row = db.session.get(ArmProfile, pitcher) or ArmProfile(pitcher=pitcher)
    row.status, row.injury, row.procedure = clean["status"], clean["injury"], clean["procedure"]
    row.surgery_date, row.trainer, row.notes = (clean["surgeryDate"], clean["trainer"],
                                                clean["notes"])
    row.updated_at, row.updated_by = _now(), by
    db.session.add(row)
    db.session.commit()
    return _profile_dict(row)


def in_rehab(user) -> bool:
    """Whether the pitching page shows this person the Lions Arm Care card."""
    try:
        return bool(visible_pitchers(user))
    except Exception:  # noqa: BLE001 -- the hub must render even if the grid is down
        return False
