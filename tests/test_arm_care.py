"""Lions Arm Care (/rehab/): Robbie's rehab tracker on PAW's sign-in, fed by
the Pitching Grid's Rehab group. Sandboxed app DB and roster, no warehouse."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pytest

from app import create_app
from app.auth.models import User
from app.data import arm_care as A
from app.data import pitching_grid as G
from app.extensions import db
from config import Config

REHAB, OTHER = 9301, 9302      # sandboxed roster pitchers


@pytest.fixture
def app(tmp_path, monkeypatch):
    from app.data import pitching_caps
    monkeypatch.setattr(pitching_caps, "lmu_pitchers", lambda *a, **k: pd.DataFrame(
        {"PitcherId": [REHAB, OTHER], "Pitcher": ["Sandbox, Sam", "Other, Ollie"]}))

    class T(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    application = create_app(T)
    with application.app_context():
        for email, role, tm in (("coach@lmu.edu", "coach", None), ("rehab@lmu.edu", "player", REHAB),
                                ("other@lmu.edu", "player", OTHER), ("r@lmu.edu", "recruit", None)):
            u = User(email=email, name=role.title(), role=role, trackman_id=tm,
                     player_type="pitcher" if tm else None)
            u.set_password("password123")
            u.mark_email_verified()
            db.session.add(u)
        db.session.commit()
        G.save_pitcher(str(REHAB), {"group": A.REHAB_GROUP})
        G.save_throws(str(REHAB), {"2026-12-29": "3x60, 2x90 (FG)", "2026-12-31": "OFF"})
    return application


class Client:
    def __init__(self, app, email):
        self.c = app.test_client()
        self.c.post("/login", data={"email": email, "password": "password123"})
        self.page = self.c.get("/rehab/")
        m = re.search(r"window.PAW_REHAB=(\{.*?\});window.GRID=(\{.*?\});</script>",
                      self.page.get_data(as_text=True))
        self.cfg, self.grid = (json.loads(m.group(1)), json.loads(m.group(2))) if m else ({}, {})

    def send(self, method, url, body=None):
        return self.c.open(url, method=method, json=body,
                           headers={"X-CSRFToken": self.cfg.get("csrf", "")})


def _checkin(**k):
    return {"player": str(REHAB), "date": "2026-12-29", "phase": "pre", "score5": 4, **k}


def test_only_coaches_and_the_rehab_pitcher_himself_get_in(app):
    assert app.test_client().get("/rehab/").status_code in (302, 401)
    assert Client(app, "other@lmu.edu").page.status_code == 403
    assert Client(app, "r@lmu.edu").page.status_code == 302
    me = Client(app, "rehab@lmu.edu")
    assert me.page.status_code == 200 and me.cfg["is_coach"] is False
    assert me.grid["order"] == [str(REHAB)]
    coach = Client(app, "coach@lmu.edu")
    assert coach.cfg["is_coach"] is True and coach.grid["order"] == [str(REHAB)]


def test_the_plan_is_the_grid_row_with_its_conditioning(app):
    g = Client(app, "rehab@lmu.edu").grid
    p = g["players"][str(REHAB)]
    assert p["full"] == "Sam Sandbox" and p["last"] == "Sandbox"
    days = {d["date"]: d for d in p["days"]}
    assert days["2026-12-29"]["throw"] == "3x60, 2x90 (FG)" and days["2026-12-29"]["tab"] == "December (2)"
    assert days["2026-12-31"]["code"] == "OFF" and days["2026-12-30"]["throw"] is None
    assert "December (2)" in g["tabs"] and len(p["days"]) == (G.END - G.START).days + 1


def test_a_pitcher_checks_in_for_himself_and_only_coaches_see_scores(app):
    me, other, coach = (Client(app, e) for e in ("rehab@lmu.edu", "other@lmu.edu", "coach@lmu.edu"))
    assert me.send("POST", "/rehab/api/checkin", _checkin()).status_code == 201
    assert me.send("POST", "/rehab/api/checkin", _checkin(score5=2)).status_code == 201
    r = me.send("POST", "/rehab/api/checkin", _checkin(phase="post", score5=3, completed=False,
                                                       notes="tight after 90"))
    assert r.status_code == 201
    assert me.c.get("/rehab/api/status").get_json() == {str(REHAB): {"2026-12-29": ["pre", "post"]}}
    assert me.c.get("/rehab/api/coach/checkins").status_code == 403
    assert other.send("POST", "/rehab/api/checkin", _checkin()).status_code in (400, 403)
    rows = coach.c.get("/rehab/api/coach/checkins").get_json()
    assert [(c["phase"], c["score"], c["completed"]) for c in rows] == [("pre", 2, None),
                                                                         ("post", 3, 0)]
    assert rows[1]["notes"] == "tight after 90"


def test_bad_check_ins_say_what_to_fix(app):
    me = Client(app, "rehab@lmu.edu")
    for body, msg in ((_checkin(score5=9), "1 to 5"), (_checkin(phase="mid"), "pre-throw"),
                      (_checkin(date="2030-01-01"), "season"), (_checkin(date="soon"), "read")):
        r = me.send("POST", "/rehab/api/checkin", body)
        assert r.status_code == 400 and msg in r.get_json()["detail"]
    r = me.c.post("/rehab/api/checkin", json=_checkin())
    assert r.status_code == 400


def test_coach_removing_a_check_in_hides_it_but_keeps_the_row(app):
    me, coach = Client(app, "rehab@lmu.edu"), Client(app, "coach@lmu.edu")
    me.send("POST", "/rehab/api/checkin", _checkin())
    cid = coach.c.get("/rehab/api/coach/checkins").get_json()[0]["id"]
    assert me.send("DELETE", f"/rehab/api/coach/checkins/{cid}").status_code == 403
    assert coach.send("DELETE", f"/rehab/api/coach/checkins/{cid}").status_code == 200
    assert coach.c.get("/rehab/api/coach/checkins").get_json() == []
    with app.app_context():
        assert db.session.get(A.ArmCheckin, cid).deleted_at is not None


def test_profiles_are_coach_kept_and_seen_only_by_that_pitcher_and_coaches(app):
    me, coach = Client(app, "rehab@lmu.edu"), Client(app, "coach@lmu.edu")
    body = {"status": "program", "injury": "Elbow", "procedure": "Non-surgical",
            "surgeryDate": "2026-11-02", "trainer": "AT", "notes": "No max intent"}
    assert me.send("PUT", f"/rehab/api/coach/profiles/{REHAB}", body).status_code == 403
    assert coach.send("PUT", f"/rehab/api/coach/profiles/{REHAB}", body).get_json() == body
    assert coach.send("PUT", f"/rehab/api/coach/profiles/{OTHER}", body).status_code == 400
    r = coach.send("PUT", f"/rehab/api/coach/profiles/{REHAB}", {**body, "surgeryDate": "x"})
    assert r.status_code == 400
    assert me.c.get("/rehab/api/profiles").get_json() == {str(REHAB): body}


def test_page_runs_robbies_app_under_the_paw_header_with_no_athlete_data(app):
    html = Client(app, "coach@lmu.edu").page.get_data(as_text=True)
    assert html.index('class="pawbar"') < html.index('class="topbar"')
    assert "__PORT_8000__" not in html and "data.js" not in html
    c = Client(app, "rehab@lmu.edu").c
    assert c.get("/rehab/app.js").status_code == 200
    assert c.get("/rehab/assets/lion-head.png").status_code == 200
    assert c.get("/rehab/data.js").status_code == 404
    src = Path(A.__file__).resolve().parents[1] / "arm_care" / "source"
    assert not (src / "data.js").exists() and not (src / "assets" / "players").exists()
    js = (src / "app.js").read_text(encoding="utf-8")
    assert "DEFAULTS" not in js and "NAMES" not in js and "surgery (" not in js.lower()


def test_hub_card_for_coaches_and_rehab_pitchers_only(app):
    for email, shown in (("coach@lmu.edu", True), ("rehab@lmu.edu", True),
                         ("other@lmu.edu", False)):
        page = Client(app, email).c.get("/pitching").get_data(as_text=True)
        assert ('href="/rehab/"' in page) is shown, email


def test_an_empty_rehab_group_still_opens_for_coaches(app):
    with app.app_context():
        G.save_pitcher(str(REHAB), {"group": "Group 1"})
    coach = Client(app, "coach@lmu.edu")
    assert coach.page.status_code == 200 and coach.grid["order"] == []
    assert Client(app, "rehab@lmu.edu").page.status_code == 403
