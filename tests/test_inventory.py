"""Inventory page: coaches add, edit and delete rows; players never see the
grid; a save never deletes a row the coach didn't have loaded. Throwaway
SQLite app DB."""
import pytest
from flask_login import login_user

from app import create_app
from app.auth.models import User
from app.data import inventory as I
from app.extensions import db
from config import Config


@pytest.fixture
def server(tmp_path):
    class T(Config):
        TESTING = True
        WTF_CSRF_ENABLED = False
        SECRET_KEY = "test-secret"
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    app = create_app(T)
    with app.app_context():
        for email, role in (("coach@lmu.edu", "coach"), ("p@lmu.edu", "player")):
            u = User(email=email, name=role.title(), role=role)
            u.set_password("password123")
            db.session.add(u)
        db.session.commit()
    return app


def _user(email):
    return User.query.filter_by(email=email).one()


def _row(item, qty=None, condition=None, needed=None, rid=None):
    return {"id": rid, "item": item, "qty": qty, "condition": condition, "qty_needed": needed}


def test_save_adds_edits_and_deletes(server):
    with server.app_context():
        I.save_items([_row("Baseballs (white)", 120, "Good", 200),
                      _row("Weighted balls", 24, "Fair", 24)], [], updated_by=1)
        rows = I.list_items()
        assert [r["item"] for r in rows] == ["Baseballs (white)", "Weighted balls"]
        balls, weighted = rows
        balls["qty"], balls["condition"] = 150, "New"
        result = I.save_items([balls, _row("Plyo wall", 1, "Poor", 1)],
                              [balls["id"], weighted["id"]])
        assert result == {"added": 1, "changed": 1, "removed": 1}
        rows = {r["item"]: r for r in I.list_items()}
        assert set(rows) == {"Baseballs (white)", "Plyo wall"}
        assert rows["Baseballs (white)"]["qty"] == 150
        assert rows["Baseballs (white)"]["condition"] == "New"


def test_values_are_cleaned_and_blank_rows_skipped(server):
    with server.app_context():
        I.save_items([_row("  Bucket   lids ", "7.6", "Broken", -3),
                      _row("", 5), _row("   ")], [])
        (row,) = I.list_items()
        assert row == {"id": row["id"], "item": "Bucket lids", "qty": 8,
                       "condition": None, "qty_needed": 0}


def test_blanking_a_saved_row_keeps_it(server):
    with server.app_context():
        I.save_items([_row("Rosin", 4)], [])
        (row,) = I.list_items()
        I.save_items([_row("", 9, rid=row["id"])], [row["id"]])
        assert I.list_items() == [row]


def test_a_row_another_coach_added_meanwhile_survives(server):
    with server.app_context():
        I.save_items([_row("Rosin", 4)], [])
        mine = I.list_items()
        I.save_items(mine + [_row("Sunflower seeds", 10)], [r["id"] for r in mine])
        I.save_items(mine, [r["id"] for r in mine])
        assert {r["item"] for r in I.list_items()} == {"Rosin", "Sunflower seeds"}


def test_create_all_is_idempotent_and_keeps_rows(server):
    with server.app_context():
        I.save_items([_row("Rosin", 4)], [])
        db.create_all()
        db.create_all()
        assert [r["item"] for r in I.list_items()] == ["Rosin"]


def test_route_registered_and_requires_login(server):
    rv = server.test_client().get("/dash/inventory/")
    assert rv.status_code == 302 and "/login" in rv.headers["Location"]


def _layout_for(server, email):
    from app.dashboards.inventory import layout
    with server.app_context():
        with server.test_request_context("/dash/inventory/"):
            login_user(_user(email))
            return str(layout.serve_layout())


def test_coach_gets_grid_and_controls_player_does_not(server):
    with server.app_context():
        I.save_items([_row("Rosin", 4)], [])
    coach = _layout_for(server, "coach@lmu.edu")
    assert "inv-grid" in coach and "inv-save" in coach and "inv-add" in coach
    assert "Rosin" in coach
    player = _layout_for(server, "p@lmu.edu")
    assert "inv-grid" not in player and "Rosin" not in player
    assert "Inventory is for coaches." in player


def test_inventory_card_on_pitching_hub_for_coaches_only(server):
    def hub(email):
        c = server.test_client()
        c.post("/login", data={"email": email, "password": "password123"})
        return c.get("/pitching").data
    assert b"/dash/inventory/" in hub("coach@lmu.edu")
    assert b"/dash/inventory/" not in hub("p@lmu.edu")
