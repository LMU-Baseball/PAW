"""The Pitching Grid (Sean's staff throwing calendar, added 2026-12-28): one
row per pitcher, one column per day, each cell the day's throwing workload as
typed by a coach ("High 2-32", "Mod", "OFF"...). Everyone signed in can see it;
only coaches edit it.

The page itself is Sean's own source (app/pitching_grid/source/index.html),
served nearly unchanged; this module is its storage plus the link into Built
on the Bluff: a pitcher's grid entries become their Week Plan days
(`sync_week_plan`), so the grid is where coaches program the week.

`level`, `compute` and `rx` repeat the page's own JavaScript rules (code word
-> intensity, throwing schedule -> conditioning) so the Week Plan shows the
same thing the grid does. They must change together with the page;
tests/test_pitching_grid.py runs the page's JavaScript against these when
Node is installed.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from app.extensions import db

GROUPS = ("Group 1", "Group 2", "Group 3", "Rehab")
KW = (("PT", "OFF"), ("Low", "LOW"), ("No Throw", "LOW"), ("Rest", "LOW"), ("Mod", "MOD"),
      ("High", "HIGH"), ("Pen", "HIGH"), ("Game", "HIGH"), ("Live", "HIGH"),
      ("Long Toss", "HIGH"), ("OFF", "OFF"), ("Sick", "OFF"), ("MRI", "OFF"), ("Surg", "OFF"),
      ("Doc", "OFF"), ("Travel", "OFF"), ("Skip", "OFF"), ("Avail", "AVAIL"))
START, END = date(2026, 9, 1), date(2027, 6, 30)
PH = {"FALL": {"spd": "4×30 ft start + 3×60 ft fly", "tmp": 8},
      "WINTER": {"spd": "6×45 ft start + 4×60 ft fly", "tmp": 10},
      "SEASON": {"spd": "3×30 ft start + 2×60 ft fly", "tmp": 6}}
# Keyed by JavaScript's getDay(): Sunday 0 ... Saturday 6.
LIFT = {1: "Heavy", 3: "Strength", 4: "Primer", 5: "Primer (opt)", 6: "Primer (opt)"}
_NO_THROW = re.compile(r"no\s*throw", re.I)

# Grid intensity -> Built on the Bluff day type. LOW is the grid's red "low
# day", which the Week Plan calls Recovery; AVAIL (game day, ready to pitch)
# is green like HIGH on the grid. N/A is any text without a code word, e.g. a
# rehab plan: the day shows with the coach's text and no checklist.
TEMPLATE_FOR_LEVEL = {"HIGH": "High", "AVAIL": "High", "MOD": "Moderate", "LOW": "Recovery",
                      "OFF": "Off", "N/A": "Rehab / special"}
# ProgramDay.week_type marks the days this grid wrote, so clearing a cell
# removes only those and never a day planned some other way.
GRID_WEEK_TYPE = "G"


class GridPitcher(db.Model):
    """A row's group, order and visibility. Pitchers on the season roster
    show without a row here; one is added when a coach changes something."""
    __tablename__ = "pitching_grid_pitchers"

    id = db.Column(db.String(64), primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    grp = db.Column(db.String(40))
    sort_order = db.Column(db.BigInteger)
    hidden = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


class GridThrow(db.Model):
    __tablename__ = "pitching_grid_throws"

    pitcher = db.Column(db.String(64), primary_key=True)
    day = db.Column(db.Date, primary_key=True)
    text = db.Column(db.String(200), nullable=False)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


class GridEvent(db.Model):
    """The opponent / event line above each day."""
    __tablename__ = "pitching_grid_events"

    day = db.Column(db.Date, primary_key=True)
    text = db.Column(db.String(200), nullable=False)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _clean(text) -> str:
    return " ".join(str(text or "").split())[:200]


# ------------------------------ grid rules ---------------------------------

def level(text) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    found, low = "N/A", t.lower()
    for word, lvl in KW:
        if word.lower() in low:
            found = lvl
    return found


def pitches(text) -> int:
    t = text or ""
    i = t.find("-")
    if i < 0:
        return 0
    s = t[i + 1:i + 4].strip()
    return int(s) if re.fullmatch(r"[0-9]+", s) else 0


def phase(d: date) -> str:
    m = d.month
    if 9 <= m <= 11:
        return "FALL"
    if m == 12 or (m == 1 and d.day <= 10):
        return "WINTER"
    return "SEASON"


def _js_day(d: date) -> int:
    return (d.weekday() + 1) % 7


def lift_of(d: date) -> str:
    return LIFT.get(_js_day(d), "") if phase(d) == "SEASON" and d.month != 6 else ""


def compute(throws: dict[str, str]) -> dict[str, str]:
    """{iso day: conditioning code} for every day of the season, from one
    pitcher's {iso day: workload}. Empty days get ""."""
    out: dict[str, str] = {}

    def at(d: date) -> str:
        return throws.get(d.isoformat(), "") or ""

    def cnt(d: date, n: int) -> int:
        return sum(1 for i in range(1, n + 1)
                   if out.get((d - timedelta(days=i)).isoformat()) == "SPEED")

    x = START
    while x <= END:
        k, t = x.isoformat(), at(x)
        if not t.strip():
            out[k] = ""
            x += timedelta(days=1)
            continue
        y, tm = at(x - timedelta(days=1)), at(x + timedelta(days=1))
        lt, ly, lp, pp, pt = level(t), level(tm), level(y), pitches(y), pitches(t)

        if lt == "OFF" or _NO_THROW.search(t):
            r = "OFF"
        elif lt == "AVAIL":
            r = "AVAILABLE"
        elif lt == "HIGH":
            r = "FLUSH LONG" if pt >= 45 else "FLUSH"
        elif lt == "N/A":
            r = "N/A"
        elif lp == "HIGH" and not (0 < pp <= 30):
            r = "RECOVERY LONG" if pp >= 45 else "RECOVERY"
        else:
            s6 = cnt(x, 6)
            allowed = not (phase(x) == "SEASON" and _js_day(x) in (0, 2, 3))
            if ly in ("HIGH", "AVAIL"):
                base = "PRIMER"
            elif allowed and cnt(x, 2) == 0 and s6 < 2:
                base = "SPEED"
            else:
                base = "TEMPO (opt)"
            r = base + ("+MIN" if base != "SPEED" and s6 == 0 else "")
        out[k] = r
        x += timedelta(days=1)
    return out


