"""Pitcher training programs for Built on the Bluff's Day Plan & Calendar tab
(rebuilt 2026-12-11 from Sean's Program Calendar and Workday Checklist mockups).

Each pitcher has their own program: a run of planned days, each with a day type
(a template like "Moderate" or "High") plus that day's sprint/lift work.
Coaches lay down weeks with the A/B pattern (`build_program`), as many as they
like, then change any single day. A template is a checklist of items; the
team's version applies to everyone unless a coach saved a version just for
that pitcher. Built-in defaults (below) are used until a coach edits one.

Each day's log holds the pitcher's arm feel (1-5, asked before throwing) and
which boxes are ticked. A box is keyed by its item's stable id, so editing a
template later doesn't move old ticks onto a different item.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone

from app.extensions import db

KINDS = ("velo", "moderate", "recovery", "off", "special")
KIND_LABELS = {"velo": "High", "moderate": "Moderate", "recovery": "Recovery", "off": "Off",
               "special": "Rehab / special"}
# The mockup's day colors. Velo is the brand crimson.
# 2026-12-22 coaches: yellow = Moderate, green = High, red = Recovery.
# "special" is a Pitching Grid day with no code word (a rehab plan): brand blue.
KIND_COLORS = {"velo": "#3E9B5B", "moderate": "#D9A520", "recovery": "#9A0021", "off": "#8A8A8A",
               "special": "#0076A5"}
ARM_FEEL = (1, 2, 3, 4, 5)
ARM_FEEL_ENDS = ("need a day", "let it eat")
# 2026-12-28 coaches: a 1 or 2 on a Moderate or High day turns that day into a
# low day straight away. Whether a later 3+ should turn it back is still open
# with the coaches, so nothing turns it back yet.
LOW_DAY_SCORES = (1, 2)
LOW_DAY_FROM_KINDS = ("velo", "moderate")
LOW_DAY_TEMPLATE = "Recovery"
ARM_NOTE_MAX = 300
WORK_SECTION = "Sprint & Lift"


def _item(section, title, rx="", note="", boxes=()):
    slug = re.sub(r"[^a-z0-9]+", "-", f"{section}-{title}".lower()).strip("-")
    return {"id": slug[:40], "section": section, "title": title, "rx": rx, "note": note,
            "boxes": list(boxes)}


def _simple(section, titles):
    return [_item(section, t) for t in titles]


_WARMUP = _item("Throw", "Warm-up",
                "Dynamic warm-up · Armored Heat Pre · soft tissue (foam roll, lacrosse ball) · "
                "crossover or J-Bands", "Every throwing day, before anything else")
_POST_THROW = _item("Throw", "Post Throw", "Crossover Symmetry or J Band recovery",
                    "Right after throwing, before sprint or lift")

# Coaches added this to the Low and Mod Day lists for 24 pitchers in the fall;
# those lists became the Recovery and Moderate day types.
_HOLD_RUNNERS = _item("Throw", "Hold runners / looks", "10 reps")

# Moderate is Sean's Workday Checklist mockup item for item (plus holds). The velo and
# recovery days start from the High Day / Low Day lists already on the
# Development Plan tab (splash_report.WORKDAY_CHECKLIST_DEFAULTS).
DEFAULT_TEMPLATES: dict[str, dict] = {
    "Moderate": {"kind": "moderate", "items": [
        _WARMUP,
        _item("Throw", "Feet set plyo: partner decel (32 oz)", "1 × 5 · 80%"),
        _item("Throw", "Feet set plyo drill 1", "4 × Blue, 4 × Red · 80%",
              "One box per ball color", ("Blue", "Red")),
        _item("Throw", "Feet set plyo drill 2", "4 × Blue, 4 × Red · 80%",
              "One box per ball color", ("Blue", "Red")),
        _item("Throw", "Catch play", "20 @ 60-90 ft · 5 @ 120 ft · 5 @ 150 ft · Build up"),
        _item("Throw", "Mound prep: feet moving plyo drills 1, 2, 3", "5 w/ 6 oz + 5 w/ 5 oz each",
              "One box per drill", ("1", "2", "3")),
        _item("Throw", "Mound: Mod day command (optional)", "Workday drills · Moderate"),
        _HOLD_RUNNERS,
        _POST_THROW,
    ]},
    "High": {"kind": "velo", "items": _simple("Throw", [
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre", "Crossover Activation",
        "Feet Set Plyo's", "Catch Play (Desired Distance)", "Feet Moving Plyo's",
        "Velo work (water bag or plyo)", "Crossover Recovery Eccentric", "Gas Station"])},
    # The two velo-specific High days stay pickable for a single day
    # (2026-12-26, Brad: keep the activity options until Sean confirms).
    "WB Velo": {"kind": "velo", "items": _simple("Throw", [
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre", "Crossover Activation",
        "Feet Set Plyo's", "Catch Play (Desired Distance)", "Feet Moving Plyo's",
        "Water bag velo work", "Crossover Recovery Eccentric", "Gas Station"])},
    "Plyo Velo": {"kind": "velo", "items": _simple("Throw", [
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre", "Crossover Activation",
        "Feet Set Plyo's", "Catch Play (Desired Distance)", "Feet Moving Plyo's",
        "Plyo velo work", "Crossover Recovery Eccentric", "Gas Station"])},
    "Recovery": {"kind": "recovery", "items": _simple("Recovery", [
        "Dynamic Warm Up", "Recovery Protocol (Video)", "Armored Heat Pre",
        "Crossover Activation", "Optional 15-20 Throws (Football/Baseball)",
        "Hold Runners/Looks (10 reps)"])},
    "Off": {"kind": "off", "items": []},
    # A Pitching Grid day with no code word, e.g. a rehab throwing plan. The
    # grid cell's text is the plan; there is no built-in checklist.
    "Rehab / special": {"kind": "special", "items": []},
}

LIFT_A = "Lift A · Lower strength-speed"
LIFT_B = "Lift B · Speed / upper / med ball"
LIFT_C = "Lift C · Total-body strength"
SPRINT_PLYO = "Sprint & plyo"
SPRINT_TEST = "Sprint test"

# Mon..Sun for each week type, from the mockup: A weeks have two velo days,
# B weeks one, Sunday always off. Tuesday of an A week is a sprint test every
# fourth week (weeks 1, 5, 9...), sprint & plyo otherwise.
WEEK_PATTERNS: dict[str, list[tuple[str, list[str]]]] = {
    "A": [("Moderate", []), ("High", [SPRINT_PLYO, LIFT_A]), ("Recovery", []),
          ("Moderate", [LIFT_B]), ("High", [SPRINT_PLYO, LIFT_C]), ("Recovery", []),
          ("Off", [])],
    "B": [("Moderate", [SPRINT_PLYO, LIFT_B]), ("Recovery", []), ("High", [SPRINT_PLYO, LIFT_A]),
          ("Recovery", []), ("Moderate", [SPRINT_PLYO, LIFT_C]), ("Recovery", []), ("Off", [])],
}


class ProgramTemplate(db.Model):
    __tablename__ = "program_templates"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(48), nullable=False, index=True)
    player_id = db.Column(db.BigInteger, index=True)
    kind = db.Column(db.String(16), nullable=False)
    items = db.Column(db.Text, nullable=False, default="[]")
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


class ProgramDay(db.Model):
    __tablename__ = "program_days"

    player_id = db.Column(db.BigInteger, primary_key=True, autoincrement=False)
    day = db.Column(db.Date, primary_key=True)
    template = db.Column(db.String(48), nullable=False)
    week_type = db.Column(db.String(1))
    work = db.Column(db.Text)
    note = db.Column(db.Text)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


class ProgramLog(db.Model):
    __tablename__ = "program_logs"

    player_id = db.Column(db.BigInteger, primary_key=True, autoincrement=False)
    day = db.Column(db.Date, primary_key=True)
    arm_feel = db.Column(db.SmallInteger)
    checks = db.Column(db.Text, nullable=False, default="[]")
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)
    # Added 2026-12-28 (ensure_columns): the pitcher's note on their rating,
    # and the day type a low arm-feel rating moved the day off of.
    arm_note = db.Column(db.Text)
    low_from = db.Column(db.String(48))


def ensure_columns(engine=None) -> None:
    """Columns added after program_logs shipped (create_all never alters a
    table that already exists on Lightsail)."""
    from app.extensions import add_missing_columns
    add_missing_columns(engine or db.engine, [
        ("program_logs", "arm_note", "arm_note TEXT"),
        ("program_logs", "low_from", "low_from VARCHAR(48)"),
    ])


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _day(d) -> date:
    return d if isinstance(d, date) else date.fromisoformat(str(d)[:10])


def monday_of(d) -> date:
    d = _day(d)
    return d - timedelta(days=d.weekday())


# ------------------------------- templates ---------------------------------

def _stored(name: str, player_id) -> ProgramTemplate | None:
    q = ProgramTemplate.query.filter_by(name=name)
    q = q.filter(ProgramTemplate.player_id.is_(None)) if player_id is None \
        else q.filter_by(player_id=int(player_id))
    return q.first()


def template_names(player_id=None) -> list[str]:
    names = list(DEFAULT_TEMPLATES)
    q = ProgramTemplate.query.filter(ProgramTemplate.player_id.is_(None))
    if player_id is not None:
        q = ProgramTemplate.query.filter((ProgramTemplate.player_id.is_(None))
                                         | (ProgramTemplate.player_id == int(player_id)))
    for row in q.order_by(ProgramTemplate.name).all():
        if row.name not in names:
            names.append(row.name)
    return names


def get_template(name: str, player_id=None, *, scope: str = "auto") -> dict:
    """A day type's checklist. scope "auto" = the pitcher's own version if a
    coach saved one, else the team's, else the built-in default; "team" skips
    the pitcher's version; "player" is only the pitcher's (None if absent)."""
    row = None
    if scope in ("auto", "player") and player_id is not None:
        row = _stored(name, player_id)
        if row is None and scope == "player":
            return None
    if row is None:
        row = _stored(name, None)
    if row is not None:
        return {"name": name, "kind": row.kind, "items": json.loads(row.items or "[]"),
                "custom_for_player": row.player_id is not None}
    default = DEFAULT_TEMPLATES.get(name) or {"kind": "moderate", "items": []}
    return {"name": name, "kind": default["kind"],
            "items": [dict(i) for i in default["items"]], "custom_for_player": False}


def _clean_items(items) -> list[dict]:
    out, seen = [], set()
    for raw in items or []:
        title = " ".join(str(raw.get("title") or "").split())[:120]
        if not title:
            continue
        iid = str(raw.get("id") or "").strip()[:40] or uuid.uuid4().hex[:10]
        while iid in seen:
            iid = uuid.uuid4().hex[:10]
        seen.add(iid)
        boxes = raw.get("boxes") or []
        if isinstance(boxes, str):
            boxes = boxes.split(",")
        boxes = list(dict.fromkeys(b.strip()[:20] for b in boxes if b and b.strip()))[:8]
        out.append({"id": iid, "section": (str(raw.get("section") or "").strip() or "Throw")[:40],
                    "title": title, "rx": str(raw.get("rx") or "").strip()[:200],
                    "note": str(raw.get("note") or "").strip()[:200], "boxes": boxes})
    return out


def save_template(name: str, kind: str, items, player_id=None, updated_by=None) -> dict:
    name = " ".join(str(name or "").split())[:48]
    if not name:
        raise ValueError("A day type needs a name.")
    if kind not in KINDS:
        raise ValueError(f"Unknown day kind {kind!r}.")
    row = _stored(name, player_id)
    if row is None:
        row = ProgramTemplate(name=name, player_id=None if player_id is None else int(player_id))
        db.session.add(row)
    row.kind, row.items = kind, json.dumps(_clean_items(items))
    row.updated_at, row.updated_by = _now(), updated_by
    db.session.commit()
    return get_template(name, player_id, scope="player" if player_id is not None else "team")


def remove_player_template(name: str, player_id) -> None:
    """Drop a pitcher's own version so they follow the team's again."""
    row = _stored(name, player_id)
    if row is not None:
        db.session.delete(row)
        db.session.commit()


# -------------------------------- schedule ---------------------------------

def build_program(player_id, start, weeks: int, first_week: str = "A", updated_by=None) -> int:
    """Lay down `weeks` weeks of the A/B pattern from the Monday of `start`,
    alternating A and B. Replaces whatever was planned on those days (the
    ticks and arm-feel scores logged on them stay). Returns days written."""
    weeks = max(1, min(int(weeks), 52))
    first_week = "B" if first_week == "B" else "A"
    monday = monday_of(start)
    existing = program_start(player_id)
    first_monday = min(monday_of(existing), monday) if existing else monday
    written = 0
    for w in range(weeks):
        week_type = first_week if w % 2 == 0 else ("B" if first_week == "A" else "A")
        week_no = (monday - first_monday).days // 7 + w + 1
        for offset, (template, work) in enumerate(WEEK_PATTERNS[week_type]):
            if SPRINT_PLYO in work and week_type == "A" and offset == 1 and week_no % 4 == 1:
                work = [SPRINT_TEST if x == SPRINT_PLYO else x for x in work]
            day = monday + timedelta(days=7 * w + offset)
            _put_day(player_id, day, template, week_type, work, None, updated_by)
            written += 1
    db.session.commit()
    return written


def _put_day(player_id, day, template, week_type, work, note, updated_by) -> ProgramDay:
    row = db.session.get(ProgramDay, (int(player_id), _day(day)))
    if row is None:
        row = ProgramDay(player_id=int(player_id), day=_day(day))
        db.session.add(row)
    row.template, row.week_type = template, week_type
    row.work = "\n".join(w.strip() for w in work or [] if w and w.strip()) or None
    row.note = (note or "").strip() or None
    row.updated_at, row.updated_by = _now(), updated_by
    return row


def save_day(player_id, day, template, work_lines, note=None, updated_by=None) -> None:
    existing = db.session.get(ProgramDay, (int(player_id), _day(day)))
    week_type = existing.week_type if existing else None
    if isinstance(work_lines, str):
        work_lines = work_lines.splitlines()
    _put_day(player_id, day, template, week_type, work_lines, note, updated_by)
    db.session.commit()


def clear_day(player_id, day) -> None:
    row = db.session.get(ProgramDay, (int(player_id), _day(day)))
    if row is not None:
        db.session.delete(row)
        db.session.commit()


def program_start(player_id) -> date | None:
    return db.session.query(db.func.min(ProgramDay.day)).filter(
        ProgramDay.player_id == int(player_id)).scalar()


def program_end(player_id) -> date | None:
    return db.session.query(db.func.max(ProgramDay.day)).filter(
        ProgramDay.player_id == int(player_id)).scalar()


def _day_dict(row: ProgramDay, low_from: str | None = None) -> dict:
    """A planned day. A day a low arm-feel rating moved shows as the low day,
    with the day type it was planned as in `low_from`."""
    return {"date": row.day.isoformat(),
            "template": LOW_DAY_TEMPLATE if low_from else row.template,
            "planned": row.template, "low_from": low_from or None,
            "week_type": row.week_type, "work": (row.work or "").splitlines(),
            "note": row.note or ""}


def _lowered(player_id, first, last) -> dict[str, str]:
    rows = ProgramLog.query.filter(ProgramLog.player_id == int(player_id),
                                   ProgramLog.day >= _day(first), ProgramLog.day <= _day(last),
                                   ProgramLog.low_from.isnot(None)).all()
    return {r.day.isoformat(): r.low_from for r in rows}


def _low_from(row: ProgramDay, lowered: dict[str, str]) -> str | None:
    """The day still reads as the low day only while it is planned as a
    Moderate or High day: a coach re-planning it Off (or as a low day) wins."""
    was = lowered.get(row.day.isoformat())
    if not was or get_template(row.template, row.player_id)["kind"] not in LOW_DAY_FROM_KINDS:
        return None
    return row.template


def read_days(player_id, first, last) -> dict[str, dict]:
    rows = ProgramDay.query.filter(ProgramDay.player_id == int(player_id),
                                   ProgramDay.day >= _day(first),
                                   ProgramDay.day <= _day(last)).all()
    low = _lowered(player_id, first, last) if rows else {}
    return {r.day.isoformat(): _day_dict(r, _low_from(r, low)) for r in rows}


def week_number(player_id, day) -> int | None:
    start = program_start(player_id)
    if start is None:
        return None
    return (monday_of(day) - monday_of(start)).days // 7 + 1


# ------------------------------- checklists --------------------------------

def _work_item(line: str) -> dict:
    slug = re.sub(r"[^a-z0-9]+", "-", line.lower()).strip("-")[:30]
    return {"id": f"work-{slug}", "section": WORK_SECTION, "title": line.strip(),
            "rx": "", "note": "", "boxes": []}


def checklist(player_id, day) -> dict | None:
    """The day's plan and its boxes, grouped by section, or None if nothing
    is planned that day. Work lines become boxes under "Sprint & Lift"."""
    row = db.session.get(ProgramDay, (int(player_id), _day(day)))
    if row is None:
        return None
    plan = _day_dict(row, _low_from(row, _lowered(player_id, day, day)))
    tpl = get_template(plan["template"], player_id)
    items = list(tpl["items"]) + [_work_item(w) for w in (row.work or "").splitlines()
                                  if w.strip()]
    sections: dict[str, list] = {}
    for it in items:
        sections.setdefault(it["section"], []).append({**it, "keys": box_keys(it)})
    return {**plan, "kind": tpl["kind"], "sections": sections,
            "total": sum(len(box_keys(it)) for it in items)}


def box_keys(item: dict) -> list[str]:
    return [f"{item['id']}:{b}" for b in item["boxes"]] or [item["id"]]


def read_log(player_id, day) -> dict:
    row = db.session.get(ProgramLog, (int(player_id), _day(day)))
    return {"arm_feel": row.arm_feel if row else None,
            "arm_note": (row.arm_note or "") if row else "",
            "low_from": row.low_from if row else None,
            "checks": set(json.loads(row.checks or "[]")) if row else set()}


def _log_row(player_id, day) -> ProgramLog:
    row = db.session.get(ProgramLog, (int(player_id), _day(day)))
    if row is None:
        row = ProgramLog(player_id=int(player_id), day=_day(day), checks="[]")
        db.session.add(row)
    return row


def toggle_box(player_id, day, key: str, updated_by=None) -> bool:
    """Tick or untick one box. Returns whether it's ticked now."""
    row = _log_row(player_id, day)
    checks = set(json.loads(row.checks or "[]"))
    now_on = key not in checks
    (checks.add if now_on else checks.discard)(key)
    row.checks = json.dumps(sorted(checks))
    row.updated_at, row.updated_by = _now(), updated_by
    db.session.commit()
    return now_on


