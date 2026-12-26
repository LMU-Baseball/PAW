"""Shared pieces of the dark bullpen and game reports: page size, fonts, logos,
the pitcher's roster headshot and the name/date formatting on the player card."""
from __future__ import annotations

import base64
import logging
import urllib.request
from datetime import date as _date, datetime
from pathlib import Path


log = logging.getLogger(__name__)

_STATIC = Path(__file__).resolve().parent / "static"
_APP_STATIC = Path(__file__).resolve().parents[1] / "static"
_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
PAGE = {"width": "8in", "height": "10in",
        "margin": {"top": "0", "bottom": "0", "left": "0", "right": "0"}}
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
_photo_cache: dict[str, str] = {}


def css() -> str:
    from app.reports.pitcher_postgame import _inline_fonts
    return _inline_fonts((_STATIC / "dark_report.css").read_text(encoding="utf-8"))


def assets() -> dict:
    from app.reports.pitcher_postgame import _ASSETS_DIR, _data_uri
    return {"lion": _data_uri(_ASSETS_DIR / "lion-dark.png", "image/png"),
            "lmu": _data_uri(_ASSETS_DIR / "lmu.png", "image/png")}


def split_name(name: str) -> tuple[str, str]:
    """("Ryan", "Bresaw") from "Bresaw, Ryan" or "Ryan Bresaw"."""
    name = (name or "").strip()
    if "," in name:
        last, first = (p.strip() for p in name.split(",", 1))
        return first, last
    parts = name.split()
    if len(parts) < 2:
        return "", name
    return " ".join(parts[:-1]), parts[-1]


def long_date(value) -> str:
    """"OCTOBER 6, 2026"."""
    if isinstance(value, (datetime, _date)):
        d = value
    else:
        try:
            d = datetime.strptime(str(value)[:10], "%Y-%m-%d")
        except ValueError:
            return str(value or "").upper()
    return f"{d.strftime('%B').upper()} {d.day}, {d.year}"


def photo_uri(url: str) -> str:
    """The headshot inlined as a data URI (the PDF page can't fetch it itself
    reliably), or "" so the card shows the empty-photo icon instead."""
    if not url:
        return ""
    if url in _photo_cache:
        return _photo_cache[url]
    if url.startswith("/static/"):
        return _local_photo_uri(url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=5) as resp:
            mime = resp.headers.get_content_type() or "image/jpeg"
            body = resp.read()
        uri = f"data:{mime};base64,{base64.b64encode(body).decode('ascii')}"
    except Exception as exc:  # a missing headshot must never fail the report
        log.warning("report headshot fetch failed for %s: %s", url, exc)
        uri = ""
    _photo_cache[url] = uri
    return uri


def _local_photo_uri(url: str) -> str:
    """A headshot saved in app/static (scripts/scrape_roster_media.py)."""
    path = (_APP_STATIC / url[len("/static/"):].split("?")[0]).resolve()
    if _APP_STATIC.resolve() not in path.parents or not path.is_file():
        return ""
    mime = _MIME.get(path.suffix.lower(), "image/jpeg")
    uri = f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
    _photo_cache[url] = uri
    return uri


def headshot_url(pitcher_id, name: str) -> str:
    """Roster headshot by Trackman id, else by name (freshmen and anyone the
    id match missed)."""
    from app.data import roster_media
    return roster_media.player_info(pitcher_id, name)["photo_url"]


def pitcher_hand(pitcher_id) -> str:
    """"RHP" / "LHP" from the pitcher's games, "" if he has none yet."""
    from app.db import query_df
    df = query_df("SELECT PitcherThrows FROM GAMES WHERE PitcherId = :p "
                  "AND PitcherThrows IS NOT NULL LIMIT 1", {"p": int(pitcher_id)})
    if df.empty:
        return ""
    return "LHP" if str(df.iloc[0]["PitcherThrows"]).lower().startswith("l") else "RHP"