def rx(code: str, d: date) -> str:
    p = PH[phase(d)]
    return {
        "SPEED": f"SPEED: {p['spd']} @100%",
        "PRIMER": "PRIMER: 3×30 ft start @85% + 2×30 ft fly @95%",
        "PRIMER+MIN": "PRIMER: 3×30 ft start @85% + 2×30 ft fly @100%",
        "TEMPO (opt)": f"TEMPO (opt): {p['tmp']}×300 ft @65% or bike",
        "TEMPO (opt)+MIN": f"TEMPO (opt): 2×30 ft fly @100%, then {p['tmp']}×300 ft @65%",
        "FLUSH": "FLUSH: bike 10 min easy after throwing",
        "FLUSH LONG": "FLUSH: bike 15 min easy after throwing",
        "RECOVERY": "RECOVERY: bike 10 min easy, no running",
        "RECOVERY LONG": "RECOVERY: bike 15 min easy, no running",
        "OFF": "OFF: no conditioning today",
        "N/A": "N/A: rehab or special program, ask your coach",
        "AVAILABLE": "AVAILABLE: ready to pitch in today's game. No conditioning. If you pitch, "
                     "do the Flush bike after (10 min, 15 if 45+ pitches).",
    }.get(code, "")


# ------------------------------- the staff ---------------------------------

def player_id_of(pitcher: str) -> int | None:
    """The PAW pitcher id behind a grid row, or None for a row a coach added
    by name only (it shows on the grid but has no Week Plan)."""
    return int(pitcher) if re.fullmatch(r"-?[0-9]{1,19}", str(pitcher or "")) else None


def _roster(season=None) -> list[dict]:
    from app.data import pitching_caps
    try:
        df = pitching_caps.lmu_pitchers(season)
    except Exception:  # noqa: BLE001 -- the warehouse being down must not blank the grid
        return []
    rows = [(str(int(r.PitcherId)), str(r.Pitcher)) for r in df.itertuples()]
    return [{"id": pid, "name": grid_name(full, [f for _, f in rows])} for pid, full in rows]


def grid_name(full: str, everyone: list[str]) -> str:
    """Sean's grid lists pitchers by last name; "Last, First" from the roster
    keeps the first initial only when two pitchers share a last name."""
    last, _, first = full.partition(",")
    last, first = last.strip(), first.strip()
    twins = sum(1 for f in everyone if f.partition(",")[0].strip() == last)
    return f"{last} {first[:1]}." if twins > 1 and first else last


def pitchers(season=None) -> list[dict]:
    """Every row: the season's pitchers, with a coach's changes, plus rows
    coaches added by name."""
    saved = {r.id: r for r in GridPitcher.query.all()}
    out = []
    for p in _roster(season):
        row = saved.pop(p["id"], None)
        out.append(_pitcher_dict(p["id"], p["name"], row))
    out += [_pitcher_dict(r.id, r.name, r) for r in saved.values()]
    return out


def _pitcher_dict(pid: str, name: str, row: GridPitcher | None) -> dict:
    return {"id": pid, "name": (row.name if row else name), "group": row.grp if row else None,
            "order": (row.sort_order if row and row.sort_order is not None else 0),
            "hidden": bool(row.hidden) if row else False}


