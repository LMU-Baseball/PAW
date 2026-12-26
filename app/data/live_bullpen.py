"""Live Bullpen storage: coach-entered, pitch-by-pitch bullpens thrown on the
game mound with a hitter in the box (2026-12-10 coaches' meeting).

One pen = (player_id, pen_date). It has up to N_SETS sets, and each set has
a script type plus an optional Built on the Bluff script number. Its rows are
typed in by a coach: pitch type, velo, ball/strike, swing.

Two tables, both new. They are created with `CREATE TABLE IF NOT EXISTS` and
`ensure_tables()` runs once per process. Saving a pen replaces that pen's
rows (delete, then insert, in one transaction), the same way the Gas Station
list is saved: a row the coach removed in the table is meant to be gone. The
SQL is kept portable (no ON DUPLICATE KEY, no AUTO_INCREMENT) so the tests
can run against a throwaway SQLite file instead of the shared database.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import text

from app.data import seasons
from app.data import splash_report as SR
from app.db import get_engine

SETS_TABLE = "live_bullpen_sets"
PITCHES_TABLE = "live_bullpen_pitches"

N_SETS = 2
DEFAULT_ROWS = 16
MAX_ROWS = 60

PITCH_TYPES: tuple[str, ...] = ("Fastball", "Sinker", "Cutter", "Curveball", "Slider",
                                "Sweeper", "Changeup", "Splitter", "Knuckleball")
FASTBALLS = frozenset({"Fastball", "Sinker"})
# 2026-12-12, Brad: "4-Seam" is shown as Fastball and "2-Seam" as Sinker.
# Nothing was saved under the old names, but a row that was is read as the new.
_RENAMED = {"4-Seam": "Fastball", "2-Seam": "Sinker"}

# Built on the Bluff script rows are typed freely; these are the codes coaches
# use for a single pitch. Anything else ("Choice", "Shuffle", "Wind Up", an
# unclear code) fills no pitch type and shows the script's word instead.
SCRIPT_CODES = {"FB": "Fastball", "SI": "Sinker", "CT": "Cutter", "CB": "Curveball",
                "SL": "Slider", "SW": "Sweeper", "CH": "Changeup", "SPL": "Splitter",
                **{pt.upper(): pt for pt in PITCH_TYPES}}
RESULTS: tuple[str, ...] = ("Ball", "Strike")
SWING: tuple[str, ...] = ("Yes", "No")
SCRIPT_TYPES: tuple[str, ...] = ("Execution", "Pitch Design", "Velo")
VELO_RANGE = (30.0, 110.0)

_SETS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {SETS_TABLE} (
        player_id      BIGINT NOT NULL,
        pen_date       DATE NOT NULL,
        set_number     SMALLINT NOT NULL,
        script_type    VARCHAR(16),
        script_number  SMALLINT,
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, pen_date, set_number)
    )"""

_PITCHES_DDL = f"""
    CREATE TABLE IF NOT EXISTS {PITCHES_TABLE} (
        player_id      BIGINT NOT NULL,
        pen_date       DATE NOT NULL,
        set_number     SMALLINT NOT NULL,
        pitch_no       SMALLINT NOT NULL,
        pitch_type     VARCHAR(16),
        velo           DECIMAL(4,1),
        result         VARCHAR(8),
        swinging       VARCHAR(4),
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, pen_date, set_number, pitch_no)
    )"""

_TABLES_ENSURED = False


def _engine():
    return get_engine()


def ensure_tables(engine=None) -> None:
    global _TABLES_ENSURED
    if _TABLES_ENSURED and engine is None:
        return
    with (engine or _engine()).begin() as conn:
        conn.execute(text(_SETS_DDL))
        conn.execute(text(_PITCHES_DDL))
    if engine is None:
        _TABLES_ENSURED = True


def _iso(d) -> str:
    return date.fromisoformat(str(d)[:10]).isoformat()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def blank_row() -> dict:
    return {"pitch_type": None, "velo": None, "result": None, "swinging": None}


def pitch_type_choices(rows: list[dict] | None = None) -> list[str]:
    """The Pitch Type dropdown: every pitch type, plus any script word
    ("Choice") sitting in a row until the coach picks what was thrown."""
    extra = [r.get("pitch_type") for r in rows or []
             if r.get("pitch_type") not in (None, "", *PITCH_TYPES, *_RENAMED)]
    return [*PITCH_TYPES, *dict.fromkeys(extra)]


