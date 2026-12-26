"""Tests for roster media loading/matching (pure + file-backed; no network)."""
import json

import pytest

from app.data import roster_media as rm


# --------------------------- name normalization ---------------------------

def test_norm_name_matches_warehouse_and_roster_forms():
    # "Last, First" (warehouse) and "First Last [suffix]" (roster) collapse equal.
    assert rm._norm_name("Carmona, Jose") == rm._norm_name("Jose Carmona Jr.")
    assert rm._norm_name("Wadas, Zach") == rm._norm_name("Zach Wadas")
    assert rm._norm_name("Ghiorso, DJ") == rm._norm_name("DJ Ghiorso")


def test_norm_name_distinguishes_different_people():
    assert rm._norm_name("Malone, Noah") != rm._norm_name("Mhoon, Andrew")


def test_norm_name_blank():
    assert rm._norm_name("") == ""


def test_name_parts_last_first_initial():
    # nickname fallback key = (last, first-initial); nicknames share it.
    assert rm._name_parts("Champion, Matthew") == ("matthew", "champion")
    assert rm._name_parts("Matt Champion")[1] == "champion"
    assert rm._name_parts("Champion, Matthew")[0][:1] == rm._name_parts("Matt Champion")[0][:1]
    assert rm._name_parts("Klosek, Richard")[1] == rm._name_parts("Richie Klosek")[1]


# --------------------------- file-backed loader ---------------------------

@pytest.fixture
def media_file(tmp_path, monkeypatch):
    data = {"806253": {"jersey": "34",
                       "photo_url": "https://x/Zach_Wadas.jpg?width=360",
                       "name": "Zach Wadas"}}
    path = tmp_path / "roster_media.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(rm, "media_path", lambda: str(path))
    monkeypatch.setattr(rm, "_cache", None)  # bypass any cached load
    return path


def test_player_media_returns_entry(media_file):
    m = rm.player_media(806253)
    assert m == {"jersey": "34", "photo_url": "https://x/Zach_Wadas.jpg?width=360"}


def test_player_media_unknown_id_is_blank(media_file):
    assert rm.player_media(999999) == {"jersey": "", "photo_url": ""}


def test_load_roster_media_missing_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "media_path", lambda: str(tmp_path / "nope.json"))
    monkeypatch.setattr(rm, "_cache", None)
    assert rm.load_roster_media(force=True) == {}


# --------------------------- profile merge --------------------------------

def test_player_profile_merges_media(monkeypatch):
    # hitting_caps.player_profile pulls name/bats from GAMES (query_df), class
    # year/position from hitting._roster_lookup, and photo/jersey from
    # roster_media.player_info, then merges all three into one profile dict.
    # player_profile binds these three names into the hitting_caps namespace at
    # import time (`from ... import`), so they must be patched there to take
    # effect.
    from app.data import hitting_caps
    import pandas as pd
    monkeypatch.setattr("app.data.hitting_caps.query_df",
                        lambda *a, **k: pd.DataFrame(
                            [{"Batter": "Wadas, Zach", "BatterSide": "Left"}]))
    monkeypatch.setattr("app.data.hitting_caps._roster_lookup",
                        lambda n: ("Junior", "OF/1B"))
    monkeypatch.setattr("app.data.hitting_caps.player_info",
                        lambda b, name="": {**{k: "" for k in rm.INFO_KEYS},
                                            "jersey": "34", "photo_url": "https://x/w.jpg"})
    prof = hitting_caps.player_profile(806253)
    # all three sources merged into one profile dict
    assert prof["name"] == "Wadas, Zach"
    assert prof["bats"] == "Left"
    assert prof["class_year"] == "Junior"
    assert prof["position"] == "OF/1B"
    assert prof["photo"] == "https://x/w.jpg"
    assert prof["jersey"] == "34"


# --------------------------- roster scrape: players + collisions ----------

def test_lmu_players_includes_pitchers():
    from scripts import scrape_roster_media as s
    players = s.lmu_players()
    assert players and len(players[0]) == 3  # (id, name, n_pitches)
    names = {n for _, n, _ in players}
    # A known LMU pitcher name is present in the union (not hitters-only).
    assert any("Bender" in n for n in names)


def test_build_media_prefers_dominant_identity():
    from scripts import scrape_roster_media as s
    cards = [
        {"name": "Zach Bender", "jersey": "42", "photo_url": "bender.jpg"},
        {"name": "Noah Malone", "jersey": "4", "photo_url": "malone.jpg"},
    ]
    # Same raw id 832473 claimed by a 1-pitch Malone stray AND the full Bender pitcher.
    players = [(832473, "Malone, Noah", 1), (832473, "Bender, Zachary", 500),
               (832474, "Malone, Noah", 300)]
    media, _, _ = s.build_media(players, cards)
    assert media["832473"]["name"] == "Zach Bender"   # dominant identity won
    assert media["832473"]["jersey"] == "42"
    assert media["832474"]["name"] == "Noah Malone"