def save_pitcher(pid: str, fields: dict, updated_by=None) -> dict:
    pid = str(pid or "").strip()[:64]
    if not pid:
        raise ValueError("A pitcher needs an id.")
    row = db.session.get(GridPitcher, pid)
    if row is None:
        roster = {p["id"]: p["name"] for p in _roster()}
        name = _clean(fields.get("name")) or roster.get(pid)
        if not name:
            raise ValueError("A new pitcher needs a name.")
        row = GridPitcher(id=pid, name=name[:120], hidden=False)
        db.session.add(row)
    if "name" in fields and _clean(fields["name"]):
        row.name = _clean(fields["name"])[:120]
    if "group" in fields:
        row.grp = fields["group"] if fields["group"] in GROUPS else None
    if "order" in fields:
        try:
            row.sort_order = int(fields["order"])
        except (TypeError, ValueError):
            pass
    if "hidden" in fields:
        row.hidden = bool(fields["hidden"])
    row.updated_at, row.updated_by = _now(), updated_by
    db.session.commit()
    return _pitcher_dict(row.id, row.name, row)


# ------------------------------- the cells ---------------------------------

def _iso_day(value) -> date:
    d = date.fromisoformat(str(value)[:10])
    if not START <= d <= END:
        raise ValueError(f"{d} is outside the grid's season.")
    return d


def throws(pitcher=None) -> dict[str, dict[str, str]]:
    q = GridThrow.query
    if pitcher is not None:
        q = q.filter_by(pitcher=str(pitcher))
    out: dict[str, dict[str, str]] = {}
    for r in q.all():
        out.setdefault(r.pitcher, {})[r.day.isoformat()] = r.text
    return out


def save_throws(pitcher: str, cells: dict, updated_by=None) -> None:
    """Write some of one pitcher's days ({iso: text}, "" clears one), then
    rebuild their Week Plan from the grid."""
    pitcher = str(pitcher or "").strip()[:64]
    if not pitcher:
        raise ValueError("Which pitcher?")
    for iso, text in (cells or {}).items():
        d, text = _iso_day(iso), _clean(text)
        row = db.session.get(GridThrow, (pitcher, d))
        if not text:
            if row is not None:
                db.session.delete(row)
            continue
        if row is None:
            row = GridThrow(pitcher=pitcher, day=d)
            db.session.add(row)
        row.text, row.updated_at, row.updated_by = text, _now(), updated_by
    db.session.commit()
    sync_week_plan(pitcher, updated_by=updated_by)


def events() -> dict[str, str]:
    return {r.day.isoformat(): r.text for r in GridEvent.query.all()}


def save_events(cells: dict, updated_by=None) -> None:
    for iso, text in (cells or {}).items():
        d, text = _iso_day(iso), _clean(text)
        row = db.session.get(GridEvent, d)
        if not text:
            if row is not None:
                db.session.delete(row)
            continue
        if row is None:
            row = GridEvent(day=d)
            db.session.add(row)
        row.text, row.updated_at, row.updated_by = text, _now(), updated_by
    db.session.commit()


# --------------------------- into the Week Plan ----------------------------

def week_plan_day(text: str, code: str, d: date) -> tuple[str, list[str]]:
    """(Built on the Bluff day type, its Sprint & Lift lines) for one cell."""
    work = [rx(code, d)] if code and code not in ("OFF", "N/A") else []
    if lift_of(d):
        work.append(f"Lift: {lift_of(d)}")
    return TEMPLATE_FOR_LEVEL.get(level(text), "Rehab / special"), work


def sync_week_plan(pitcher: str, updated_by=None) -> int:
    """Make the pitcher's Week Plan match their grid row: every filled cell
    becomes that day's plan (day type, conditioning, lift; the cell's text
    as the day's note), and a cleared cell removes the day the grid had
    written. Ticked boxes and arm feel stay. Returns days changed."""
    from app.data.pitching_program import ProgramDay, _put_day

    player_id = player_id_of(pitcher)
    if player_id is None:
        return 0
    cells = throws(pitcher).get(str(pitcher), {})
    codes = compute(cells)
    existing = {r.day.isoformat(): r for r in ProgramDay.query.filter(
        ProgramDay.player_id == player_id, ProgramDay.day >= START, ProgramDay.day <= END).all()}
    changed = 0
    for iso, text in cells.items():
        d = date.fromisoformat(iso)
        template, work = week_plan_day(text, codes.get(iso, ""), d)
        row = existing.get(iso)
        if (row is not None and row.week_type == GRID_WEEK_TYPE and row.template == template
                and (row.work or "") == "\n".join(work) and (row.note or "") == text):
            continue
        _put_day(player_id, d, template, GRID_WEEK_TYPE, work, text, updated_by)
        changed += 1
    for iso, row in existing.items():
        if row.week_type == GRID_WEEK_TYPE and iso not in cells:
            db.session.delete(row)
            changed += 1
    db.session.commit()
    return changed


def state(*, can_write: bool) -> dict:
    """Everything the grid page draws."""
    return {"pitchers": pitchers(), "throws": throws(), "events": events(),
            "can_write": bool(can_write)}
