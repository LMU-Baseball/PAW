"""Roster media (headshot + jersey) loaded from a scraped JSON file.

`scripts/scrape_roster_media.py` writes `instance/roster_media.json`, keyed by
`batter_tm_id`. The hitting sidebar reads it via `player_media()`. Everything
degrades gracefully to blanks when the file is missing or a player isn't matched,
so the dashboard never depends on the scrape having run.
"""
from __future__ import annotations

import json
import os
import re

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
_FILENAME = "roster_media.json"
_cache: dict | None = None


def _norm_name(s: str) -> str:
    """Order/case/punctuation-insensitive name key.

    Handles both "Last, First" (warehouse) and "First Last [Suffix]" (roster):
    both collapse to the same sorted-token key, e.g. "carmona jose".
    """
    if not s:
        return ""
    s = s.lower()
    if "," in s:  # "Last, First"
        last, first = (p.strip() for p in s.split(",", 1))
        s = f"{first} {last}"
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    toks = [t for t in s.split() if t and t not in _SUFFIXES]
    return " ".join(sorted(toks))


def _name_parts(s: str) -> tuple[str, str]:
    """(first, last) lowercased, for a last-name + first-initial fallback match.

    Handles "Last, First" and "First [Middle] Last [Suffix]".
    """
    if not s:
        return "", ""
    s = s.lower()
    if "," in s:
        last, first = (p.strip() for p in s.split(",", 1))
        s = f"{first} {last}"
    toks = [t for t in re.sub(r"[^a-z0-9 ]", " ", s).split()
            if t and t not in _SUFFIXES]
    if not toks:
        return "", ""
    return toks[0], toks[-1]


def _instance_dir() -> str:
    """The Flask instance dir (app context) or <repo>/instance as a fallback."""
    try:
        from flask import current_app
        return current_app.instance_path
    except Exception:
        return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "instance")


def media_path() -> str:
    return os.path.join(_instance_dir(), _FILENAME)


def load_roster_media(force: bool = False) -> dict:
    """Read the scraped JSON (module-cached). Returns {} if the file is missing."""
    global _cache
    if _cache is not None and not force:
        return _cache
    path = media_path()
    try:
        with open(path, encoding="utf-8") as fh:
            _cache = json.load(fh)
    except (FileNotFoundError, ValueError):
        _cache = {}
    return _cache


INFO_KEYS = ("jersey", "photo_url", "position", "height", "weight", "bats_throws",
             "class_year", "hometown", "high_school")


def _entry_by_name(name) -> dict:
    """The roster entry whose name matches (normalized, then last name + first
    initial when that is unambiguous), or {}."""
    if not name:
        return {}
    data = load_roster_media()
    key = _norm_name(name)
    for entry in data.values():
        if _norm_name(entry.get("name", "")) == key:
            return entry
    f, l = _name_parts(name)
    if not l:
        return {}
    hits = []
    for entry in data.values():
        ef, el = _name_parts(entry.get("name", ""))
        if el == l and ef[:1] == f[:1] and entry not in hits:
            hits.append(entry)
    return hits[0] if len(hits) == 1 else {}


def player_info(tm_id=None, name: str = "") -> dict:
    """Everything the roster site lists for a player (INFO_KEYS, "" when
    unknown): by Trackman id first, else by name -- so a freshman with no
    tracked pitches yet still gets his headshot."""
    entry = {}
    if tm_id is not None:
        entry = load_roster_media().get(str(tm_id)) or {}
    if not entry.get("photo_url"):
        entry = _entry_by_name(name) or entry
    return {k: str(entry.get(k) or "") for k in INFO_KEYS}


def bio_line(info: dict) -> str:
    """"6'2\" · 180 lbs · B/T R/R · Azusa, Calif. (South Hills HS)"."""
    home = info.get("hometown", "")
    if info.get("high_school"):
        home = f"{home} ({info['high_school']})" if home else info["high_school"]
    parts = [info.get("height", ""), info.get("weight", ""),
             f"B/T {info['bats_throws']}" if info.get("bats_throws") else "", home]
    return " · ".join(p for p in parts if p)


def player_media(batter_tm_id, name: str = "") -> dict:
    """{'jersey','photo_url'} for a batter_tm_id (falling back to `name`),
    blanks if not present."""
    info = player_info(batter_tm_id, name)
    return {"jersey": info["jersey"], "photo_url": info["photo_url"]}


def player_media_by_name(name) -> dict:
    """{'jersey','photo_url'} matched to a roster entry by name (norm + last/first
    fallback); blanks if unmatched. For HitTrax names (no trackman id)."""
    entry = _entry_by_name(name)
    return {"jersey": entry.get("jersey", ""), "photo_url": entry.get("photo_url", "")}