def _is_blank(row: dict) -> bool:
    return all(row.get(k) in (None, "") for k in ("pitch_type", "velo", "result", "swinging"))


def _choice(value, allowed, label, n):
    if value in (None, ""):
        return None
    if value not in allowed:
        raise ValueError(f"Pitch {n}: {label} must be one of {', '.join(allowed)}.")
    return value


def clean_rows(rows: list[dict]) -> list[dict]:
    """Drop fully blank rows, renumber the rest from 1, and check each value.
    Raises ValueError with a message a coach can act on."""
    out = []
    for row in rows or []:
        if row.get("pitch_type") not in (None, "", *PITCH_TYPES, *_RENAMED):
            # A script word ("Choice") nobody replaced: no pitch type known.
            row = {**row, "pitch_type": None}
        if _is_blank(row):
            continue
        n = len(out) + 1
        velo = row.get("velo")
        if velo in (None, ""):
            velo = None
        else:
            try:
                velo = round(float(velo), 1)
            except (TypeError, ValueError):
                raise ValueError(f"Pitch {n}: velo must be a number.") from None
            if not VELO_RANGE[0] <= velo <= VELO_RANGE[1]:
                raise ValueError(f"Pitch {n}: velo {velo} looks off (expected "
                                 f"{VELO_RANGE[0]:.0f}-{VELO_RANGE[1]:.0f} mph).")
        out.append({
            "pitch_no": n,
            "pitch_type": _choice(_RENAMED.get(row.get("pitch_type"), row.get("pitch_type")),
                                  PITCH_TYPES, "pitch type", n),
            "velo": velo,
            "result": _choice(row.get("result"), RESULTS, "ball/strike", n),
            "swinging": _choice(row.get("swinging"), SWING, "swinging", n),
        })
    if len(out) > MAX_ROWS:
        raise ValueError(f"A set can have up to {MAX_ROWS} pitches.")
    return out


def read_pen(player_id, pen_date, engine=None) -> dict:
    """{"sets": {n: {"script_type", "script_number"}}, "pitches": {n: [rows]}}
    for sets 1..N_SETS. A pen that was never saved comes back empty."""
    ensure_tables(engine)
    key = {"p": int(player_id), "d": _iso(pen_date)}
    with (engine or _engine()).connect() as conn:
        sets = conn.execute(text(
            f"SELECT set_number, script_type, script_number FROM {SETS_TABLE} "
            "WHERE player_id = :p AND pen_date = :d"), key).mappings().all()
        pitches = conn.execute(text(
            f"SELECT set_number, pitch_no, pitch_type, velo, result, swinging FROM {PITCHES_TABLE} "
            "WHERE player_id = :p AND pen_date = :d ORDER BY set_number, pitch_no"),
            key).mappings().all()
    out = {"sets": {n: {"script_type": None, "script_number": None} for n in range(1, N_SETS + 1)},
           "pitches": {n: [] for n in range(1, N_SETS + 1)}}
    for s in sets:
        n = int(s["set_number"])
        if n in out["sets"]:
            out["sets"][n] = {"script_type": s["script_type"],
                              "script_number": None if s["script_number"] is None
                              else int(s["script_number"])}
    for p in pitches:
        n = int(p["set_number"])
        if n in out["pitches"]:
            out["pitches"][n].append({
                "pitch_no": int(p["pitch_no"]),
                "pitch_type": _RENAMED.get(p["pitch_type"], p["pitch_type"]),
                "velo": None if p["velo"] is None else float(p["velo"]),
                "result": p["result"], "swinging": p["swinging"]})
    return out