def test_build_media_unmatched_dominant_does_not_inherit_stray_face():
    # An id whose DOMINANT identity has no roster card must stay unmatched, even
    # when a lighter colliding identity on the same id does match a card.
    from scripts import scrape_roster_media as s
    cards = [{"name": "Noah Malone", "jersey": "4", "photo_url": "malone.jpg"}]
    players = [(900001, "Malone, Noah", 1),          # light, matches a card
               (900001, "Nomatch, Ghost", 500)]      # dominant, no card
    media, _, _ = s.build_media(players, cards)
    assert "900001" not in media  # did NOT inherit Malone's face


def test_player_media_by_name(monkeypatch):
    from app.data import roster_media
    monkeypatch.setattr(roster_media, "load_roster_media", lambda: {
        "813709": {"jersey": "27", "photo_url": "u.jpg", "name": "Tanner Warady"},
    })
    got = roster_media.player_media_by_name("Tanner Warady")
    assert got["jersey"] == "27" and got["photo_url"] == "u.jpg"
    # unmatched -> blanks
    assert roster_media.player_media_by_name("Nobody Here") == {"jersey": "", "photo_url": ""}
    assert roster_media.player_media_by_name("") == {"jersey": "", "photo_url": ""}


# ------------------------- player info + name fallback -------------------------

@pytest.fixture
def info_file(tmp_path, monkeypatch):
    data = {
        "806253": {"jersey": "34", "photo_url": "https://x/Zach_Wadas.jpg",
                   "name": "Zach Wadas", "height": "6'1\"", "weight": "190 lbs",
                   "bats_throws": "R/R", "hometown": "Austin, Texas",
                   "high_school": "Westlake HS", "class_year": "Sr.", "position": "OF"},
        "1000162114": {"jersey": "46", "photo_url": "https://x/Ryan_Bresaw_HS.jpg",
                       "name": "Ryan Bresaw", "position": "RHP"},
        "roster:Matt Moreno": {"jersey": "0", "photo_url": "https://x/Matt_Moreno_HS.jpg",
                               "name": "Matt Moreno"},
    }
    path = tmp_path / "roster_media.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(rm, "media_path", lambda: str(path))
    monkeypatch.setattr(rm, "_cache", None)
    return path


def test_player_info_by_id_then_by_name(info_file):
    assert rm.player_info(806253)["high_school"] == "Westlake HS"
    # a placeholder / untracked id falls back to the name
    assert rm.player_info(-12, "Bresaw, Ryan")["jersey"] == "46"
    # nickname on the site, full name in PAW
    assert rm.player_info(None, "Matthew Moreno")["photo_url"].endswith("Matt_Moreno_HS.jpg")
    assert rm.player_info(None, "Nobody Here") == {k: "" for k in rm.INFO_KEYS}


def test_player_media_keeps_its_two_keys(info_file):
    assert rm.player_media(-1, "Ryan Bresaw") == {"jersey": "46",
                                                  "photo_url": "https://x/Ryan_Bresaw_HS.jpg"}


def test_bio_line(info_file):
    assert rm.bio_line(rm.player_info(806253)) == \
        "6'1\" · 190 lbs · B/T R/R · Austin, Texas (Westlake HS)"
    assert rm.bio_line(rm.player_info(None, "Nobody")) == ""


# --------------------- December 2026 site redesign (Nuxt) ------------------

def _nuxt_page():
    """A tiny copy of the redesigned roster page's embedded data: values point
    at other list entries by index, the way the real page does."""
    data = [
        {"roster": 1},                                         # 0
        [2],                                                   # 1
        {"id": 3, "player": 4, "jersey_number": 5, "jersey_number_label": 6,   # 2
         "photo": 7, "player_position": 9, "class_level": 11, "height_feet": 13,
         "height_inches": 14, "weight": 15, "profile_field_values": 16},
        9442,                                                  # 3
        {"full_name": 19, "slug": 20, "hometown": 21, "high_school": 22},       # 4
        0, "0",                                                # 5, 6
        {"url": 23, "srcset": 8},                              # 7
        "https://x/rs:fit:480/a.jpg 480w, https://x/rs:fit:768/a.jpg 768w",     # 8
        {"abbreviation": 10}, "INF/RHP",                       # 9, 10
        {"abbreviation": 12}, "Jr.",                           # 11, 12
        6, 2, 180,                                             # 13, 14, 15
        [17], {"profile_field": 18, "value": 24}, {"name": "B/T"},             # 16-18
        "Matt Moreno", "matt-moreno", "Azusa, Calif.", "South Hills HS",        # 19-22
        "https://x/rs:fit:1980/a.jpg", "R/R",                  # 23, 24
    ]
    return f'<html><script type="application/json" id="__NUXT_DATA__">{json.dumps(data)}</script></html>'