def set_arm_feel(player_id, day, score, updated_by=None) -> str | None:
    """Rate (or, tapping the same score again, un-rate) a day's arm feel.
    A 1 or 2 on a Moderate or High day moves that day to a low day; returns
    the day type it moved off of when that just happened."""
    score = int(score)
    if score not in ARM_FEEL:
        raise ValueError("Arm feel is 1 to 5.")
    row = _log_row(player_id, day)
    row.arm_feel = None if row.arm_feel == score else score
    lowered = None
    if row.arm_feel in LOW_DAY_SCORES and not row.low_from:
        planned = db.session.get(ProgramDay, (int(player_id), _day(day)))
        if planned is not None and get_template(planned.template, player_id)["kind"] \
                in LOW_DAY_FROM_KINDS:
            row.low_from = lowered = planned.template
    row.updated_at, row.updated_by = _now(), updated_by
    db.session.commit()
    return lowered


def set_arm_note(player_id, day, note, updated_by=None) -> str:
    """The pitcher's optional note on a day's rating ("" clears it)."""
    text = " ".join(str(note or "").split())[:ARM_NOTE_MAX]
    row = _log_row(player_id, day)
    row.arm_note = text or None
    row.updated_at, row.updated_by = _now(), updated_by
    db.session.commit()
    return text