def save_pen(player_id, pen_date, sets: dict, pitches: dict, updated_by=None,
             engine=None) -> int:
    """Replace one pen's sets and pitches. Returns how many pitches were saved.
    Validates everything before writing, so a bad row saves nothing."""
    cleaned = {n: clean_rows(pitches.get(n) or pitches.get(str(n)) or [])
               for n in range(1, N_SETS + 1)}
    set_rows = []
    for n in range(1, N_SETS + 1):
        s = sets.get(n) or sets.get(str(n)) or {}
        script_type = s.get("script_type") or None
        if script_type is not None and script_type not in SCRIPT_TYPES:
            raise ValueError(f"Set {n}: unknown script type {script_type!r}.")
        number = s.get("script_number")
        number = None if number in (None, "") else int(number)
        set_rows.append({"set_number": n, "script_type": script_type, "script_number": number})
    ensure_tables(engine)
    key = {"p": int(player_id), "d": _iso(pen_date)}
    stamp = {"updated_by": updated_by, "updated_at": _now()}
    with (engine or _engine()).begin() as conn:
        conn.execute(text(f"DELETE FROM {PITCHES_TABLE} WHERE player_id = :p AND pen_date = :d"), key)
        conn.execute(text(f"DELETE FROM {SETS_TABLE} WHERE player_id = :p AND pen_date = :d"), key)
        total = sum(len(rows) for rows in cleaned.values())
        if total == 0 and not any(r["script_type"] or r["script_number"] for r in set_rows):
            return 0
        conn.execute(text(
            f"INSERT INTO {SETS_TABLE} (player_id, pen_date, set_number, script_type, "
            "script_number, updated_by, updated_at) VALUES (:p, :d, :set_number, :script_type, "
            ":script_number, :updated_by, :updated_at)"),
            [{**key, **r, **stamp} for r in set_rows])
        rows = [{**key, "set_number": n, **r, **stamp}
                for n, rs in cleaned.items() for r in rs]
        if rows:
            conn.execute(text(
                f"INSERT INTO {PITCHES_TABLE} (player_id, pen_date, set_number, pitch_no, "
                "pitch_type, velo, result, swinging, updated_by, updated_at) VALUES (:p, :d, "
                ":set_number, :pitch_no, :pitch_type, :velo, :result, :swinging, :updated_by, "
                ":updated_at)"), rows)
    return total


def pen_dates(player_id, engine=None) -> list[str]:
    """Dates this pitcher has a saved live pen, newest first."""
    ensure_tables(engine)
    with (engine or _engine()).connect() as conn:
        rows = conn.execute(text(
            f"SELECT DISTINCT pen_date FROM {SETS_TABLE} WHERE player_id = :p "
            "ORDER BY pen_date DESC"), {"p": int(player_id)}).all()
    return [_iso(r[0]) for r in rows]


def velo_history(player_id, before, engine=None) -> dict:
    """Max velo of the pitcher's most recent saved pen before `before`, and
    his best max velo across every saved pen before it."""
    ensure_tables(engine)
    with (engine or _engine()).connect() as conn:
        rows = conn.execute(text(
            f"SELECT pen_date, MAX(velo) FROM {PITCHES_TABLE} WHERE player_id = :p "
            "AND pen_date < :d AND velo IS NOT NULL GROUP BY pen_date ORDER BY pen_date DESC"),
            {"p": int(player_id), "d": _iso(before)}).all()
    if not rows:
        return {"last": None, "last_date": None, "best": None, "best_date": None}
    best = max(rows, key=lambda r: float(r[1]))
    return {"last": float(rows[0][1]), "last_date": _iso(rows[0][0]),
            "best": float(best[1]), "best_date": _iso(best[0])}


def summarize(rows: list[dict]) -> dict:
    """Totals for a set (or a whole pen) from its non-blank rows."""
    rows = [r for r in rows or [] if not _is_blank(r)]
    velos = []
    for r in rows:
        try:
            velos.append(float(r.get("velo")))
        except (TypeError, ValueError):
            pass
    called = [r for r in rows if r.get("result") in RESULTS]
    strikes = sum(r.get("result") == "Strike" for r in called)
    fb = []
    for r in rows:
        if r.get("pitch_type") in FASTBALLS:
            try:
                fb.append(float(r.get("velo")))
            except (TypeError, ValueError):
                pass
    return {
        "pitches": len(rows),
        "strikes": strikes,
        "strike_pct": round(100 * strikes / len(called), 1) if called else None,
        "swings": sum(r.get("swinging") == "Yes" for r in rows),
        "max_velo": max(velos) if velos else None,
        "avg_velo": round(sum(velos) / len(velos), 1) if velos else None,
        "fb_max": max(fb) if fb else None,
    }


