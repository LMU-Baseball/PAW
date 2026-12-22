"""Scrape LMU roster headshots + jersey numbers and map them to Trackman ids.

Writes instance/roster_media.json (git-tracked, so a commit deploys it) keyed by
batter_tm_id, plus "roster:<name>" for roster players with no tracked pitches yet:
    {"806253": {"jersey": "34", "photo_url": "/static/roster/zach-wadas.jpg",
                "name": "Zach Wadas", "position": "OF", "height": "6'1\"",
                "weight": "190 lbs", "bats_throws": "R/R", "class_year": "Sr.",
                "hometown": "...", "high_school": "..."}, ...}
Each headshot is saved under app/static/roster/ (also git-tracked), so PAW
never links to lmulions.com images: the site's December 2026 redesign broke
every saved link at once. Players no longer on the site keep their last entry
and saved photo.

Run:  python scripts/scrape_roster_media.py
Needs network (lmulions.com) + the analytics DB (for the id mapping). Idempotent.
"""
from __future__ import annotations

import json
import os
from datetime import date
import re
import sys
import urllib.request

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.data.roster_media import _name_parts, _norm_name, media_path  # noqa: E402
from app.db import query_df  # noqa: E402

ROSTER_URL = "https://lmulions.com/sports/baseball/roster"
SITE = "https://lmulions.com"
PHOTO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "app", "static", "roster")
PHOTO_URL_PREFIX = "/static/roster/"
PHOTO_WIDTH = 480
PAST_SEASONS = 3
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


def _nuxt_payload(html: str) -> list | None:
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def _resolver(data: list):
    """Nuxt flattens its page data into one list where values point at other
    entries by index; this follows those pointers (a fixed depth is plenty
    for a roster entry and stops reference cycles)."""
    def resolve(value, depth=0):
        if depth > 6:
            return None
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(data):
            node = data[value]
            if isinstance(node, dict):
                return {k: resolve(v, depth + 1) for k, v in node.items()}
            if isinstance(node, list):
                return [resolve(v, depth + 1) for v in node]
            return node
        return value
    return resolve


def _srcset_pick(srcset: str, width: int = PHOTO_WIDTH) -> str:
    """The smallest srcset image at least `width` wide (else the widest)."""
    options = []
    for part in (srcset or "").split(","):
        bits = part.strip().split()
        if len(bits) == 2 and bits[1].endswith("w") and bits[1][:-1].isdigit():
            options.append((int(bits[1][:-1]), bits[0]))
    if not options:
        return ""
    options.sort()
    return next((u for w, u in options if w >= width), options[-1][1])


def _height(feet, inches) -> str:
    if not feet:
        return ""
    return f"{feet}'{inches or 0}\""


def scrape_roster_nuxt(html: str) -> list[dict]:
    """Roster cards from the redesigned site (December 2026), read from the
    page's embedded data: the <img> tags there are lazy-load placeholders."""
    data = _nuxt_payload(html)
    if not data:
        return []
    resolve = _resolver(data)
    out = []
    for i, node in enumerate(data):
        if not (isinstance(node, dict) and "jersey_number" in node and "player" in node):
            continue
        entry = resolve(i)
        player = entry.get("player") or {}
        photo = entry.get("photo") or {}
        name = " ".join(str(player.get("full_name") or "").split())
        image = _srcset_pick(photo.get("srcset")) or photo.get("url") or ""
        if not name or not image:
            continue
        fields = {f.get("profile_field", {}).get("name"): f.get("value")
                  for f in entry.get("profile_field_values") or [] if isinstance(f, dict)}
        out.append({
            "name": name,
            "jersey": str(entry.get("jersey_number_label") or entry.get("jersey_number") or ""),
            "photo_url": image,
            "slug": player.get("slug") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
            "position": (entry.get("player_position") or {}).get("abbreviation") or "",
            "height": _height(entry.get("height_feet"), entry.get("height_inches")),
            "weight": f"{entry['weight']} lbs" if entry.get("weight") else "",
            "bats_throws": fields.get("B/T") or "",
            "class_year": (entry.get("class_level") or {}).get("abbreviation") or "",
            "hometown": player.get("hometown") or "",
            "high_school": player.get("high_school") or "",
        })
    return out