def test_scrape_reads_the_redesigned_roster_page():
    from scripts import scrape_roster_media as s
    cards = s.scrape_roster(_nuxt_page())
    assert cards == [{
        "name": "Matt Moreno", "jersey": "0", "photo_url": "https://x/rs:fit:480/a.jpg",
        "slug": "matt-moreno", "position": "INF/RHP", "height": "6'2\"",
        "weight": "180 lbs", "bats_throws": "R/R", "class_year": "Jr.",
        "hometown": "Azusa, Calif.", "high_school": "South Hills HS"}]


def test_photos_are_saved_into_paw_and_bad_downloads_left_blank(tmp_path):
    from scripts import scrape_roster_media as s
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1200, 1500), "red").save(buf, "JPEG")
    jpg = buf.getvalue()
    cards = [{"name": "Matt Moreno", "slug": "matt-moreno", "photo_url": "https://x/a.jpg"},
             {"name": "No Image", "slug": "no-image", "photo_url": "https://x/b.jpg"},
             {"name": "Down", "slug": "down", "photo_url": "https://x/c.jpg"}]

    def fetch(url):
        if url.endswith("c.jpg"):
            raise OSError("404")
        return jpg if url.endswith("a.jpg") else b"<html>not found</html>"

    assert s.save_photos(cards, fetch=fetch, photo_dir=str(tmp_path)) == 1
    assert cards[0]["photo_url"] == "/static/roster/matt-moreno.jpg"
    with Image.open(tmp_path / "matt-moreno.jpg") as saved:
        assert saved.size == (480, 600)
    assert cards[1]["photo_url"] == "" and cards[2]["photo_url"] == ""


def test_merge_keeps_alumni_but_drops_their_dead_photo_links():
    from scripts import scrape_roster_media as s
    old = {"1": {"name": "Alum", "photo_url": "https://d2vhz6gv4pigvw.cloudfront.net/a.jpg"},
           "2": {"name": "Saved", "photo_url": "/static/roster/saved.jpg"},
           "roster:Gone": {"name": "Gone", "photo_url": "/static/roster/gone.jpg"}}
    new = {"3": {"name": "New", "photo_url": "/static/roster/new.jpg"}}
    merged = s.merge_media(old, new)
    assert merged["1"]["photo_url"] == "" and merged["1"]["name"] == "Alum"
    assert merged["2"]["photo_url"] == "/static/roster/saved.jpg"
    assert "roster:Gone" not in merged and merged["3"] == new["3"]
    assert old["1"]["photo_url"].startswith("https://")


def test_reports_inline_a_saved_headshot_without_the_network():
    from app.reports import dark_report as D
    uri = D.photo_uri("/static/reports/lion.png")
    assert uri.startswith("data:image/png;base64,")
    assert D.photo_uri("/static/../config.py") == ""


def test_past_seasons_fill_in_players_who_left_the_roster(monkeypatch):
    from datetime import date
    from scripts import scrape_roster_media as s
    pages = {f"{s.ROSTER_URL}/season/2026": "2026", f"{s.ROSTER_URL}/season/2025": "2025"}
    cards = {"2026": [{"name": "Tanner Warady", "photo_url": "https://x/t26.jpg"},
                      {"name": "Still Here", "photo_url": "https://x/s26.jpg"}],
             "2025": [{"name": "Tanner Warady", "photo_url": "https://x/t25.jpg"},
                      {"name": "No Tracking", "photo_url": "https://x/n25.jpg"}]}

    def fetch(url):
        if url not in pages:
            raise OSError("404")
        return pages[url]

    monkeypatch.setattr(s, "scrape_roster", lambda html: [dict(c) for c in cards[html]])
    players = [(1, "Warady, Tanner", 50), (2, "Here, Still", 50)]
    out = s.past_media(players, [{"name": "Still Here"}], fetch_html=fetch,
                       today=date(2026, 12, 22))
    assert out == {"1": {"name": "Tanner Warady", "photo_url": "https://x/t26.jpg"}}