def progress(player_id, first, last) -> dict[str, tuple[int, int]]:
    """(ticked, total) for every planned day in [first, last]."""
    out = {}
    logs = {r.day.isoformat(): set(json.loads(r.checks or "[]")) for r in ProgramLog.query.filter(
        ProgramLog.player_id == int(player_id), ProgramLog.day >= _day(first),
        ProgramLog.day <= _day(last)).all()}
    cache: dict[str, dict] = {}
    for iso, d in read_days(player_id, first, last).items():
        tpl = cache.setdefault(d["template"], get_template(d["template"], player_id))
        items = tpl["items"] + [_work_item(w) for w in d["work"] if w.strip()]
        keys = [k for it in items for k in box_keys(it)]
        done = logs.get(iso, set())
        out[iso] = (sum(1 for k in keys if k in done), len(keys))
    return out


def arm_notes(player_id, first, last) -> dict[str, str]:
    """{iso date: note} for the rated days in [first, last] that have one."""
    rows = ProgramLog.query.filter(ProgramLog.player_id == int(player_id),
                                   ProgramLog.day >= _day(first), ProgramLog.day <= _day(last),
                                   ProgramLog.arm_note.isnot(None)).all()
    return {r.day.isoformat(): r.arm_note for r in rows if r.arm_note}


def arm_feel_log(player_id, first, last) -> dict[str, int]:
    """{iso date: score} for one pitcher in [first, last]."""
    rows = ProgramLog.query.filter(ProgramLog.player_id == int(player_id),
                                   ProgramLog.day >= _day(first), ProgramLog.day <= _day(last),
                                   ProgramLog.arm_feel.isnot(None)).all()
    return {r.day.isoformat(): r.arm_feel for r in rows}


def arm_feel_between(first, last) -> list[dict]:
    """Every arm-feel score logged in [first, last], oldest first."""
    rows = ProgramLog.query.filter(ProgramLog.day >= _day(first), ProgramLog.day <= _day(last),
                                   ProgramLog.arm_feel.isnot(None)).order_by(
        ProgramLog.day).all()
    return [{"player_id": r.player_id, "date": r.day.isoformat(), "arm_feel": r.arm_feel}
            for r in rows]
