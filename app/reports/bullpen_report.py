"""Assemble the LMU bullpen report PDF from BULLPEN data: the dark one-page
report (2026-12-14 redesign) plus a page listing every pitch."""
from __future__ import annotations

import os
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.data import bullpen as B
from app.reports import dark_charts as DC
from app.reports import dark_report as DR
from app.reports.pdf import html_to_pdf
from app.reports.pitcher_postgame import ReportDataError

_DIR = Path(__file__).resolve().parent
_CACHE_DIR = Path(os.environ.get(
    "PAW_REPORT_CACHE_DIR", str(_DIR.parents[1] / "instance" / "report_cache")))
_env = Environment(
    loader=FileSystemLoader(str(_DIR / "templates")),
    autoescape=select_autoescape(["html"]),
)

__all__ = ["build_bullpen_report", "ReportDataError"]


def _build_html(pitcher_trackman_id: int, date) -> str:
    df = B.session_pitches(pitcher_trackman_id, date)
    if df.empty:
        raise ReportDataError(
            f"No bullpen pitches for pitcher {pitcher_trackman_id} on {date}")
    pit = B.lmu_bullpen_pitchers()
    row = pit[pit["pitcher_id"] == int(pitcher_trackman_id)]
    name = str(row.iloc[0]["pitcher"]) if not row.empty else str(pitcher_trackman_id)

    df = df.copy()
    df["name"] = df["tagged_pitch_type"].map(DC.pitch_name)
    total = len(df)
    cards = []
    for r in B.summary_by_pitch_type(df.assign(tagged_pitch_type=df["name"])):
        cards.append({"name": r["pitch"], "color": DC.pitch_color(r["pitch"]),
                      "usage": round(100 * r["qty"] / total), "velo": r["velo_avg"],
                      "ivb": r["ivb_avg"], "hb": r["hb_avg"], "qty": r["qty"]})
    cards.sort(key=lambda c: -c["qty"])
    names = [c["name"] for c in cards]
    charts = {
        "usage": DC.donut([(c["name"], c["qty"]) for c in cards], size=200,
                          big=str(total), small="PITCHES", big_size=46, small_size=15),
        "movement": DC.movement(df, "name", "ind_vert_break", "horz_break"),
        "zone": DC.zone_both(df, "name"),
    }
    mv = df["rel_speed"].dropna()
    first, last = DR.split_name(name)
    hand = DR.pitcher_hand(pitcher_trackman_id)
    player = {"first": first, "last": last, "hand": hand, "date": DR.long_date(date),
              "photo": DR.photo_uri(DR.headshot_url(pitcher_trackman_id, name))}
    return _env.get_template("bullpen_report.html").render(
        player=player, cards=cards, names=names,
        colors={n: DC.pitch_color(n) for n in names},
        max_velo=round(float(mv.max()), 1) if not mv.empty else None,
        strike_pct=B.strike_pct(df), charts=charts,
        pitches=df.astype(object).where(df.notna(), None).to_dict("records"),
        css=DR.css(), assets=DR.assets())


# Bump when the bullpen report layout/content changes so cached PDFs (keyed by
# DATA max-date) don't keep serving the old design. See MEMORY §3j.
_CODE_VERSION = "2026-12-dark-redesign-2"


def _cache_path(pid: int, date, maxd) -> Path:
    safe = re.sub(r"[^0-9A-Za-z._-]", "_", f"{pid}_{date}_{maxd}_{_CODE_VERSION}")
    return _CACHE_DIR / f"bullpen_{safe}.pdf"


def build_bullpen_report(pitcher_trackman_id: int, date) -> bytes:
    maxd = B.bullpen_data_max_date()
    cache_file = _cache_path(int(pitcher_trackman_id), date, maxd)
    if cache_file.exists():
        return cache_file.read_bytes()
    pdf = html_to_pdf(_build_html(pitcher_trackman_id, date), page=DR.PAGE)
    try:  # cache is best-effort; a write failure must not fail the download
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(pdf)
    except OSError:
        pass
    return pdf
