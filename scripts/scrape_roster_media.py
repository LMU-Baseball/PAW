"""Scrape LMU roster headshots + jersey numbers and map them to Trackman ids.

Writes instance/roster_media.json (git-tracked, so a commit deploys it) keyed by
batter_tm_id, plus "roster:<name>" for roster players with no tracked pitches yet:
    {"806253": {"jersey": "34", "photo_url": "https://.../Zach_Wadas.jpg?width=360...",
                "name": "Zach Wadas", "position": "OF", "height": "6'1\"",
                "weight": "190 lbs", "bats_throws": "R/R", "class_year": "Sr.",
                "hometown": "...", "high_school": "..."}, ...}
Players no longer on the site keep their last entry (alumni keep their photo).

Run:  python scripts/scrape_roster_media.py
Needs network (lmulions.com) + the analytics DB (for the id mapping). Idempotent.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.data.roster_media import _name_parts, _norm_name, media_path  # noqa: E402
from app.db import query_df  # noqa: E402

ROSTER_URL = "https://lmulions.com/sports/baseball/roster"
LMU_BATTER_TEAM = "LOY_LIO"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def _name_from_img(src: str) -> str:
    """'.../Zach_Wadas.jpg?width=80' -> 'Zach Wadas'."""
    base = src.split("?")[0].rsplit("/", 1)[-1]
    base = re.sub(r"\.(jpg|jpeg|png|webp)$", "", base, flags=re.I)
    return base.replace("_", " ").strip()


def _upscale(src: str, width: int = 360) -> str:
    if "width=" in src:
        return re.sub(r"width=\d+", f"width={width}", src)
    sep = "&" if "?" in src else "?"
    return f"{src}{sep}width={width}"


_FIELDS = {
    "height": ".sidearm-roster-player-height",
    "weight": ".sidearm-roster-player-weight",
    "bats_throws": ".sidearm-roster-player-custom2",
    "class_year": ".sidearm-roster-player-academic-year.hide-on-large",
    "hometown": ".sidearm-roster-player-hometown",
    "high_school": ".sidearm-roster-player-highschool",
}


def _text(card, selector: str) -> str:
    el = card.select_one(selector)
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def scrape_roster(html: str) -> list[dict]:
    """[{name, jersey, photo_url, position, height, weight, bats_throws,
    class_year, hometown, high_school}] for each roster card."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for card in soup.select("li.sidearm-roster-player"):
        img = card.find("img")
        src = (img.get("src") or img.get("data-src")) if img else None
        if not src:
            continue
        jn = card.select_one(".sidearm-roster-player-jersey-number")
        jersey = jn.get_text(strip=True) if jn else ""
        anchor = card.select_one(".sidearm-roster-player-name a")
        name = anchor.get_text(strip=True) if anchor else _name_from_img(src)
        # anchor text can carry stray whitespace/jersey; fall back to filename if odd
        if not name or any(ch.isdigit() for ch in name[:2]):
            name = _name_from_img(src)
        info = {k: _text(card, sel) for k, sel in _FIELDS.items()}
        info["position"] = _text(card, ".sidearm-roster-player-position .text-bold")
        out.append({"name": name, "jersey": jersey, "photo_url": _upscale(src), **info})
    return out


def lmu_players() -> list[tuple[int, str, int]]:
    """(raw_tm_id, name, n_tracked) for LMU batters AND pitchers, so pitchers get
    their own roster card. n_tracked is that (id,name) identity's row count, used
    to break same-id collisions (a stray 1-row identity loses to the real one)."""
    # Phase 3: read GAMES (CAPS) instead of the retired fact_tm_game_pitch.
    # GAMES.Batter/Pitcher hold the same name strings (backfilled from the
    # warehouse), and BatterId/PitcherId are the same raw Trackman ids.
    bat = query_df(
        """
        SELECT BatterId AS id, Batter AS name, COUNT(*) AS n
          FROM GAMES
         WHERE BatterTeam = :team AND BatterId IS NOT NULL
         GROUP BY BatterId, Batter
        """, {"team": LMU_BATTER_TEAM})
    pit = query_df(
        """
        SELECT PitcherId AS id, Pitcher AS name, COUNT(*) AS n
          FROM GAMES
         WHERE PitcherTeam = :team AND PitcherId IS NOT NULL
         GROUP BY PitcherId, Pitcher
        """, {"team": LMU_BATTER_TEAM})
    rows = [(int(r.id), str(r.name), int(r.n)) for r in bat.itertuples()]
    rows += [(int(r.id), str(r.name), int(r.n)) for r in pit.itertuples()]
    return rows


def build_media(players, roster_cards):
    """Map raw_tm_id -> roster card, confident matches only, dominant identity wins.

    players: list of (raw_tm_id, warehouse_name, n_tracked).
    Each raw id is first collapsed to its single DOMINANT identity (most-tracked
    name); only that winner is matched. This guarantees an id key can never keep a
    lighter stray's face when the real (heaviest) player differs -- including when
    the dominant identity itself has no confident roster card (the id stays
    unmatched rather than inheriting a colliding stray's photo)."""
    by_norm = {_norm_name(p["name"]): p for p in roster_cards}
    li_index: dict[tuple[str, str], list[dict]] = {}
    for p in roster_cards:
        first, last = _name_parts(p["name"])
        li_index.setdefault((last, first[:1]), []).append(p)

    def match(name):
        p = by_norm.get(_norm_name(name))
        if p is None:
            first, last = _name_parts(name)
            cand = li_index.get((last, first[:1]), [])
            p = cand[0] if len(cand) == 1 else None  # unambiguous only
        return p

    # Collapse colliding identities to the dominant (most-tracked) name per raw id.
    dominant: dict[int, tuple[str, int]] = {}
    for tm_id, name, n in players:
        if tm_id not in dominant or n > dominant[tm_id][1]:
            dominant[tm_id] = (name, n)

    media, matched_names, unmatched = {}, set(), []
    for tm_id, (name, _n) in dominant.items():
        p = match(name)
        if p:
            media[str(tm_id)] = dict(p)
            matched_names.add(p["name"])
        else:
            unmatched.append(name)
    unmatched_roster = [p["name"] for p in roster_cards if p["name"] not in matched_names]
    for p in roster_cards:
        if p["name"] not in matched_names:
            media[f"roster:{p['name']}"] = dict(p)
    return media, sorted(set(unmatched)), unmatched_roster


def merge_media(old: dict, new: dict) -> dict:
    """`new`, plus each old Trackman-id entry the new scrape didn't produce
    (a graduated player keeps his last photo). Old "roster:" entries are
    dropped: anyone still on the roster is in `new`."""
    kept = {k: v for k, v in old.items() if k not in new and not k.startswith("roster:")}
    return {**kept, **new}


def main() -> int:
    print(f"Fetching {ROSTER_URL} ...")
    roster_cards = scrape_roster(_fetch(ROSTER_URL))
    print(f"  parsed {len(roster_cards)} roster cards")
    players = lmu_players()
    print(f"  {len(players)} LMU (batter+pitcher) identities in the warehouse")
    media, unmatched, unmatched_roster = build_media(players, roster_cards)

    path = media_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as fh:
            old = json.load(fh)
    except (FileNotFoundError, ValueError):
        old = {}
    media = merge_media(old, media)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(media, fh, indent=2, ensure_ascii=False)
    print(f"  wrote {len(media)} entries -> {path}")
    if unmatched:
        print(f"  UNMATCHED players (no roster photo): {sorted(set(unmatched))}")
    if unmatched_roster:
        print(f"  roster players with no tracked pitches yet (saved by name): "
              f"{len(unmatched_roster)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