def by_pitch_type(rows: list[dict]) -> list[dict]:
    """Per pitch type, in PITCH_TYPES order: count, avg/max velo, strike %."""
    out = []
    for pt in PITCH_TYPES:
        sub = [r for r in rows or [] if r.get("pitch_type") == pt]
        if not sub:
            continue
        s = summarize(sub)
        out.append({"pitch_type": pt, "pitches": s["pitches"], "avg_velo": s["avg_velo"],
                    "max_velo": s["max_velo"], "strike_pct": s["strike_pct"],
                    "swings": s["swings"]})
    return out


def _has_scripts(pid, season, cycle) -> bool:
    df = SR.read_scripts(pid, season, cycle)
    if any(str(v or "").strip() for c in ("goal", "measurable", "script_type") if c in df
           for v in df[c]):
        return True
    return any(str(v or "").strip() for rows in SR.read_all_script_rows(pid, season, cycle).values()
               for v in rows.get("pitch_type", []))


def script_source(player_id, pen_date) -> tuple[str, str]:
    """(season, cycle) whose Bluff scripts a pen uses: the pen date's own
    cycle, or -- when that cycle's scripts were never filled in -- the newest
    earlier plan that has scripts, the same fallback the Built on the Bluff
    page shows (2026-12-12). Read-only."""
    d = _iso(pen_date)
    own = (seasons.season_label_for(d), SR.cycle_for_date(d))
    pid = int(player_id)
    if _has_scripts(pid, *own):
        return own
    start = SR._plan_start(*own)
    for key in SR.list_plans(pid):
        if start and SR._plan_start(*key) < start and _has_scripts(pid, *key):
            return key
    return own


def script_options(player_id, pen_date, script_type=None) -> list[dict]:
    """Built on the Bluff scripts for the pitcher in the pen's season and
    cycle, as dropdown options. Scripts of another type are left out, but
    scripts with no type set are kept."""
    if player_id in (None, "") or not pen_date:
        return []
    df = SR.read_scripts(int(player_id), *script_source(player_id, pen_date))
    out = []
    for r in df.itertuples():
        if script_type and r.script_type and r.script_type != script_type:
            continue
        label = f"Script {r.script_number}"
        if r.goal:
            label += f" — {r.goal}"
        if r.script_type and not script_type:
            label += f" ({r.script_type})"
        out.append({"label": label, "value": int(r.script_number)})
    return out


def script_pitch(raw) -> tuple[str | None, str | None]:
    """(pitch type, script word to show) for one Bluff script row."""
    word = " ".join(str(raw or "").split())
    if not word:
        return None, None
    pitch = SCRIPT_CODES.get(word.upper())
    return (pitch, None) if pitch else (None, word)


def script_rows(player_id, pen_date, script_number) -> list[dict]:
    """A set's rows pre-filled from a Built on the Bluff script (2026-12-12,
    coaches: pick the script and the pitch types fill in; velo, ball/strike
    and swing are typed as the pen is thrown). A script word that isn't one
    pitch type ("Choice") sits in the Pitch Type cell (2026-12-22, coaches)
    until the coach picks what was thrown; left as is, it saves blank."""
    if player_id in (None, "") or not pen_date or script_number in (None, ""):
        return []
    df = SR.read_script_rows(int(player_id), *script_source(player_id, pen_date),
                             int(script_number))
    out = []
    for raw in df["pitch_type"] if "pitch_type" in df else []:
        pitch, cue = script_pitch(raw)
        if pitch or cue:
            out.append({**blank_row(), "pitch_type": pitch or cue})
    return out


def untouched(rows: list[dict], prefill: list) -> bool:
    """True when nothing in a set was typed by a coach: no velo, ball/strike
    or swing, and every pitch type is blank or the one a script filled in.
    Only then may picking a script (re)fill the set."""
    prefill = list(prefill or [])
    for i, r in enumerate(rows or []):
        if any(r.get(k) not in (None, "") for k in ("velo", "result", "swinging")):
            return False
        pt = r.get("pitch_type")
        if pt not in (None, "") and (i >= len(prefill) or prefill[i] != pt):
            return False
    return True
