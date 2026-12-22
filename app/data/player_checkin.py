"""Player check-in: what a pitcher actually threw on each day, from Trackman
and the coaches' Live Bullpen sheets (task board, "Player check-in: pull TM
data -- date, velo, pitches").

Three sources, all read-only:
  - "pen":  Trackman bullpens (BULLPEN)
  - "live": Live Bullpens typed in by the coaches (live_bullpen_pitches)
  - "game": games, scrimmages and intrasquads (GAMES)

Built on the Bluff's Day Plan and Calendar show these next to the day's
checklist and arm feel, so a check-in reads "planned / done / thrown".
"""
from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import text

from app.data import bullpen as BP
from app.data import live_bullpen as LB
from app.data.cache import cached
from app.data.pitching_caps import LMU_PITCHER_TEAM, _in_clause, _sibling_pitcher_ids
from app.db import query_df

SOURCES = (("pen", "Trackman bullpen"), ("live", "Live bullpen"), ("game", "Game / scrimmage"))
SOURCE_LABELS = dict(SOURCES)
FASTBALLS = frozenset({"Fastball", "Sinker", "FourSeamFastBall", "TwoSeamFastBall", "OneSeamFastBall"})
# Radar misreads (a 30 mph "pitch" from a lob, a 120 from a glitch) would set
# a fake top velo; the boards clip the same way.
VELO_RANGE = (50.0, 105.0)
SHORT = {"Fastball": "FB", "Sinker": "SI", "Cutter": "CT", "Curveball": "CB", "Slider": "SL",
         "Sweeper": "SW", "ChangeUp": "CH", "Changeup": "CH", "Splitter": "SPL",
         "Knuckleball": "KN"}


def _iso(d) -> str:
    return date.fromisoformat(str(d)[:10]).isoformat()


def summarize(df: pd.DataFrame) -> dict[str, dict]:
    """{iso date: summary} from per-pitch rows with columns date, pitch_type,
    velo. A summary is pitches, top velo, fastball average and a count per
    pitch type (most thrown first)."""
    out: dict[str, dict] = {}
    if df is None or df.empty:
        return out
    df = df.assign(date=df["date"].map(_iso), velo=pd.to_numeric(df["velo"], errors="coerce"))
    lo, hi = VELO_RANGE
    for iso, g in df.groupby("date", sort=True):
        velo = g["velo"].where(g["velo"].between(lo, hi))
        fb = velo[g["pitch_type"].isin(FASTBALLS)].dropna()
        mix = g["pitch_type"].fillna("Undefined").replace("", "Undefined").value_counts()
        out[iso] = {
            "pitches": int(len(g)),
            "top_velo": None if velo.dropna().empty else round(float(velo.max()), 1),
            "fb_avg": None if fb.empty else round(float(fb.mean()), 1),
            "mix": [(str(pt), int(n)) for pt, n in mix.items()],
        }
    return out


def _pen_pitches(player_id, first: str, last: str) -> pd.DataFrame:
    clause, params = BP._in_clause("PitcherId", BP.pitcher_ids_for(player_id), "pid")
    params.update(s=first, e=last)
    return query_df(
        f"SELECT `Date` AS date, TaggedPitchType AS pitch_type, RelSpeed AS velo "
        f"FROM BULLPEN WHERE {clause} AND `Date` BETWEEN :s AND :e", params)


def _game_pitches(player_id, first: str, last: str) -> pd.DataFrame:
    ph, params = _in_clause(_sibling_pitcher_ids(player_id))
    params.update(s=first, e=last, t=LMU_PITCHER_TEAM)
    return query_df(
        f"SELECT Date AS date, COALESCE(NULLIF(TaggedPitchType, ''), AutoPitchType) AS pitch_type, "
        f"RelSpeed AS velo FROM GAMES WHERE PitcherId IN ({ph}) AND PitcherTeam = :t "
        f"AND Date IS NOT NULL AND Date BETWEEN :s AND :e", params)


def _live_pitches(player_id, first: str, last: str, engine=None) -> pd.DataFrame:
    LB.ensure_tables(engine)
    with (engine or LB._engine()).connect() as conn:
        rows = conn.execute(text(
            f"SELECT pen_date, pitch_type, velo FROM {LB.PITCHES_TABLE} "
            "WHERE player_id = :p AND pen_date BETWEEN :s AND :e"),
            {"p": int(player_id), "s": first, "e": last}).all()
    return pd.DataFrame([{"date": r[0], "pitch_type": LB._RENAMED.get(r[1], r[1]),
                          "velo": None if r[2] is None else float(r[2])} for r in rows],
                        columns=["date", "pitch_type", "velo"])


_LOADERS = {"pen": _pen_pitches, "live": _live_pitches, "game": _game_pitches}


@cached
def _throwing(player_id: int, first: str, last: str) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = {}
    for source, load in _LOADERS.items():
        try:
            days = summarize(load(player_id, first, last))
        except Exception:  # noqa: BLE001 -- a source being down must not blank the plan
            days = {}
        for iso, summary in days.items():
            out.setdefault(iso, {})[source] = summary
    return out


def throwing_days(player_id, first, last) -> dict[str, dict[str, dict]]:
    """{iso date: {source: summary}} for every day in [first, last] the
    pitcher threw. The demo player (and no player) has nothing."""
    if player_id is None or int(player_id) < 0:
        return {}
    return _throwing(int(player_id), _iso(first), _iso(last))


def headline(sources: dict[str, dict]) -> str:
    """One short line for a calendar cell: total pitches and the day's top velo."""
    pitches = sum(s["pitches"] for s in sources.values())
    tops = [s["top_velo"] for s in sources.values() if s["top_velo"] is not None]
    return f"{pitches} pitches" + (f" · {max(tops):.1f}" if tops else "")


def mix_line(summary: dict) -> str:
    return " · ".join(f"{SHORT.get(pt, pt)} {n}" for pt, n in summary["mix"])
