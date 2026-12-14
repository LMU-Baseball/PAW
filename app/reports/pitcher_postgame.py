"""Assemble the pitcher postgame PDF from warehouse data + the report engine."""
from __future__ import annotations

import base64
import os
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.data import pitching as P
from app.data import pitching_caps
from app.reports.pdf import html_to_pdf
from app.reports import dark_charts as DC
from app.reports import dark_report as DR
from app.reports import plots
from app.reports.report_goals import LOWER_IS_BETTER, apply_goals

_DIR = Path(__file__).resolve().parent
_STATIC = _DIR / "static"
# On-disk PDF cache. A report is ~identical for a given (game_id, pitcher_id)
# until the pitcher gets new data (which shifts the season velo-trend), so the
# cache key includes a data-version token. Override the location with
# PAW_REPORT_CACHE_DIR (tests point this at a tmp dir).
_CACHE_DIR = Path(os.environ.get(
    "PAW_REPORT_CACHE_DIR", str(_DIR.parents[1] / "instance" / "report_cache")))
# report.css lives in app/reports/static/, but the shared static assets it
# references (Teko-*.ttf, lmu.png) live in app/static/reports/.
_ASSETS_DIR = _DIR.parents[0] / "static" / "reports"
_env = Environment(
    loader=FileSystemLoader(str(_DIR / "templates")),
    autoescape=select_autoescape(["html"]),
)

_FONT_URL_RE = re.compile(r"url\((['\"]?)([^'\")]+\.ttf)\1\)")


class ReportDataError(Exception):
    """Raised when there is no data to build a report for the given keys."""


def _data_uri(path: Path, mime: str) -> str:
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _inline_fonts(css_text: str) -> str:
    """Replace @font-face url('Teko-*.ttf') with embedded data: URIs.

    html_to_pdf() renders via Page.set_content(), whose document does not
    have a file:// origin -- Chromium refuses ("Not allowed to load local
    resource") to fetch file:// subresources from it, base_url/<base> tag
    notwithstanding. Verified empirically: with a file:// base_url, both the
    .ttf files and a file:// logo URI failed to load and PDF text fell back
    to Arial. Data URIs sidestep the restriction entirely since there is no
    network/file fetch involved.
    """
    def repl(m: re.Match) -> str:
        return f"url({_data_uri(_ASSETS_DIR / m.group(2), 'font/ttf')})"
    return _FONT_URL_RE.sub(repl, css_text)


def _build_html(game_id, pitcher_id: int) -> str:
    """Render the one-page pitcher report to an HTML string (no PDF step)."""
    df = pitching_caps.game_pitches(game_id, pitcher_id)
    if df.empty:
        raise ReportDataError(f"No pitches for game_id={game_id}, pitcher_id={pitcher_id}")

    # Postgame reports are for LMU pitchers only. Opponents are already hidden
    # from the picker; this guards the direct-URL path too.
    teams = set(df["pitcher_team"].dropna())
    if teams and P.LMU_PITCHER_TEAM not in teams:
        raise ReportDataError(
            f"pitcher_id={pitcher_id} in game_id={game_id} is not an LMU pitcher "
            f"(team {teams}); reports are LMU-only")

    context = pitching_caps.game_context(game_id)
    # Handedness from the pitcher's throwing side; fall back to RHP.
    hand = "RHP"
    if "pitcher_throws" in df.columns:
        side = str(df["pitcher_throws"].dropna().iloc[0]) if df["pitcher_throws"].notna().any() else ""
        hand = "LHP" if side.lower().startswith("l") else "RHP"

    df = df.copy()
    df["name"] = P.pitch_type(df).map(DC.pitch_name)
    usage = P.pitch_usage_table(df.assign(tagged_pitch_type=df["name"],
                                          auto_pitch_type=df["name"]))
    for r in usage:
        r["name"] = DC.pitch_name(r["pitch"])
    usage.sort(key=lambda r: -(r["usage_pct"] or 0))
    order = {r["name"]: i for i, r in enumerate(usage)}
    cards = []
    for r in P.movement_summary(df.assign(tagged_pitch_type=df["name"],
                                          auto_pitch_type=df["name"])):
        name = DC.pitch_name(r["pitch"])
        cards.append({"name": name, "color": DC.pitch_color(name), "velo": r["velo_avg"],
                      "ivb": r["ivb_avg"], "hb": r["hb_avg"]})
    cards.sort(key=lambda c: order.get(c["name"], 99))
    names = [r["name"] for r in usage]

    def usage_donut(col, label):
        return DC.donut([(r["name"], r[col]) for r in usage], size=120, hole=0.5,
                        big=label, big_size=17)

    contact = plots._contact_classes(df)
    charts = {
        "usage": [usage_donut("usage_pct", "Overall"), usage_donut("twok_usage_pct", "2K"),
                  usage_donut("vrhh", "vRHH"), usage_donut("vlhh", "vLHH")],
        "movement": DC.movement(df, "name", "induced_vert_break", "horz_break"),
        "zone_rhh": DC.zone_results(df, "name", "Right", contact),
        "zone_lhh": DC.zone_results(df, "name", "Left", contact),
    }
    goals = apply_goals(P.outcome_metrics(df))
    for g in goals:
        g["bar"] = DC.goal_bar(g.get("value_pct"), g.get("goal"),
                               lower_is_better=g["key"] in LOWER_IS_BETTER)

    pitcher = pitching_caps.pitcher_name(pitcher_id)
    first, last = DR.split_name(pitcher)
    opponent = context.get("away_team") if context.get("lmu_is_home") else context.get("home_team")
    if opponent == P.LMU_PITCHER_TEAM:  # intrasquad, or a game loaded without the opponent's code
        opponent = ""
    player = {"first": first, "last": last, "hand": hand,
              "date": DR.long_date(context.get("game_date")), "opponent": opponent or "",
              "photo": DR.photo_uri(DR.headshot_url(pitcher_id, pitcher))}

    return _env.get_template("pitcher_onepager.html").render(
        player=player, line=P.header_stat_line(df), goals=goals,
        process=apply_goals(P.process_metrics(df)), usage=usage, cards=cards,
        names=names, colors={n: DC.pitch_color(n) for n in names}, charts=charts,
        css=DR.css(), assets=DR.assets())


# Bump this whenever the report's layout/content changes so previously cached
# PDFs (keyed by DATA version) don't keep serving the old design. The data
# version alone can't detect a code change — see MEMORY §3j.
_CODE_VERSION = "2026-12-dark-redesign-2"


def _cache_path(game_id, pitcher_id: int, version: str) -> Path:
    safe = re.sub(r"[^0-9A-Za-z._-]", "_", f"{version}_{_CODE_VERSION}")
    return _CACHE_DIR / f"pitcher_{pitcher_id}_game_{game_id}_{safe}.pdf"


def build_pitcher_postgame(game_id, pitcher_id: int) -> bytes:
    # Serve a cached PDF when one exists for this exact data version. The
    # version token advances when the pitcher gets new data, so a cached report
    # can never show a stale season velo-trend — it just rebuilds.
    version = pitching_caps.report_data_version(pitcher_id)
    cache_file = _cache_path(game_id, pitcher_id, version)
    if cache_file.exists():
        return cache_file.read_bytes()

    html = _build_html(game_id, pitcher_id)
    # No base_url needed: fonts and the logo are inlined as data: URIs
    # (see _inline_fonts docstring), and chart images already are too.
    pdf = html_to_pdf(html, page=DR.PAGE)

    try:  # cache is best-effort; a write failure must not fail the download
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_bytes(pdf)
    except OSError:
        pass
    return pdf
