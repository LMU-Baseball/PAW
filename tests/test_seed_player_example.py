"""scripts/seed_player_example.py --apply, against a sandbox id and season
and a throwaway app DB, so it never touches the real Player Example."""
import importlib.util
import os
from datetime import date

import pytest
from sqlalchemy import text

from app.data import splash_report as SR
from app.db import get_engine

PID, SEASON = -999106, "2099/2100"


@pytest.fixture
def seed(monkeypatch):
    path = os.path.join(os.path.dirname(__file__), "..", "scripts", "seed_player_example.py")
    spec = importlib.util.spec_from_file_location("seed_player_example_t", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(SR, "DEMO_PLAYER_ID", PID)
    monkeypatch.setattr(mod, "SEASON", SEASON)
    yield mod
    with get_engine().begin() as conn:
        for t in (SR.PLANS_TABLE, SR.ENGINE_TABLE, SR.GAS_TABLE, SR.SCRIPTS_TABLE,
                  SR.SCRIPT_ROWS_TABLE, SR.PEN_TABLE, SR.MOVEMENT_TABLE, SR.READINGS_TABLE):
            conn.execute(text(f"DELETE FROM {t} WHERE player_id = :p"), {"p": PID})


def test_apply_fills_winter_history_and_program_and_a_rerun_skips(seed, tmp_path):
    from app import create_app
    from app.data import pitching_program as P
    from config import Config

    class T(Config):
        TESTING = True
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{tmp_path / 't.db'}"
    app = create_app(T)

    assert seed.main(apply=True, force=False, app=app) == 0
    winter = SR.read_pen_results(PID, SEASON, "Winter")
    assert len(winter) == 3 * len(seed.PEN)
    assert SR.read_plan(PID, SEASON, "Winter")["vision_statement"] == seed.PLAN["vision_statement"]
    history = SR.read_engine_history(PID)
    assert history.groupby("metric_key").size().min() >= 8
    with app.app_context():
        assert P.program_start(PID) is not None
        assert P.arm_feel_log(PID, P.program_start(PID), date.today())

    before = SR.query_df(f"SELECT COUNT(*) n FROM {SR.PEN_TABLE} WHERE player_id = :p",
                         {"p": PID}).iloc[0]["n"]
    assert seed.main(apply=True, force=False, app=app) == 0
    after = SR.query_df(f"SELECT COUNT(*) n FROM {SR.PEN_TABLE} WHERE player_id = :p",
                        {"p": PID}).iloc[0]["n"]
    assert after == before
