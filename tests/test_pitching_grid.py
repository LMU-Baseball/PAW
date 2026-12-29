"""The Pitching Grid (2026-12-28): Sean's page served by PAW, its storage,
who may change it, and how its cells become Built on the Bluff Week Plan
days. Throwaway SQLite app DB; the season roster is stubbed, so no shared
database is read or written."""
import json
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from app import create_app
from app.auth.models import User
from app.data import pitching_grid as G
from app.data import pitching_program as P
from app.extensions import db
from config import Config

PID = 9301          # a sandboxed roster pitcher
PAGE = Path(__file__).resolve().parents[1] / "app" / "pitching_grid" / "source" / "index.html"
HARNESS = Path(__file__).resolve().parent / "js" / "pitching_grid_rules.js"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("PAW_MAIL_BACKEND", raising=False)
    from app.data import pitching_caps
    monkeypatch.setattr(pitching_caps, "lmu_pitchers", lambda *a, **k: pd.DataFrame(
        {"PitcherId": [PID, -9302], "Pitcher": ["Sandbox, Sam", "Placeholder, Pat"]}))

    class T(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    application = create_app(T)
    with application.app_context():
        for email, role in (("coach@lmu.edu", "coach"), ("p@lmu.edu", "player"),
                            ("r@lmu.edu", "recruit")):
            u = User(email=email, name=role.title(), role=role,
                     trackman_id=PID if role == "player" else None,
                     player_type="pitcher" if role == "player" else None)
            u.set_password("password123")
            u.mark_email_verified()
            db.session.add(u)
        db.session.commit()
    return application


@pytest.fixture
def ctx(app):
    with app.app_context():
        yield app


class Client:
    def __init__(self, app, email):
        self.c = app.test_client()
        self.c.post("/login", data={"email": email, "password": "password123"})
        self.page = self.c.get("/pitching-grid/")
        cfg = re.search(rb"window.PAW_GRID=(\{.*?\});", self.page.data)
        self.cfg = json.loads(cfg.group(1)) if cfg else {}

    def post(self, url, body, csrf=True):
        return self.c.post(url, json=body,
                           headers={"X-CSRFToken": self.cfg.get("csrf", "")} if csrf else {})


# ------------------------------- the rules ---------------------------------

def test_code_words_set_the_intensity_last_match_wins():
    assert [G.level(t) for t in ("", "Low", "Mod", "High 2-32", "Pen 1-16", "Game 2-32",
                                 "NO THROW", "OFF", "Avail", "Rehab 60 ft", "Long Toss")] == \
        ["", "LOW", "MOD", "HIGH", "HIGH", "HIGH", "LOW", "OFF", "AVAIL", "N/A", "HIGH"]
    assert G.pitches("High 3-45") == 45 and G.pitches("Mod") == 0 and G.pitches("High-4x") == 0


def test_conditioning_follows_the_throwing_schedule():
    mon = date(2026, 12, 7)
    cells = {(mon + timedelta(days=i)).isoformat(): t for i, t in enumerate(
        ["Mod", "High 2-32", "Low", "Mod", "Pen 3-45", "Low", "OFF"])}
    codes = G.compute(cells)
    assert [codes[k] for k in sorted(cells)] == [
        # No Speed day yet in the last six, so the Primers carry the +MIN flys.
        "PRIMER+MIN", "FLUSH", "RECOVERY", "PRIMER+MIN", "FLUSH LONG", "RECOVERY LONG", "OFF"]
    assert G.rx("FLUSH LONG", mon) == "FLUSH: bike 15 min easy after throwing"
    assert G.lift_of(date(2027, 2, 1)) == "Heavy" and G.lift_of(mon) == ""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's own code")
def test_python_rules_match_the_grid_pages_own_javascript(tmp_path):
    """The Week Plan must say what the grid says. Runs the conditioning code
    straight out of Sean's page, so a new version of the page that changes
    a rule fails here until the Python copy is changed to match."""
    import random
    words = ["Low", "Mod", "High 1-16", "High 2-32", "High 3-45", "Pen 1-16", "Game 2-32",
             "Live AB 2-32", "NO THROW", "OFF", "Long Toss", "Avail", "Rehab 60 ft", "Sick",
             "Pen 2-30", "High 4-60", "Travel", "PT", "Rest", "", "", ""]
    rnd = random.Random(12)
    sched = {}
    for p in range(25):
        cells, d = {}, G.START
        while d <= G.END:
            w = rnd.choice(words)
            if w:
                cells[d.isoformat()] = w
            d += timedelta(days=1)
        sched[f"p{p}"] = cells
    src = tmp_path / "s.json"
    src.write_text(json.dumps(sched), encoding="utf-8")
    out = subprocess.run(["node", str(HARNESS), str(PAGE), str(src)], capture_output=True,
                         text=True, encoding="utf-8", check=True).stdout
    js = json.loads(out)
    for p, cells in sched.items():
        codes = G.compute(cells)
        assert {k: v for k, v in codes.items() if v} == {k: v[0] for k, v in js[p].items()}
        for k, (code, rx, lift) in js[p].items():
            d = date.fromisoformat(k)
            assert (G.rx(code, d), G.lift_of(d)) == (rx, lift), k


# --------------------------- into the Week Plan ----------------------------

def test_grid_cells_become_week_plan_days(ctx):
    mon = date(2026, 12, 7)
    G.save_throws(str(PID), {mon.isoformat(): "Mod", (mon + timedelta(days=1)).isoformat():
                             "High 2-32", (mon + timedelta(days=2)).isoformat(): "Low",
                             (mon + timedelta(days=3)).isoformat(): "Rehab 60 ft",
                             (mon + timedelta(days=6)).isoformat(): "OFF"})
    days = P.read_days(PID, mon, mon + timedelta(days=6))
    assert {k: d["template"] for k, d in days.items()} == {
        mon.isoformat(): "Moderate", (mon + timedelta(days=1)).isoformat(): "High",
        (mon + timedelta(days=2)).isoformat(): "Recovery",
        (mon + timedelta(days=3)).isoformat(): "Rehab / special",
        (mon + timedelta(days=6)).isoformat(): "Off"}
    tue = days[(mon + timedelta(days=1)).isoformat()]
    assert tue["note"] == "High 2-32" and tue["week_type"] == G.GRID_WEEK_TYPE
    assert tue["work"] == ["FLUSH: bike 10 min easy after throwing"]
    assert days[(mon + timedelta(days=6)).isoformat()]["work"] == []
    assert P.checklist(PID, mon + timedelta(days=3))["kind"] == "special"


def test_editing_a_cell_updates_its_neighbours_and_clearing_removes_only_grid_days(ctx):
    mon = date(2026, 12, 7)
    P.build_program(PID, mon + timedelta(weeks=1), 1)          # planned another way
    G.save_throws(str(PID), {mon.isoformat(): "Mod"})
    assert P.read_days(PID, mon, mon)[mon.isoformat()]["work"][0].startswith("SPEED")
    G.save_throws(str(PID), {(mon + timedelta(days=1)).isoformat(): "Pen 1-16"})
    assert P.read_days(PID, mon, mon)[mon.isoformat()]["work"][0].startswith("PRIMER")
    P.toggle_box(PID, mon, "work-x")
    G.save_throws(str(PID), {mon.isoformat(): ""})
    assert mon.isoformat() not in P.read_days(PID, mon, mon)
    assert P.read_log(PID, mon)["checks"] == {"work-x"}          # ticks stay
    assert len(P.read_days(PID, mon + timedelta(weeks=1), mon + timedelta(days=13))) == 7


def test_a_low_arm_feel_survives_a_grid_resync(ctx):
    tue = date(2026, 12, 8)
    G.save_throws(str(PID), {tue.isoformat(): "High 2-32"})
    assert P.set_arm_feel(PID, tue, 1) == "High"
    G.save_throws(str(PID), {(tue + timedelta(days=1)).isoformat(): "Low"})
    assert P.read_days(PID, tue, tue)[tue.isoformat()]["template"] == "Recovery"


def test_rows_added_by_name_show_on_the_grid_but_feed_no_week_plan(ctx):
    G.save_pitcher("walk-on-x1", {"name": "Walk On", "group": "Rehab"})
    G.save_throws("walk-on-x1", {"2026-12-08": "High"})
    assert {p["id"]: p["group"] for p in G.pitchers()} == {
        str(PID): None, "-9302": None, "walk-on-x1": "Rehab"}
    assert G.sync_week_plan("walk-on-x1") == 0
    with pytest.raises(ValueError):
        G.save_throws(str(PID), {"2025-01-01": "Mod"})            # outside the season


# ------------------------------- the routes --------------------------------

def test_everyone_signed_in_sees_the_grid_only_coaches_change_it(app):
    assert app.test_client().get("/pitching-grid/").status_code in (302, 401)
    player = Client(app, "p@lmu.edu")
    assert player.page.status_code == 200
    html = player.page.get_data(as_text=True)
    assert "Pitching <em>Grid</em>" in html and "/pitching-grid/paw-bridge.js" in html
    assert html.index("paw-bridge.js") < html.index("claude.use('db')")
    assert player.cfg["can_write"] is False
    assert player.c.get("/pitching-grid/lion.png").status_code == 200
    assert player.c.get("/pitching-grid/index.html").status_code == 404
    state = player.c.get("/pitching-grid/api/state").get_json()
    assert [p["name"] for p in state["pitchers"]] == ["Sandbox", "Placeholder"]
    assert player.post("/pitching-grid/api/throws",
                       {"id": str(PID), "d": {"2026-12-08": "High"}}).status_code == 403
    coach = Client(app, "coach@lmu.edu")
    assert coach.cfg["can_write"] is True
    assert coach.post("/pitching-grid/api/throws", {"id": str(PID), "d": {"2026-12-08": "High"}},
                      csrf=False).status_code == 400
    assert coach.post("/pitching-grid/api/throws",
                      {"id": str(PID), "d": {"2026-12-08": "High 2-32"}}).status_code == 200
    assert coach.post("/pitching-grid/api/events", {"d": {"2026-12-08": "UCLA"}}).status_code == 200
    r = coach.post("/pitching-grid/api/pitchers", {"id": str(PID), "group": "Group 2"})
    assert r.get_json()["group"] == "Group 2"
    state = player.c.get("/pitching-grid/api/state").get_json()
    assert state["throws"] == {str(PID): {"2026-12-08": "High 2-32"}}
    assert state["events"] == {"2026-12-08": "UCLA"}
    with app.app_context():
        assert P.read_days(PID, "2026-12-08", "2026-12-08")["2026-12-08"]["template"] == "High"


def test_recruits_cannot_open_the_grid(app):
    r = Client(app, "r@lmu.edu").page
    assert r.status_code == 302 and "/forge" in r.headers["Location"]


def test_rows_show_last_names_with_an_initial_only_for_shared_last_names():
    everyone = ["Moreno, Matthew", "Moreno, Luis", "Giesen, Corbin"]
    assert [G.grid_name(n, everyone) for n in everyone] == ["Moreno M.", "Moreno L.", "Giesen"]


def test_the_grid_sits_under_the_paw_header(app):
    html = Client(app, "p@lmu.edu").page.get_data(as_text=True)
    bar = html.index('class="pawbar"')
    assert html.index("<body>") < bar < html.index("<header>")
    assert 'href="/pitching">← Pitching</a>' in html and "Log out" in html
    assert 'class="btn" href' not in html and 'class="pawbar-back pawbar-home"' not in html


def _hub_titles(app, email):
    page = Client(app, email).c.get("/pitching").get_data(as_text=True)
    return re.findall(r'class="module"[^>]*>\s*<h3>([^<]+)</h3>', page)


def test_pitching_hub_has_the_grid_for_everyone_first_on_the_bottom_row(app):
    for email in ("p@lmu.edu", "coach@lmu.edu"):
        titles = _hub_titles(app, email)
        at = titles.index("Pitching Grid")
        assert at % 3 == 0 and at >= len(titles) - 3, titles


def test_pitching_hub_cards_grid_for_all_iron_den_for_coaches(app):
    player = Client(app, "p@lmu.edu").c.get("/pitching").get_data(as_text=True)
    coach = Client(app, "coach@lmu.edu").c.get("/pitching").get_data(as_text=True)
    assert "/pitching-grid/" in player and "/pitching-grid/" in coach
    assert "/iron-den/" not in player and "/iron-den/" in coach
    assert "proposed" not in coach.lower() and "Not approved" not in coach


def test_iron_den_is_coach_only_under_the_paw_header(app):
    assert Client(app, "p@lmu.edu").c.get("/iron-den/").status_code == 403
    c = Client(app, "coach@lmu.edu").c
    page = c.get("/iron-den/").get_data(as_text=True)
    assert page.startswith("<!DOCTYPE html>") and "The Iron Den" in page
    assert "Not approved" not in page and "(proposed)" not in page
    body = page[page.index("<body"):]
    assert body.index('class="pawbar"') < body.index("The Iron Den")
    assert 'href="/pitching">← Pitching</a>' in page
    assert 'href="#home">Iron Den home</a>' in page
    assert c.get("/iron-den/banner6.mp4").status_code == 200
    assert c.get("/iron-den/index.html").status_code == 404
