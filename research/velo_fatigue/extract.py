"""Pull the raw data for the velo-fatigue study into local CSVs.

Run from the PAW project root (so `.env` is picked up):

    .\\.venv\\Scripts\\python.exe research\\velo_fatigue\\extract.py

Writes two files to research/velo_fatigue/data/ (gitignored -- pitch data is
not committed):

* games_pitches.csv  -- every LMU pitch in GAMES (all pitch types, because a
  pitcher's pitch count includes off-speed), RAW: duplicates are NOT removed
  here. Dedupe happens in velo_fatigue.load_games() so the method is visible
  and testable.
* bullpen_days.csv   -- one row per (pitcher name, date) in BULLPEN with the
  pitch count, used only for days-of-rest and workload.

Read-only: SELECTs only.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.db import query_df  # noqa: E402

OUT = Path(__file__).resolve().parent / "data"

GAMES_SQL = """
SELECT PitchUID, GameID, `Date`, `Time`, GameType,
       Pitcher, PitcherId, PitcherThrows,
       PitchNo, Inning, PAofInning, PitchofPA,
       TaggedPitchType, AutoPitchType, RelSpeed
  FROM GAMES
 WHERE PitcherTeam = 'LOY_LIO'
"""

# BULLPEN is LMU-only (see app/data/bullpen.py), so no team filter.
BULLPEN_SQL = """
SELECT Pitcher, `Date`, COUNT(*) AS pitches
  FROM BULLPEN
 WHERE Pitcher IS NOT NULL AND Pitcher <> '' AND `Date` IS NOT NULL AND `Date` <> ''
 GROUP BY Pitcher, `Date`
"""


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    games = query_df(GAMES_SQL)
    games.to_csv(OUT / "games_pitches.csv", index=False)
    print(f"games_pitches.csv : {len(games):,} rows")
    pens = query_df(BULLPEN_SQL)
    pens.to_csv(OUT / "bullpen_days.csv", index=False)
    print(f"bullpen_days.csv  : {len(pens):,} rows")
    print(f"Saved to {OUT}")


if __name__ == "__main__":
    main()