def scrape_roster(html: str) -> list[dict]:
    """[{name, jersey, photo_url, position, height, weight, bats_throws,
    class_year, hometown, high_school}] for each roster card."""
    nuxt = scrape_roster_nuxt(html)
    if nuxt:
        return nuxt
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
    (a graduated player keeps his last saved photo). Old "roster:" entries
    are dropped: anyone still on the roster is in `new`. An old entry whose
    photo is still a link to another site loses it: those links are dead,
    and the page shows the placeholder instead of a broken image."""
    kept = {}
    for k, v in old.items():
        if k in new or k.startswith("roster:"):
            continue
        v = dict(v)
        if not str(v.get("photo_url") or "").startswith(PHOTO_URL_PREFIX):
            v["photo_url"] = ""
        kept[k] = v
    return {**kept, **new}


def _fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    return urllib.request.urlopen(req, timeout=30).read()


def _absolute(url: str) -> str:
    return url if url.startswith("http") else SITE + url


def _image_ext(body: bytes) -> str | None:
    if body[:3] == b"\xff\xd8\xff":
        return "jpg"
    if body[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "webp"
    return None


def _shrink(body: bytes, width: int = PHOTO_WIDTH) -> bytes:
    """A JPEG at most `width` wide, so the saved headshots stay small in git
    (the site serves some originals at full camera size)."""
    import io

    from PIL import Image
    with Image.open(io.BytesIO(body)) as img:
        img = img.convert("RGB")
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85, optimize=True)
        return out.getvalue()


def _photo_name(card: dict, ext: str) -> str:
    slug = card.get("slug") or re.sub(r"[^a-z0-9]+", "-", card["name"].lower()).strip("-")
    return f"{slug}.{ext}"


def save_photos(roster_cards: list[dict], fetch=_fetch_bytes, photo_dir: str = PHOTO_DIR) -> int:
    """Download each card's headshot into app/static/roster/ and point the
    card at the saved copy. A failed download leaves that photo blank.
    Returns how many were saved."""
    os.makedirs(photo_dir, exist_ok=True)
    saved = 0
    for card in roster_cards:
        url = card.get("photo_url") or ""
        if not url or url.startswith(PHOTO_URL_PREFIX):
            continue
        try:
            body = fetch(_absolute(url))
        except Exception as exc:
            print(f"  photo download failed for {card['name']}: {exc}")
            card["photo_url"] = ""
            continue
        ext = _image_ext(body or b"")
        if ext is None:
            print(f"  photo for {card['name']} isn't an image; skipped")
            card["photo_url"] = ""
            continue
        try:
            body, ext = _shrink(body), "jpg"
        except Exception as exc:
            print(f"  photo for {card['name']} couldn't be read: {exc}")
            card["photo_url"] = ""
            continue
        name = _photo_name(card, ext)
        with open(os.path.join(photo_dir, name), "wb") as fh:
            fh.write(body)
        card["photo_url"] = PHOTO_URL_PREFIX + name
        saved += 1
    return saved


def past_media(players, current_cards, fetch_html=None, today=None) -> dict:
    """Trackman-id entries for players who've left the roster, from the last
    few seasons' roster pages (newest season wins), so alumni keep a photo
    now that the old image links are dead."""
    fetch_html = fetch_html or _fetch
    year = (today or date.today()).year
    current = {_norm_name(c["name"]) for c in current_cards}
    cards, seen = [], set(current)
    for season in range(year, year - PAST_SEASONS, -1):
        try:
            found = scrape_roster(fetch_html(f"{ROSTER_URL}/season/{season}"))
        except Exception as exc:
            print(f"  {season} roster page unavailable: {exc}")
            continue
        for card in found:
            key = _norm_name(card["name"])
            if key not in seen:
                seen.add(key)
                cards.append(card)
    media, _, _ = build_media(players, cards)
    return {k: v for k, v in media.items() if not k.startswith("roster:")}


def main() -> int:
    print(f"Fetching {ROSTER_URL} ...")
    roster_cards = scrape_roster(_fetch(ROSTER_URL))
    print(f"  parsed {len(roster_cards)} roster cards")
    print(f"  saved {save_photos(roster_cards)} headshots -> {PHOTO_DIR}")
    players = lmu_players()
    print(f"  {len(players)} LMU (batter+pitcher) identities in the warehouse")
    media, unmatched, unmatched_roster = build_media(players, roster_cards)
    alumni = past_media(players, roster_cards)
    print(f"  saved {save_photos(list(alumni.values()))} past-season headshots")
    media = {**alumni, **media}
    unmatched = [n for n in unmatched
                 if not any(_norm_name(n) == _norm_name(v["name"]) for v in alumni.values())]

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
