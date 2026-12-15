"""Built on the Bluff storage layer: coach-editable per-pitcher development plan.

Migrated from the "PD PLANS - Pitching" Google Sheet (one tab per pitcher per
training cycle: Fall/Winter/Spring, three times a season). Everything here is
keyed by (player_id, season_label, cycle) -- season_label is the existing
academic-year label (`app.data.seasons`, e.g. "2025/2026"); cycle is one of
CYCLES below. Six small tables, one per section of the page; all follow
`app.data.velo_board`'s exact idiom: `CREATE TABLE IF NOT EXISTS` with an
explicit composite PRIMARY KEY, `INSERT ... ON DUPLICATE KEY UPDATE` upserts,
the pooled RDS engine, `ensure_tables()` called lazily (never at import time).

`splash_gas_station` holds a variable number of rows per key (a coach can
add/delete rows in the UI), persisted by full REPLACE (delete-then-insert)
rather than upsert-by-row -- upserting by row_num would leave stale rows
behind whenever a row is deleted in the UI. There's no history concept for
Gas Station (just "what's the current exercise list"), so losing a removed
row is fine.

`splash_pen_results` is also variable-row, but a coach removing an old pen
result IS a real, permanent-feeling loss (it's the raw data behind the
Script Pen Results trend graph) -- so unlike Gas Station, it's never hard-
deleted. Each reading has a stable surrogate `id` and an `active` flag;
`save_pen_results` soft-deletes (active=0) whatever the coach removed from
the table instead of dropping it, and `restore_pen_result` flips one back.
`pen_number` (that script's Nth active pen entry, ordered by date -- the
trend chart's x-axis until 2026-09-16, now plots by `pen_date` directly
instead) is derived at read time from each script's active rows, not
stored -- storing it as an identity column made a row's "identity" shift
every time a sibling row was deleted, which is what made safe soft-
delete/restore impossible before this.

The other four tables (splash_plans, splash_engine_readings, splash_scripts,
splash_script_rows) have a fixed row shape (a fixed metric/script/pitch-slot
count, or a single row per key) and are upserted by that fixed key instead.
"""
from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import text

from app.db import get_engine, query_df

CYCLES: tuple[str, ...] = ("Fall", "Winter", "Spring")

PLANS_TABLE = "splash_plans"
# Superseded by READINGS_TABLE (2026-09-10 planning session -- one Base/Now
# pair per metric couldn't represent the every-2-week reassessment cadence
# coaches actually use). Left in _ALL_DDL/ensure_tables so a pre-existing
# deployment doesn't error, but no code reads or writes it anymore -- same
# "known dead table" status as GAMES_v1/v2 (see docs/DATABASE.md). Its rows
# were migrated into READINGS_TABLE by scripts/migrate_splash_engine_history.py.
ENGINE_TABLE = "splash_engine_metrics"
READINGS_TABLE = "splash_engine_readings"
# Dated, append-only log of every Building the Engine change (2026-10-24,
# Brad: the Player Performance Council page charts strength/ROM over time off
# Built on the Bluff's own entries). ENGINE_TABLE stays the page's one
# editable Base/Now row per metric; each Save that changes a metric's Base or
# Now also appends that metric's new pair here with recorded_at (UTC), so
# nothing about how Built on the Bluff reads or saves changes. Kept separate
# from READINGS_TABLE on purpose: that table's dates came partly from
# scripts/migrate_splash_engine_history.py's 14-day guess, not real entries.
HISTORY_TABLE = "splash_engine_history"
GAS_TABLE = "splash_gas_station"
SCRIPTS_TABLE = "splash_scripts"
SCRIPT_ROWS_TABLE = "splash_script_rows"
SCRIPT_TEMPLATES_TABLE = "splash_script_templates"
PEN_TABLE = "splash_pen_results"
MOVEMENT_TABLE = "splash_movement"
DRILL_CATALOG_TABLE = "splash_drill_catalog"
VIDEOS_TABLE = "splash_videos"

# Video categories for the titled-link library (2026-09-10 planning
# session): Recovery Protocols and Gas Station each get their own shared
# list, coach-managed, shown to every player rather than curated per plan
# (matches "Brad to add to database as named links" -- an admin action, not
# a per-player one). "Drills" added 2026-09-22 -- titled links for the Feet
# Set/Feet Moving/Work Day drill catalog (see FEET_DRILL_OPTIONS): a video's
# `title` is matched against a plan's selected drill names the same way a
# Gas Station video's title is matched against `exercise` (tables.py's
# `gas_station_table`), so `layout._drill_section` can render a drill as a
# clickable link when the coach has added one.
VIDEO_CATEGORIES: tuple[str, ...] = ("Recovery", "Gas Station", "Drills")

# Drill sub-categories WITHIN the Gas Station bucket only (2026-09-16
# meeting) -- layered on top of VIDEO_CATEGORIES's "Gas Station" bucket,
# not a replacement for it: a Gas Station video still has category="Gas
# Station" (which upload form/list_videos it belongs to) AND, separately,
# one of these as drill_category (which filter tab it shows under).
# Recovery Protocols is unaffected -- it's a short flat list, no filter
# needed. "Bulletproof" is a real category with no videos uploaded yet as
# of 2026-09-16, same as any other -- not special-cased.
GAS_STATION_DRILL_CATEGORIES: tuple[str, ...] = (
    "Elbow Strength", "Rehab", "Rotator Cuff", "Scap Stability",
    "Shoulder Mobility", "Bulletproof",
)

# Video bytes are stored as a DB BLOB for now (splash_videos.data) rather
# than on local disk -- this app is still on Render's free tier, whose disk
# is ephemeral and wiped on every redeploy (this repo auto-deploys on every
# push to main), and has no S3 write access today. Revisit once the AWS
# Lightsail migration lands a real persistent disk (see memory). Capped
# per-file to keep a handful of drill/recovery clips from bloating the RDS
# instance.
MAX_VIDEO_BYTES = 150 * 1024 * 1024  # 150 MB

N_SCRIPTS = 6
# Fixed size (2026-09-23, Brad: the elastic auto-growth he'd asked for
# belongs on the Pen Results/Movement Log tables instead -- "not the script
# itself (that can stay fixed)"; see `tables._elastic_pad` and its matching
# clientside callbacks in `callbacks.py` for where it actually lives now).
N_SCRIPT_ROWS = 12

# A script's type (2026-09-16 coaches' meeting) drives what the Pen Results
# "value" % on that script actually means and whether pitch-design's
# movement plot applies to it -- see `app.dashboards.splash_report.tables`'s
# script_card for the dropdown. Blank ("") is a valid, unset default, same
# as goal/measurable.
SCRIPT_TYPES: tuple[str, ...] = ("Velo", "Pitch Design", "Execution")

# "Player Example" (2026-10-04, Brad): a made-up pitcher coaches can show
# recruits and test on, listed ONLY on the Built on the Bluff page. Its id is
# far below the roster placeholder range (-roster_id), so nothing that lists
# real pitchers (GAMES / lmu_roster) can ever pick it up. It has no Trackman
# data, so its profile card and KPI tiles come from these constants; its
# plan/scripts/pen results live in the splash_* tables like any player's
# (seeded by scripts/seed_player_example.py), so it stays editable.
DEMO_PLAYER_ID = -9001
DEMO_PLAYER_NAME = "Player Example"
DEMO_PROFILE = {"name": DEMO_PLAYER_NAME, "class_year": "Jr.", "position": "RHP",
                "throws": "Right", "jersey": "00", "photo": ""}
DEMO_KPIS = {"appearances": "11", "ip": "34.2", "k_pct": "27.8%",
             "bb_pct": "7.9%", "barrel_pct": "4.6%"}


def is_demo_player(player_id) -> bool:
    return player_id is not None and int(player_id) == DEMO_PLAYER_ID


STRENGTH_METRICS: tuple[str, ...] = ("IR", "ER", "Scaption", "Grip")
# "ScaptionROM" added 2026-09-14 (Brad: "we will be measuring Scaption ROM
# as well, not just strength") -- placed after EROM, matching where Brad
# wants it read in both the Building the Engine table and the body-visual
# readout list.
ROM_METRICS: tuple[str, ...] = ("IROM", "EROM", "ScaptionROM", "TotalArc")
ENGINE_METRIC_KEYS: tuple[str, ...] = STRENGTH_METRICS + ROM_METRICS
ENGINE_METRIC_LABELS = {
    "IR": "IR", "ER": "ER", "Scaption": "Scaption", "Grip": "Grip",
    "IROM": "IROM", "EROM": "EROM", "ScaptionROM": "Scaption ROM",
    "TotalArc": "Total Arc",
}

# Confirmed clinical thresholds from LMU's own strength/athletic-training
# staff (Brad, 2026-09-16 -- "Confirmed Thresholds" table, supersedes the
# 2026-09-10 generic/non-LMU D1-average placeholders entirely, and the
# brief 2026-09-16 "drop it, we're not using D1 examples" window before
# these real numbers were in hand). `red`/`green` are the metric's own unit
# (lb for strength, degrees for ROM) -- at/below `red` is "red", at/above
# `green` is "ok", the whole span between is "yellow" (Brad's "Yellow
# Range" is the full red-to-green gap, not a narrow band around either
# edge). `two_sided=True` (the three ROM metrics -- GIRD + laxity risk) is
# recorded per Brad's notes but has NO effect yet: he gave only the
# deficit-side numbers, not the upper (excess-ROM) red/yellow thresholds,
# so `engine_flag` only ever flags a deficit until those arrive -- ask him
# for the upper bounds before wiring that side up. Grip and Scaption ROM
# are still "TBD" (None) -- a metric with no thresholds shows no color flag
# at all, same as an unlogged reading.
ENGINE_THRESHOLDS: dict[str, dict] = {
    "IR": {"red": 40.5, "green": 45.0, "two_sided": False},
    "ER": {"red": 28.8, "green": 32.0, "two_sided": False},
    "Scaption": {"red": 27.0, "green": 30.0, "two_sided": False},
    "Grip": {"red": None, "green": None, "two_sided": False},
    "IROM": {"red": 49.5, "green": 55.0, "two_sided": True},
    "EROM": {"red": 103.5, "green": 115.0, "two_sided": True},
    "TotalArc": {"red": 162.0, "green": 180.0, "two_sided": True},
    "ScaptionROM": {"red": None, "green": None, "two_sided": True},
}

# The body-visual ring gauge's "full ring" reference value -- kept as its
# own flat lookup (rather than that module reaching into ENGINE_THRESHOLDS'
# dict shape) so it stays a simple {metric: number} map like before.
D1_BASELINES: dict[str, float | None] = {k: v["green"] for k, v in ENGINE_THRESHOLDS.items()}


def engine_flag(metric_key: str, now_value) -> str | None:
    """"red" / "yellow" / "ok" against ENGINE_THRESHOLDS[metric_key], or None
    if that metric's thresholds (still TBD for Grip/Scaption ROM) or the
    player's Now value aren't known yet."""
    th = ENGINE_THRESHOLDS.get(metric_key)
    if not th or th["red"] is None or th["green"] is None or now_value is None:
        return None
    try:
        if pd.isna(now_value):
            return None
    except (TypeError, ValueError):
        pass
    v = float(now_value)
    red, green = float(th["red"]), float(th["green"])
    if v <= red:
        return "red"
    if v < green:
        return "yellow"
    return "ok"

# The sheet's inline Excel data-validation list for "Strength Needs"
# (PD PLANS - Pitching.xlsx, e.g. cell U12:U14 on the `behrens` tab) --
# The Gas Station's NEED column dropdown.
STRENGTH_NEED_OPTIONS: tuple[str, ...] = (
    "Mass", "Upper Body Strength", "Lower Body Strength", "Explosiveness",
    "Forearm Strength", "Core Control", "Lean Out", "Foot Speed",
)

# The sheet's drill-name catalog (PD PLANS - Pitching.xlsx, sheet `MENU`,
# column AA, cells AA3:AA300 -- the Excel data-validation source for the
# Feet Set / Feet Moving / Work Day rows on every player tab). Fixed
# reference list, not queried live; de-duplicated + sorted.
FEET_DRILL_OPTIONS: tuple[str, ...] = (
    "10-Toes Figure 8 (Blue x6)", "10-Toes Figure 8's (Blue x6)",
    "2-Step Shuffle Throws (Yellow/Baseball x4)", "2-Step Shuffle Throws (x5)",
    "Anterior Step Double Plays (Yellow/Baseball x4)",
    "Back to Wall Banch Reach x3 breaths", "Back to Wall Bench Reach 3X breaths",
    "CVB (Fwd Pull) x5 (2X)", "CVB - Drift (x5)", "CVB - Drive Leg (x5)",
    "CVB - Feed the Flaw (x5)", "Depth Box Drops (Yellow/Baseball x4)",
    "Ferm Drill (Yellow/Baseball x4)", "Figure 8 Rocker x5", "Fly’s",
    "Front Foot Elevated Saucers (Blue x6)",
    "Front-Foot Elevated Figure 8's (Blue x6)",
    "Front-Foot Elevated Rockers (Blue x6)", "Heel Wedge Dry Reps x5 (2X)",
    "Heel-Elevated Pitches (Yellow/Baseball x4)",
    "Hook 'Em - On Mound (Yellow/Baseball x4)",
    "Hook’Em (Yellow/Baseball x4)", "Lasso Throws (Blue x6)",
    "Lateral Arm Drags 5X breaths|side", "Lateral Arm Drags x 5 breaths/side",
    "Lateral Reach", "Lateral Step-Back (Yellow/Baseball x4)",
    "Med Ball Hugs x5 (2 sets)", "MedBall Depth Drop Shotput (x5)",
    "MedBall Double Hop Shotput (x5)", "MedBall FFE Figure 8 Shotput (x5)",
    "MedBall Hugs w/ Heel Elevated (x5)", "MedBall Hugs w/CVB Drift (x5)",
    "MedBall Split Stance Shotput (x5)", "MedBall Stepbacks Shotput (x5)",
    "MedBall Turn & Burn Shotput (x5)", "MedBall w/CVB Drift (x5)",
    "MedBall w/CVB Drive Leg (x5)", "MedBall w/CVB Feed the Flaw (x5)",
    "Partner Decels (Green x8)", "Pivot Picks (Blue x6)",
    "Posterior Step Double Plays (Yellow/Baseball x4)",
    "QB Armside Rollouts (Red x4)", "QB Gloveside Rollouts (Red x4)",
    "QB Stepups (Red x4)", "Quarter Squat w/ Reach",
    "Reverse Flys x3 (Left foot back)", "Reverse Throws (Green x8)",
    "Reverse Walkbacks x 5/side", "Roll-Ins (Yellow/Baseball x4)",
    "Rotational Step Back x4", "Rotational StepBack (Yellow/Baseball x4)",
    "Saucers w/ Front Foot Elevated (Blue x6)",
    "Split Stance Figure 8's (Blue x6)", "Throwing Walkbacks (Red x4)",
    "Turn & Burn (Yellow/Baseball x4)", "Turn & Burn - On Mound (Yellow/Baseball x4)",
    "Turn and Burns x4", "Walkbacks", "Walking Wind Up - On Mound (Yellow/Baseball x4)",
    "Walking Wind Up x4", "Walking Windup (Yellow/Baseball x4)",
    "Water Bag Foot Elevated Figure 8 (x5)", "Water Bag Hand Held Throws (2x 30 seconds)",
    "Water Bag Hop Back (Hot Feet) (x5)", "Water Bag Kettle Bell Carry (2x60 ft)",
    "Water Bag Lateral Step Back (x5)",
)

# ============================ SCHEMA ========================================

_PLANS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {PLANS_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        vision_statement     TEXT,
        training_goals       TEXT,
        pre_throw_checklist  TEXT,
        post_throw_checklist TEXT,
        high_day_checklist   TEXT,
        low_day_checklist    TEXT,
        mod_day_checklist    TEXT,
        feet_set        TEXT,
        feet_moving      TEXT,
        work_day        TEXT,
        recovery_video_url VARCHAR(512),
        updated_by      INT,
        updated_at      DATETIME,
        PRIMARY KEY (player_id, season_label, cycle)
    )"""
# pre_throw_checklist/post_throw_checklist stay in the DDL/table (a dropped
# column would permanently lose whatever coaches had already typed there)
# but are no longer in _PLAN_COLS -- 2026-09-26 (Brad, diagram + "Workday
# List" reference doc): replaced by a High/Low/Mod Day breakdown instead of
# a Pre/Post-throw one. See WORKDAY_CHECKLIST_DEFAULTS below for the
# standard content a blank plan now shows instead of an empty box.
_PLAN_COLS = ("vision_statement", "training_goals", "high_day_checklist",
              "low_day_checklist", "mod_day_checklist", "feet_set", "feet_moving",
              "work_day", "recovery_video_url")

# Standard workday program (Brad's "Workday List" reference doc, 2026-09-26),
# shown for any plan that hasn't had this field customized yet -- same role as
# PHOTO_PLACEHOLDER elsewhere in this app: a real, reviewed default, not a
# per-player DB seed (see CLAUDE.md's "Data" section on why a one-off DB
# insert isn't the right way to roll this out to every existing player row).
WORKDAY_CHECKLIST_DEFAULTS: dict[str, str] = {
    "high_day_checklist": "\n".join([
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre",
        "Crossover Activation", "Feet Set Plyos", "Catch Play (Preferred Distance)",
        "Feet Moving Plyos (Intent Increase / Optional)", "Pen / Game / Live ABs",
        "Conditioning (Workload Dependent)", "Crossover Recovery Eccentric",
        "Gas Station (Top 3 — 1×10)",
    ]),
    "low_day_checklist": "\n".join([
        "Dynamic Warm Up", "Recovery Protocol (Video)", "Crossover Activation",
        "Optional 15–20 Throws (Football/Baseball)",
        "Recovery Conditioning (Workload Dependent)",
    ]),
    "mod_day_checklist": "\n".join([
        "Dynamic Warm Up", "Soft Tissue Prep", "Crossover Activation",
        "Feet Set Plyos", "Catch Play (120 ft Max / RPE 7 Max)",
        "Feet Moving Plyos / Command / Drill Package (Choose One)",
        "Conditioning (Workload Dependent)", "Gas Station (All 5 — 1×10)",
    ]),
}

# The 2026-09-26 lists that WORKDAY_CHECKLIST_DEFAULTS replaced on 2026-12-13.
# Saving a plan writes the shown default into the row, so almost every saved
# plan holds one of these verbatim (some with a coach's extra line added).
# read_plan swaps them for the current list at read time instead of
# rewriting rows, so nothing a coach typed is changed in the database.
RETIRED_WORKDAY_DEFAULTS: dict[str, list[str]] = {
    "high_day_checklist": [
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre",
        "Crossover Activation", "Feet Set Plyo's", "Catch Play (Desired Distance)",
        "Feet Moving Plyo's", "Pen, Game, Live AB's", "Sprint Work/Bike",
        "Crossover Recovery Eccentric", "Gas Station",
    ],
    "low_day_checklist": [
        "Dynamic Warm Up", "Recovery Protocol (Video)", "Armored Heat Pre",
        "Crossover Activation", "Optional 15-20 Throws (Football/Baseball)",
    ],
    "mod_day_checklist": [
        "Dynamic Warm Up", "Soft Tissue Prep", "Armored Heat Pre",
        "Crossover Activation", "Feet Set Plyo's", "Catch Play (90-110 ft)",
        "Command or Feet Moving Plyo's", "Workday Drill Package",
        "Armored Heat Scap", "Gas Station",
    ],
}


def current_workday_list(field: str, saved: str) -> str:
    """`saved` unchanged unless it is the retired standard list for `field`
    plus only added lines; then the current list, with each added line kept
    either before the final item (where it sat before the old final item)
    or at the end."""
    retired = RETIRED_WORKDAY_DEFAULTS[field]
    lines = [x.strip() for x in saved.splitlines() if x.strip()]
    if [x for x in lines if x in retired] != retired:
        return saved
    before_last, after_last = [], []
    for i, x in enumerate(lines):
        if x not in retired:
            (after_last if i > lines.index(retired[-1]) else before_last).append(x)
    new = WORKDAY_CHECKLIST_DEFAULTS[field].split("\n")
    return "\n".join(new[:-1] + before_last + new[-1:] + after_last)

_ENGINE_DDL = f"""
    CREATE TABLE IF NOT EXISTS {ENGINE_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        metric_key     VARCHAR(32) NOT NULL,
        base_value     FLOAT,
        now_value      FLOAT,
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, season_label, cycle, metric_key)
    )"""

_READINGS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {READINGS_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        metric_key     VARCHAR(32) NOT NULL,
        reading_date   VARCHAR(10) NOT NULL,
        value          FLOAT,
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, season_label, cycle, metric_key, reading_date)
    )"""

_HISTORY_DDL = f"""
    CREATE TABLE IF NOT EXISTS {HISTORY_TABLE} (
        id             BIGINT AUTO_INCREMENT PRIMARY KEY,
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        metric_key     VARCHAR(32) NOT NULL,
        base_value     FLOAT,
        now_value      FLOAT,
        recorded_at    DATETIME NOT NULL,
        updated_by     INT,
        KEY ix_splash_engine_history_player (player_id, metric_key, recorded_at)
    )"""

_GAS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {GAS_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        row_num     INT NOT NULL,
        need           VARCHAR(128),
        exercise       VARCHAR(255),
        sets_reps      VARCHAR(64),
        notes          VARCHAR(255),
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, season_label, cycle, row_num)
    )"""

_SCRIPTS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {SCRIPTS_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        script_number  TINYINT NOT NULL,
        goal           VARCHAR(255),
        measurable     VARCHAR(255),
        script_type    VARCHAR(16),
        pitch_design_result VARCHAR(16),
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, season_label, cycle, script_number)
    )"""

_SCRIPT_ROWS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {SCRIPT_ROWS_TABLE} (
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        script_number  TINYINT NOT NULL,
        row_num     TINYINT NOT NULL,
        pitch_type     VARCHAR(64),
        ball_info      VARCHAR(64),
        info           VARCHAR(255),
        result         VARCHAR(16),
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (player_id, season_label, cycle, script_number, row_num)
    )"""

# One shared template per script_type (2026-09-23, Brad: "Archive" button --
# "coach can just pull that archive whenever he selects the type of the
# script"), NOT per-player -- team-wide, like a starting point every coach
# edits from. Archiving overwrites whatever was archived before for that
# type; there's no history. Deliberately holds only the pitch-rows table
# ("archive what is on that script from this table specifically") -- not
# goal/measurable, which stay per-player/per-script.
_SCRIPT_TEMPLATES_DDL = f"""
    CREATE TABLE IF NOT EXISTS {SCRIPT_TEMPLATES_TABLE} (
        script_type    VARCHAR(16) NOT NULL,
        row_num        TINYINT NOT NULL,
        pitch_type     VARCHAR(64),
        ball_info      VARCHAR(64),
        info           VARCHAR(255),
        updated_by     INT,
        updated_at     DATETIME,
        PRIMARY KEY (script_type, row_num)
    )"""

_PEN_DDL = f"""
    CREATE TABLE IF NOT EXISTS {PEN_TABLE} (
        id             INT AUTO_INCREMENT PRIMARY KEY,
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        script_number  TINYINT NOT NULL,
        pen_date       VARCHAR(10),
        value          FLOAT,
        active         TINYINT(1) NOT NULL DEFAULT 1,
        updated_by     INT,
        updated_at     DATETIME,
        KEY idx_pen_key (player_id, season_label, cycle, script_number, active)
    )"""

# Pitch-design scripts' movement plot (2026-09-16 coaches' meeting): one row
# per (script, pen session, pitch type) -- unlike splash_pen_results' single
# Value % per script per session, a session can carry several pitch types'
# average movement at once, so this needs its own variable-row table rather
# than extra columns bolted onto PEN_TABLE. Same soft-delete shape/reasoning
# as PEN_TABLE (hand-typed coach data, a delete should be recoverable, not
# permanent) -- see `save_movement`.
_MOVEMENT_DDL = f"""
    CREATE TABLE IF NOT EXISTS {MOVEMENT_TABLE} (
        id             INT AUTO_INCREMENT PRIMARY KEY,
        player_id      BIGINT NOT NULL,
        season_label   VARCHAR(16) NOT NULL,
        cycle          VARCHAR(16) NOT NULL,
        script_number  TINYINT NOT NULL,
        pen_date       VARCHAR(10),
        pitch_type     VARCHAR(32),
        hb             FLOAT,
        ivb            FLOAT,
        active         TINYINT(1) NOT NULL DEFAULT 1,
        updated_by     INT,
        updated_at     DATETIME,
        KEY idx_movement_key (player_id, season_label, cycle, script_number, active)
    )"""

# Coach-managed catalog backing the Feet Set/Feet Moving/Work Day dropdowns
# (used to be the hardcoded FEET_DRILL_OPTIONS tuple -- see that constant's
# docstring). A coach can add new entries and deactivate old ones from the
# UI; deactivating never deletes the row, so a plan that already picked a
# now-inactive drill still displays its name (see read_plan/_bullet_view --
# drill names are stored as plain text on the plan, not a foreign key).
_DRILL_CATALOG_DDL = f"""
    CREATE TABLE IF NOT EXISTS {DRILL_CATALOG_TABLE} (
        id           INT AUTO_INCREMENT PRIMARY KEY,
        name         VARCHAR(255) NOT NULL,
        active       TINYINT(1) NOT NULL DEFAULT 1,
        created_by   INT,
        created_at   DATETIME,
        UNIQUE KEY uq_splash_drill_name (name)
    )"""

# Shared, coach-managed video library (Recovery Protocols / Gas Station
# titled links -- see VIDEO_CATEGORIES). `data` holds the raw file bytes
# (see MAX_VIDEO_BYTES for why: no persistent disk on this deployment yet).
_VIDEOS_DDL = f"""
    CREATE TABLE IF NOT EXISTS {VIDEOS_TABLE} (
        id             INT AUTO_INCREMENT PRIMARY KEY,
        title          VARCHAR(255) NOT NULL,
        category       VARCHAR(32) NOT NULL,
        drill_category VARCHAR(32),
        mimetype       VARCHAR(64),
        size_bytes     INT,
        data           LONGBLOB,
        link_url       VARCHAR(1024),
        active         TINYINT(1) NOT NULL DEFAULT 1,
        created_by     INT,
        created_at     DATETIME
    )"""

_ALL_DDL = (_PLANS_DDL, _ENGINE_DDL, _READINGS_DDL, _HISTORY_DDL, _GAS_DDL, _SCRIPTS_DDL, _SCRIPT_ROWS_DDL,
           _SCRIPT_TEMPLATES_DDL, _PEN_DDL, _MOVEMENT_DDL, _DRILL_CATALOG_DDL, _VIDEOS_DDL)


_TABLES_ENSURED = False


def _ensure_column(conn, table, col, coldef) -> None:
    """Additive, idempotent migration: ADD COLUMN only when it's missing
    (MySQL has no portable ADD COLUMN IF NOT EXISTS, so gate on
    information_schema). Mirrors app.data.cauldron's helper of the same
    name/shape."""
    exists = conn.execute(text(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND table_name = :t AND column_name = :c"),
        {"t": table, "c": col}).scalar()
    if not exists:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {coldef}"))


def ensure_tables(engine=None) -> None:
    """Idempotently create all six Built on the Bluff tables -- but only pay for
    it once per process. Every read/write function below calls this first
    (same idiom as `app.data.velo_board`), and a `CREATE TABLE IF NOT EXISTS`
    is a full RDS round trip even when the table already exists (measured
    ~0.6-0.85s each against this DB). Without this guard, a single Splash
    Report page load calls this ~12 times (read_plan, pitcher_profile's
    callers, engine metrics, gas station, pen results, scripts, plus once
    per script's 12-row table) -- adding up to most of the page's reported
    load time for pure "does this table exist" checks whose answer never
    changes within a process. Mirrors `app/dashboards/__init__.py`'s
    `_CAULDRON_SEEDED` guard for the same reason.
    `engine=` is still honored on the first call (tests can pass a fresh
    one); a caller that genuinely needs to force a re-check (there is none
    today -- these tables are never dropped at runtime) can reset
    `_TABLES_ENSURED` directly."""
    global _TABLES_ENSURED
    if _TABLES_ENSURED:
        return
    engine = engine or get_engine()
    with engine.begin() as conn:
        for ddl in _ALL_DDL:
            conn.execute(text(ddl))
        # Additive migration for a deployment whose splash_scripts predates
        # script_type (2026-09-16) -- _SCRIPTS_DDL above already has it for a
        # brand-new table, this just backfills an existing one.
        _ensure_column(conn, SCRIPTS_TABLE, "script_type", "script_type VARCHAR(16)")
        # Same idea for splash_videos.drill_category (2026-09-16, Gas Station
        # filter -- see GAS_STATION_DRILL_CATEGORIES).
        _ensure_column(conn, VIDEOS_TABLE, "drill_category", "drill_category VARCHAR(32)")
        # And for splash_videos.link_url (2026-09-16 round 2 -- see add_video_link).
        _ensure_column(conn, VIDEOS_TABLE, "link_url", "link_url VARCHAR(1024)")
        # High/Low/Mod Day checklist columns (2026-09-26) -- _PLANS_DDL above
        # already has them for a brand-new table, this backfills a deployment
        # (Lightsail) whose splash_plans predates them.
        _ensure_column(conn, PLANS_TABLE, "high_day_checklist", "high_day_checklist TEXT")
        _ensure_column(conn, PLANS_TABLE, "low_day_checklist", "low_day_checklist TEXT")
        _ensure_column(conn, PLANS_TABLE, "mod_day_checklist", "mod_day_checklist TEXT")
        # Result column (2026-09-23, Brad: coach-typed live from the phone
        # during a bullpen -- ball/strike for Execution, a raw velo number
        # for Velo; Pitch Design has no per-row result at all) -- see
        # `tables.script_pitch_table`.
        _ensure_column(conn, SCRIPT_ROWS_TABLE, "result", "result VARCHAR(16)")
        # Pitch Design's single end-of-bullpen number (Trackman average) --
        # entered ONCE per script, not per pitch, so it lives on
        # splash_scripts, not splash_script_rows.
        _ensure_column(conn, SCRIPTS_TABLE, "pitch_design_result",
                       "pitch_design_result VARCHAR(16)")
        seed_engine_history(conn)
    _TABLES_ENSURED = True


def seed_engine_history(conn) -> None:
    """Add a point, dated at ENGINE_TABLE.updated_at, for any metric whose
    current Base/Now isn't already its latest history point: every value
    saved before HISTORY_TABLE existed (otherwise a value that never changes
    again would never reach a trend, since only changes are logged), plus any
    edit saved by an older deploy that predates the logging -- local dev and
    Lightsail share this database, so the table can exist before the code
    that writes it is live. Idempotent; an all-blank metric with no history
    has nothing to chart and is skipped."""
    key = ("{a}.player_id = m.player_id AND {a}.season_label = m.season_label "
           "AND {a}.cycle = m.cycle AND {a}.metric_key = m.metric_key")
    conn.execute(text(f"""
        INSERT INTO {HISTORY_TABLE}
            (player_id, season_label, cycle, metric_key, base_value, now_value,
             recorded_at, updated_by)
        SELECT m.player_id, m.season_label, m.cycle, m.metric_key, m.base_value,
               m.now_value, m.updated_at, m.updated_by
        FROM {ENGINE_TABLE} m
        WHERE m.updated_at IS NOT NULL
          AND (m.base_value IS NOT NULL OR m.now_value IS NOT NULL
               OR EXISTS (SELECT 1 FROM {HISTORY_TABLE} h WHERE {key.format(a='h')}))
          AND NOT EXISTS (
              SELECT 1 FROM {HISTORY_TABLE} h
              WHERE h.id = (SELECT l.id FROM {HISTORY_TABLE} l WHERE {key.format(a='l')}
                            ORDER BY l.recorded_at DESC, l.id DESC LIMIT 1)
                AND h.base_value <=> m.base_value AND h.now_value <=> m.now_value)
    """))


def cycle_for_date(d=None) -> str:
    """Fall (Aug-Nov) / Winter (Dec-Feb) / Spring (Mar-Jul) for a date --
    ONLY used to pick a sensible default Cycle dropdown value, never for
    date-range math (KPIs stay Season-scoped, independent of Cycle)."""
    d = date.fromisoformat(str(d)[:10]) if d else date.today()
    if d.month in (8, 9, 10, 11):
        return "Fall"
    if d.month in (12, 1, 2):
        return "Winter"
    return "Spring"


def plan_label(season_label: str, cycle: str, *, current: bool = False) -> str:
    """"Winter 2026-27" -- the Plan dropdown's wording for one season+cycle."""
    a, b = season_label.split("/")
    return f"{cycle} {a}-{b[-2:]}" + (" (current)" if current else "")


def _plan_start(season_label: str, cycle: str):
    try:
        return cycle_bounds(season_label, cycle)[0]
    except (ValueError, AttributeError):
        return None


def list_plans(player_id) -> list[tuple[str, str]]:
    """Every (season, cycle) this pitcher has anything saved for, newest
    first -- the Plan dropdown (2026-12-11, replacing Season + Cycle)."""
    ensure_tables()
    sql = " UNION ".join(
        f"SELECT season_label, cycle FROM {t} WHERE player_id = :p"
        for t in (PLANS_TABLE, ENGINE_TABLE, GAS_TABLE, SCRIPTS_TABLE, SCRIPT_ROWS_TABLE,
                  PEN_TABLE))
    df = query_df(sql, {"p": int(player_id)})
    plans = {(r["season_label"], r["cycle"]) for _, r in df.iterrows()
             if _plan_start(r["season_label"], r["cycle"])}
    return sorted(plans, key=lambda k: _plan_start(*k), reverse=True)


def previous_plan(plans: list[tuple[str, str]], season_label: str, cycle: str):
    """The newest plan that starts before (season, cycle), or None -- what a
    brand-new cycle starts from, so coaches stop copying Fall into Winter."""
    start = _plan_start(season_label, cycle)
    earlier = [k for k in plans if start and _plan_start(*k) < start]
    return max(earlier, key=lambda k: _plan_start(*k), default=None)


def cycle_bounds(season_label: str, cycle: str) -> tuple[str, str]:
    """(start, end) ISO dates for one training `cycle` within a season's
    Aug 1 -> Jul 31 academic year (`app.data.seasons.season_bounds`) --
    Fall = Aug-Nov, Winter = Dec-Feb, Spring = Mar-Jul, the exact month
    buckets `cycle_for_date` uses, so a date that maps to a cycle always
    falls inside that cycle's own bounds. Used by the velo board's
    Assessment column (`app.data.velo_board.cycle_assessment`) to scope a
    pitcher's max bullpen velo to one training cycle instead of the whole
    season."""
    a, b = season_label.split("/")
    a, b = int(a), int(b)
    if cycle == "Fall":
        return f"{a}-08-01", f"{a}-11-30"
    if cycle == "Winter":
        feb_end = calendar.monthrange(b, 2)[1]
        return f"{a}-12-01", f"{b}-02-{feb_end:02d}"
    if cycle == "Spring":
        return f"{b}-03-01", f"{b}-07-31"
    raise ValueError(f"unknown cycle: {cycle!r}")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _clean(value):
    """Scrub NaN/NaT/''-> None; leave everything else as-is (mirrors
    velo_board._clean)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value if value.strip() != "" else None
    if isinstance(value, float) and math.isnan(value):
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def _key_where(alias_prefix=""):
    return (f"{alias_prefix}player_id = :player_id AND "
            f"{alias_prefix}season_label = :season_label AND {alias_prefix}cycle = :cycle")


def _multi_row_upsert(table: str, key_cols: tuple, value_cols: tuple, rows: list[dict],
                      updated_by=None) -> None:
    """One `INSERT ... VALUES (row1), (row2), ... ON DUPLICATE KEY UPDATE`
    for N rows in a SINGLE round trip, instead of N separate `execute()`
    calls each paying the same RDS round-trip latency.

    Each dict in `rows` must carry every column in `key_cols` (e.g.
    player_id/season_label/cycle/script_number, already fully resolved by
    the caller -- passed through as-is, never scrubbed, since a key is
    never optional) and may carry columns in `value_cols` (the actual
    editable fields, `_clean()`-scrubbed the usual way). No-op on an empty
    `rows` (a valid, common case: nothing to save for this section).

    Measured against this DB: 72 individual per-row upserts (6 scripts x 12
    pitch rows) cost ~6.3s; the equivalent single multi-row statement costs
    a small fraction of that -- this was the dominant cost of the page's
    Save button."""
    if not rows:
        return
    ensure_tables()
    now = _now()
    cols = key_cols + value_cols
    value_groups, params = [], {}
    for i, row in enumerate(rows):
        placeholders = []
        for c in key_cols:
            key = f"{c}_{i}"
            params[key] = row[c]
            placeholders.append(f":{key}")
        for c in value_cols:
            key = f"{c}_{i}"
            params[key] = _clean(row.get(c))
            placeholders.append(f":{key}")
        params[f"updated_by_{i}"] = _clean(updated_by)
        params[f"updated_at_{i}"] = now
        placeholders.append(f":updated_by_{i}")
        placeholders.append(f":updated_at_{i}")
        value_groups.append("(" + ", ".join(placeholders) + ")")
    set_clause = ", ".join(f"{c} = VALUES({c})" for c in value_cols) + \
        ", updated_by = VALUES(updated_by), updated_at = VALUES(updated_at)"
    sql = text(f"""
        INSERT INTO {table} ({', '.join(cols)}, updated_by, updated_at)
        VALUES {', '.join(value_groups)}
        ON DUPLICATE KEY UPDATE {set_clause}
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, params)


# ============================ PLAN (text sections) ==========================

def read_plan(player_id, season_label, cycle) -> dict:
    """The nine text fields for (player, season, cycle); "" for any column
    with no saved row yet (never None -- so a Textarea always gets a str),
    except the three WORKDAY_CHECKLIST_DEFAULTS fields, which fall back to
    the standard team program instead of a blank box until a coach types
    something else in for that player."""
    ensure_tables()
    df = query_df(
        f"SELECT * FROM {PLANS_TABLE} WHERE {_key_where()}",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})
    if df.empty:
        row = {c: "" for c in _PLAN_COLS}
    else:
        r = df.iloc[0]
        row = {c: ("" if pd.isna(r[c]) else str(r[c])) for c in _PLAN_COLS}
    for c, default in WORKDAY_CHECKLIST_DEFAULTS.items():
        row[c] = current_workday_list(c, row[c]) if row[c] else default
    return row


def upsert_plan(player_id, season_label, cycle, fields: dict, updated_by=None) -> None:
    ensure_tables()
    set_clause = ", ".join(f"{c} = VALUES({c})" for c in _PLAN_COLS) + \
        ", updated_by = VALUES(updated_by), updated_at = VALUES(updated_at)"
    cols = ", ".join(_PLAN_COLS)
    placeholders = ", ".join(f":{c}" for c in _PLAN_COLS)
    sql = text(f"""
        INSERT INTO {PLANS_TABLE}
            (player_id, season_label, cycle, {cols}, updated_by, updated_at)
        VALUES
            (:player_id, :season_label, :cycle, {placeholders}, :updated_by, :updated_at)
        ON DUPLICATE KEY UPDATE {set_clause}
    """)
    params = {"player_id": int(player_id), "season_label": season_label, "cycle": cycle,
              "updated_by": _clean(updated_by), "updated_at": _now()}
    for c in _PLAN_COLS:
        params[c] = _clean(fields.get(c))
    with get_engine().begin() as conn:
        conn.execute(sql, params)


# ============================ BUILDING THE ENGINE ===========================
# Base/Now are plain, directly-editable cells (one row per metric in
# ENGINE_TABLE) -- a coach types a starting ("Base") and current ("Now")
# number by hand, like every other editable grid on this page. This
# replaced a dated-reading-history design (Base/Now derived as the
# earliest/latest logged reading) that shipped 2026-09-10 and was reverted
# 2026-09-16 at the coaching staff's request: the "Update Readings"/"View
# Cycles" UI is gone. Since 2026-12-11 READINGS_TABLE is read again for the
# trend charts (`read_engine_history`), and each Save that changes a Now
# value adds a dated row there (`record_engine_readings`) -- no extra UI.

def read_engine_metrics(player_id, season_label, cycle) -> pd.DataFrame:
    """One row per ENGINE_METRIC_KEYS entry (fixed order): base_value/
    now_value straight from ENGINE_TABLE, delta = now - base, flag = color
    flag on now_value vs D1_BASELINES (see `engine_flag`). A metric with no
    saved row yet still shows a blank line."""
    ensure_tables()
    df = query_df(
        f"SELECT metric_key, base_value, now_value FROM {ENGINE_TABLE} "
        f"WHERE {_key_where()}",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})
    by_key = {r["metric_key"]: r for _, r in df.iterrows()} if not df.empty else {}
    rows = []
    for key in ENGINE_METRIC_KEYS:
        r = by_key.get(key)
        base_v = None if r is None or pd.isna(r["base_value"]) else float(r["base_value"])
        now_v = None if r is None or pd.isna(r["now_value"]) else float(r["now_value"])
        delta = round(now_v - base_v, 1) if (base_v is not None and now_v is not None) else None
        rows.append({"metric_key": key, "label": ENGINE_METRIC_LABELS[key],
                     "base_value": base_v, "now_value": now_v, "delta": delta,
                     "d1_baseline": D1_BASELINES.get(key),
                     "flag": engine_flag(key, now_v)})
    return pd.DataFrame(rows)


def upsert_engine_metrics(player_id, season_label, cycle, rows: list[dict],
                          updated_by=None) -> None:
    """`rows`: [{"metric_key", "base_value", "now_value"}, ...], one per
    metric -- straight cell edits from the Strength/ROM tables, submitted
    together with the rest of the page on Save. Rows for a metric outside
    ENGINE_METRIC_KEYS are dropped; a blank cell clears that value (stored
    as NULL, same as every other optional field on this page)."""
    ensure_tables()
    pid, sl = int(player_id), season_label
    resolved = [
        {"player_id": pid, "season_label": sl, "cycle": cycle, "metric_key": row["metric_key"],
         "base_value": row.get("base_value"), "now_value": row.get("now_value")}
        for row in rows if row.get("metric_key") in ENGINE_METRIC_KEYS
    ]
    changed = _engine_changes(pid, sl, cycle, resolved)
    _multi_row_upsert(ENGINE_TABLE, ("player_id", "season_label", "cycle", "metric_key"),
                      ("base_value", "now_value"), resolved, updated_by)
    _append_engine_history(changed, updated_by)


def _same_value(a, b) -> bool:
    a, b = _clean(a), _clean(b)
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 1e-6


def _engine_changes(player_id, season_label, cycle, rows: list[dict]) -> list[dict]:
    """The rows whose Base or Now differs from what ENGINE_TABLE holds now. A
    metric with no stored row counts as blank, so a first entry is a change
    and a never-filled blank cell is not."""
    if not rows:
        return []
    stored = query_df(
        f"SELECT metric_key, base_value, now_value FROM {ENGINE_TABLE} WHERE {_key_where()}",
        {"player_id": player_id, "season_label": season_label, "cycle": cycle})
    before = {r["metric_key"]: r for _, r in stored.iterrows()}
    changed = []
    for row in rows:
        old = before.get(row["metric_key"])
        old_base = None if old is None else old["base_value"]
        old_now = None if old is None else old["now_value"]
        if not (_same_value(row.get("base_value"), old_base)
                and _same_value(row.get("now_value"), old_now)):
            changed.append(row)
    return changed


def _append_engine_history(rows: list[dict], updated_by=None) -> None:
    if not rows:
        return
    now = _now()
    with get_engine().begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {HISTORY_TABLE}
                (player_id, season_label, cycle, metric_key, base_value, now_value,
                 recorded_at, updated_by)
            VALUES (:player_id, :season_label, :cycle, :metric_key, :base_value,
                    :now_value, :recorded_at, :updated_by)
        """), [{"player_id": r["player_id"], "season_label": r["season_label"],
                "cycle": r["cycle"], "metric_key": r["metric_key"],
                "base_value": _clean(r.get("base_value")),
                "now_value": _clean(r.get("now_value")),
                "recorded_at": now, "updated_by": _clean(updated_by)} for r in rows])


def read_engine_history(player_id, metric_keys=None) -> pd.DataFrame:
    """Every dated Base/Now change for one player across all seasons and
    cycles, oldest first -- the strength/ROM time series for the Player
    Performance Council page. `metric_keys` narrows it to some metrics
    (ENGINE_METRIC_KEYS names); recorded_at is UTC."""
    ensure_tables()
    cols = ["recorded_at", "season_label", "cycle", "metric_key", "label",
            "base_value", "now_value"]
    params = {"player_id": int(player_id)}
    where = "player_id = :player_id"
    if metric_keys is not None:
        keys = [k for k in metric_keys if k in ENGINE_METRIC_KEYS]
        if not keys:
            return pd.DataFrame(columns=cols)
        where += " AND metric_key IN (" + ", ".join(f":k{i}" for i in range(len(keys))) + ")"
        params.update({f"k{i}": k for i, k in enumerate(keys)})
    df = query_df(
        f"SELECT recorded_at, season_label, cycle, metric_key, base_value, now_value "
        f"FROM {HISTORY_TABLE} WHERE {where} ORDER BY recorded_at, id", params)
    if df.empty:
        return pd.DataFrame(columns=cols)
    df["recorded_at"] = pd.to_datetime(df["recorded_at"])
    df["label"] = df["metric_key"].map(ENGINE_METRIC_LABELS)
    return df[cols].reset_index(drop=True)


def _same(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 1e-6


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def record_engine_readings(player_id, season_label, cycle, rows: list[dict],
                           previous: dict, updated_by=None, on=None) -> None:
    """A dated reading for each metric whose Now value the coach just changed
    (2026-12-11, Brad: Strength/ROM over time). Data entry stays the plain
    Base/Now cells -- the 09-16 "Update Readings" screen is not coming back --
    and the history fills in from ordinary saves. `previous`: {metric_key:
    now_value} from before the save."""
    day = (on or date.today()).isoformat()
    resolved = [
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle,
         "metric_key": r["metric_key"], "reading_date": day, "value": _num(r.get("now_value"))}
        for r in rows
        if r.get("metric_key") in ENGINE_METRIC_KEYS and _num(r.get("now_value")) is not None
        and not _same(_num(r.get("now_value")), previous.get(r["metric_key"]))
    ]
    _multi_row_upsert(READINGS_TABLE,
                      ("player_id", "season_label", "cycle", "metric_key", "reading_date"),
                      ("value",), resolved, updated_by)


# Readings older than this are test entries from the reverted 09-10 screen
# (IROM 10, Grip 140): left in the table, never charted.
READINGS_SINCE = "2026-12-11"


def read_engine_history(player_id, today=None) -> pd.DataFrame:
    """metric_key/date/value points for the Build the Engine trend charts,
    across every season and cycle. Each cycle's Base sits on the cycle's
    first day and its Now on the day it was saved, plus any dated readings.
    A cycle whose Base or Now was copied forward unchanged from the cycle
    before adds no point -- coaches copied Fall into Winter, and repeating
    the same numbers would draw a fake drop and recovery."""
    ensure_tables()
    pid = int(player_id)
    today = today or date.today()
    eng = query_df(
        f"SELECT season_label, cycle, metric_key, base_value, now_value, updated_at "
        f"FROM {ENGINE_TABLE} WHERE player_id = :pid", {"pid": pid})
    rd = query_df(
        f"SELECT season_label, cycle, metric_key, reading_date, value FROM {READINGS_TABLE} "
        f"WHERE player_id = :pid AND value IS NOT NULL AND reading_date >= :since",
        # Player Example's seeded readings start in August; the cutoff only
        # hides the September junk on real/test players.
        {"pid": pid, "since": "1900-01-01" if is_demo_player(pid) else READINGS_SINCE})
    points: dict[str, dict[str, float]] = {k: {} for k in ENGINE_METRIC_KEYS}
    readings: dict[tuple, list] = {}
    for _, r in rd.iterrows():
        if r["metric_key"] in points:
            readings.setdefault((r["season_label"], r["cycle"], r["metric_key"]), []).append(
                (str(r["reading_date"])[:10], float(r["value"])))

    def _start(row):
        try:
            return date.fromisoformat(cycle_bounds(row["season_label"], row["cycle"])[0])
        except (ValueError, AttributeError):
            return None

    rows = [r for _, r in eng.iterrows() if r["metric_key"] in points and _start(r)]
    rows.sort(key=lambda r: (_start(r), r["metric_key"]))
    prev: dict[str, tuple] = {}
    for r in rows:
        key, start = r["metric_key"], _start(r)
        base, now = _num(r["base_value"]), _num(r["now_value"])
        prev_base, prev_now = prev.get(key, (None, None))
        if base is not None and not _same(base, prev_base):
            points[key][start.isoformat()] = base
        cycle_readings = sorted(readings.pop((r["season_label"], r["cycle"], key), []))
        for d, v in cycle_readings:
            points[key][d] = v
        if now is not None and not _same(now, prev_now) and not (
                cycle_readings and _same(now, cycle_readings[-1][1])):
            saved = r["updated_at"]
            day = saved.date() if saved is not None and not pd.isna(saved) else today
            day = max(day, start + timedelta(days=1),
                      date.fromisoformat(cycle_readings[-1][0]) if cycle_readings else start)
            points[key][day.isoformat()] = now
        prev[key] = (base, now)
    for (_, _, key), vals in readings.items():
        for d, v in vals:
            points[key][d] = v
    out = [{"metric_key": k, "date": d, "value": v}
           for k in ENGINE_METRIC_KEYS for d, v in sorted(points[k].items())]
    return pd.DataFrame(out, columns=["metric_key", "date", "value"])


# ============================ VARIABLE-ROW TABLES ===========================
# (Gas Station + Pen Results: a coach can add/delete rows, so these persist
# by full REPLACE -- delete every row for this key, then insert the rows the
# UI currently holds -- rather than upsert-by-row, which would leave a
# deleted row behind forever.)

def _replace_rows(table: str, extra_cols: tuple, player_id, season_label, cycle,
                  rows: list[dict], updated_by=None) -> None:
    """DELETE then INSERT every row in ONE multi-row statement (one round
    trip for the insert, regardless of row count), both in the same
    transaction as the delete."""
    ensure_tables()
    now = _now()
    pid = int(player_id)
    with get_engine().begin() as conn:
        conn.execute(text(f"DELETE FROM {table} WHERE {_key_where()}"),
                     {"player_id": pid, "season_label": season_label, "cycle": cycle})
        if not rows:
            return
        cols = ("player_id", "season_label", "cycle") + extra_cols
        value_groups, params = [], {}
        for i, row in enumerate(rows):
            placeholders = [f":player_id_{i}", f":season_label_{i}", f":cycle_{i}"]
            params[f"player_id_{i}"] = pid
            params[f"season_label_{i}"] = season_label
            params[f"cycle_{i}"] = cycle
            for c in extra_cols:
                key = f"{c}_{i}"
                params[key] = _clean(row.get(c))
                placeholders.append(f":{key}")
            params[f"updated_by_{i}"] = _clean(updated_by)
            params[f"updated_at_{i}"] = now
            placeholders.append(f":updated_by_{i}")
            placeholders.append(f":updated_at_{i}")
            value_groups.append("(" + ", ".join(placeholders) + ")")
        insert_sql = text(f"""
            INSERT INTO {table} ({', '.join(cols)}, updated_by, updated_at)
            VALUES {', '.join(value_groups)}
        """)
        conn.execute(insert_sql, params)


def read_gas_station(player_id, season_label, cycle) -> pd.DataFrame:
    ensure_tables()
    return query_df(
        f"SELECT row_num, need, exercise, sets_reps, notes FROM {GAS_TABLE} "
        f"WHERE {_key_where()} ORDER BY row_num",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})


def replace_gas_station(player_id, season_label, cycle, rows: list[dict],
                        updated_by=None) -> None:
    """`rows`: [{"need","exercise","sets_reps","notes"}, ...] in display
    order; row_num is assigned from list position. A row where all four
    fields are blank is dropped (not persisted)."""
    kept = [r for r in rows if any(_clean(r.get(c)) is not None
                                   for c in ("need", "exercise", "sets_reps", "notes"))]
    for i, r in enumerate(kept, start=1):
        r["row_num"] = i
    _replace_rows(GAS_TABLE, ("row_num", "need", "exercise", "sets_reps", "notes"),
                 player_id, season_label, cycle, kept, updated_by)


def _read_pen_rows(player_id, season_label, cycle, *, active: bool) -> pd.DataFrame:
    ensure_tables()
    df = query_df(
        f"SELECT id, script_number, pen_date, value FROM {PEN_TABLE} "
        f"WHERE {_key_where()} AND active = :active "
        f"ORDER BY script_number, pen_date, id",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle,
         "active": 1 if active else 0})
    if df.empty:
        return pd.DataFrame(columns=["id", "script_number", "pen_number", "pen_date", "value"])
    # pen_number is derived, not stored -- the chart's x-axis position within
    # each script, ranked by date (id breaks ties) among ACTIVE rows only.
    # Storing it made a row's identity shift whenever a sibling row was
    # deleted, which is exactly what made safe soft-delete/restore
    # impossible before this (see this module's docstring).
    df["pen_number"] = df.groupby("script_number").cumcount() + 1
    return df[["id", "script_number", "pen_number", "pen_date", "value"]]


def read_pen_results(player_id, season_label, cycle, *, active_only: bool = True) -> pd.DataFrame:
    """Columns: id/script_number/pen_number (derived)/pen_date/value.
    `active_only=True` (the default, used by the trend chart and the main
    editable table) excludes soft-deleted rows -- see
    `read_deleted_pen_results` for those."""
    return _read_pen_rows(player_id, season_label, cycle, active=bool(active_only))


def read_deleted_pen_results(player_id, season_label, cycle) -> pd.DataFrame:
    """The soft-deleted set for this key (same shape as `read_pen_results`)
    -- what the "Recently Removed" list / Restore action reads from."""
    return _read_pen_rows(player_id, season_label, cycle, active=False)


def save_pen_results(player_id, season_label, cycle, rows: list[dict],
                     updated_by=None) -> None:
    """`rows`: [{"id" (optional -- present for a pre-existing row the coach
    didn't remove, absent/None for a freshly-typed one), "script_number",
    "pen_date", "value"}, ...] -- the pen-results table's current `data`,
    exactly as the coach left it before hitting Save.

    Never hard-deletes. A previously-active row whose id is NOT present in
    `rows` was removed from the table by the coach -- it gets soft-deleted
    (active=0), not dropped, so `restore_pen_result` can bring it back. A
    row with an id IS present gets its fields updated. A row with no id (a
    blank row the coach filled in) gets inserted new. A row missing
    script_number or value is dropped from the submission entirely (same as
    before) -- for an EXISTING row that just means it also gets soft-deleted
    (its id won't appear as still-present either); a blank never-filled-in
    padding row simply isn't inserted."""
    ensure_tables()
    pid = int(player_id)
    submitted = []
    for r in rows:
        script_number = r.get("script_number")
        value = _clean(r.get("value"))
        if script_number in (None, "") or value is None:
            continue
        submitted.append({
            "id": r.get("id"), "script_number": int(script_number),
            "pen_date": _clean(r.get("pen_date")), "value": value,
        })

    existing = query_df(
        f"SELECT id FROM {PEN_TABLE} WHERE {_key_where()} AND active = 1",
        {"player_id": pid, "season_label": season_label, "cycle": cycle})
    existing_ids = set(existing["id"]) if not existing.empty else set()
    kept_ids = {int(r["id"]) for r in submitted if r.get("id") not in (None, "")}
    removed_ids = existing_ids - kept_ids

    now = _now()
    with get_engine().begin() as conn:
        for r in submitted:
            if r["id"] in (None, ""):
                conn.execute(text(f"""
                    INSERT INTO {PEN_TABLE}
                        (player_id, season_label, cycle, script_number, pen_date, value,
                         active, updated_by, updated_at)
                    VALUES (:player_id, :season_label, :cycle, :script_number, :pen_date,
                            :value, 1, :updated_by, :updated_at)
                """), {"player_id": pid, "season_label": season_label, "cycle": cycle,
                      "script_number": r["script_number"], "pen_date": r["pen_date"],
                      "value": r["value"], "updated_by": _clean(updated_by),
                      "updated_at": now})
            else:
                conn.execute(text(f"""
                    UPDATE {PEN_TABLE}
                       SET script_number = :script_number, pen_date = :pen_date,
                           value = :value, active = 1,
                           updated_by = :updated_by, updated_at = :updated_at
                     WHERE id = :id AND {_key_where()}
                """), {"id": int(r["id"]), "script_number": r["script_number"],
                      "pen_date": r["pen_date"], "value": r["value"],
                      "updated_by": _clean(updated_by), "updated_at": now,
                      "player_id": pid, "season_label": season_label, "cycle": cycle})
        if removed_ids:
            ph = ", ".join(f":rid{i}" for i in range(len(removed_ids)))
            params = {f"rid{i}": rid for i, rid in enumerate(removed_ids)}
            params.update({"player_id": pid, "season_label": season_label, "cycle": cycle})
            conn.execute(text(f"""
                UPDATE {PEN_TABLE} SET active = 0, updated_by = :updated_by,
                       updated_at = :updated_at
                 WHERE id IN ({ph}) AND {_key_where()}
            """), {**params, "updated_by": _clean(updated_by), "updated_at": now})


def restore_pen_result(row_id, updated_by=None) -> None:
    """Flips one soft-deleted row back to active=1 -- the "Restore" button
    next to an entry in the "Recently Removed" list."""
    ensure_tables()
    with get_engine().begin() as conn:
        conn.execute(text(f"""
            UPDATE {PEN_TABLE} SET active = 1, updated_by = :updated_by, updated_at = :updated_at
             WHERE id = :id
        """), {"id": int(row_id), "updated_by": _clean(updated_by), "updated_at": _now()})


# ======================== PITCH-DESIGN MOVEMENT (per script) ================
# Scoped to ONE script_number per call (unlike pen results, which reads all 6
# scripts at once for the shared trend graph) -- the movement plot/table live
# right next to that one script's own card, not in a cross-script view.

def _read_movement_rows(player_id, season_label, cycle, script_number, *,
                        active: bool) -> pd.DataFrame:
    ensure_tables()
    df = query_df(
        f"SELECT id, pitch_type, pen_date, hb, ivb FROM {MOVEMENT_TABLE} "
        f"WHERE {_key_where()} AND script_number = :script_number AND active = :active "
        f"ORDER BY pen_date, id",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle,
         "script_number": int(script_number), "active": 1 if active else 0})
    return df


def read_movement(player_id, season_label, cycle, script_number, *,
                  active_only: bool = True) -> pd.DataFrame:
    """One script's movement rows: id/pitch_type/pen_date/hb/ivb.
    `active_only=True` (the default) excludes soft-deleted rows -- see
    `read_deleted_movement` for those."""
    return _read_movement_rows(player_id, season_label, cycle, script_number,
                               active=bool(active_only))


def read_deleted_movement(player_id, season_label, cycle, script_number) -> pd.DataFrame:
    """The soft-deleted set for this script (same shape as `read_movement`)."""
    return _read_movement_rows(player_id, season_label, cycle, script_number, active=False)


def save_movement(player_id, season_label, cycle, script_number, rows: list[dict],
                  updated_by=None) -> None:
    """`rows`: [{"id" (optional), "pitch_type", "pen_date", "hb", "ivb"}, ...] --
    one script's movement table exactly as the coach left it before Save.
    Same soft-delete/never-hard-delete semantics as `save_pen_results`: a
    previously-active row missing from `rows` gets `active=0` (recoverable via
    `restore_movement_row`), a row with an id gets updated in place, a row
    with no id is inserted new. A row missing pitch_type or with both hb and
    ivb blank is dropped from the submission (nothing meaningful to save)."""
    ensure_tables()
    pid, sn = int(player_id), int(script_number)
    submitted = []
    for r in rows:
        pitch_type = _clean(r.get("pitch_type"))
        hb, ivb = _clean(r.get("hb")), _clean(r.get("ivb"))
        if pitch_type is None or (hb is None and ivb is None):
            continue
        submitted.append({"id": r.get("id"), "pitch_type": pitch_type,
                          "pen_date": _clean(r.get("pen_date")), "hb": hb, "ivb": ivb})

    existing = query_df(
        f"SELECT id FROM {MOVEMENT_TABLE} WHERE {_key_where()} AND script_number = :sn "
        f"AND active = 1",
        {"player_id": pid, "season_label": season_label, "cycle": cycle, "sn": sn})
    existing_ids = set(existing["id"]) if not existing.empty else set()
    kept_ids = {int(r["id"]) for r in submitted if r.get("id") not in (None, "")}
    removed_ids = existing_ids - kept_ids

    now = _now()
    with get_engine().begin() as conn:
        for r in submitted:
            if r["id"] in (None, ""):
                conn.execute(text(f"""
                    INSERT INTO {MOVEMENT_TABLE}
                        (player_id, season_label, cycle, script_number, pen_date, pitch_type,
                         hb, ivb, active, updated_by, updated_at)
                    VALUES (:player_id, :season_label, :cycle, :script_number, :pen_date,
                            :pitch_type, :hb, :ivb, 1, :updated_by, :updated_at)
                """), {"player_id": pid, "season_label": season_label, "cycle": cycle,
                      "script_number": sn, "pen_date": r["pen_date"],
                      "pitch_type": r["pitch_type"], "hb": r["hb"], "ivb": r["ivb"],
                      "updated_by": _clean(updated_by), "updated_at": now})
            else:
                conn.execute(text(f"""
                    UPDATE {MOVEMENT_TABLE}
                       SET pen_date = :pen_date, pitch_type = :pitch_type, hb = :hb, ivb = :ivb,
                           active = 1, updated_by = :updated_by, updated_at = :updated_at
                     WHERE id = :id AND {_key_where()} AND script_number = :script_number
                """), {"id": int(r["id"]), "pen_date": r["pen_date"],
                      "pitch_type": r["pitch_type"], "hb": r["hb"], "ivb": r["ivb"],
                      "updated_by": _clean(updated_by), "updated_at": now,
                      "player_id": pid, "season_label": season_label, "cycle": cycle,
                      "script_number": sn})
        if removed_ids:
            ph = ", ".join(f":rid{i}" for i in range(len(removed_ids)))
            params = {f"rid{i}": rid for i, rid in enumerate(removed_ids)}
            params.update({"player_id": pid, "season_label": season_label, "cycle": cycle})
            conn.execute(text(f"""
                UPDATE {MOVEMENT_TABLE} SET active = 0, updated_by = :updated_by,
                       updated_at = :updated_at
                 WHERE id IN ({ph}) AND {_key_where()}
            """), {**params, "updated_by": _clean(updated_by), "updated_at": now})


def read_all_movement(player_id, season_label, cycle) -> dict:
    """{script_number: DataFrame} of ACTIVE movement rows for ALL N_SCRIPTS
    scripts in one query -- mirrors `read_all_script_rows`'s batching, since
    the page loads every script's data at once regardless of which one is
    currently shown."""
    ensure_tables()
    df = query_df(
        f"SELECT id, script_number, pitch_type, pen_date, hb, ivb FROM {MOVEMENT_TABLE} "
        f"WHERE {_key_where()} AND active = 1 ORDER BY script_number, pen_date, id",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})
    by_script = ({n: g.drop(columns=["script_number"]).reset_index(drop=True)
                 for n, g in df.groupby("script_number")} if not df.empty else {})
    empty = pd.DataFrame(columns=["id", "pitch_type", "pen_date", "hb", "ivb"])
    return {n: by_script.get(n, empty) for n in range(1, N_SCRIPTS + 1)}


def restore_movement_row(row_id, updated_by=None) -> None:
    """Flips one soft-deleted movement row back to active=1."""
    ensure_tables()
    with get_engine().begin() as conn:
        conn.execute(text(f"""
            UPDATE {MOVEMENT_TABLE} SET active = 1, updated_by = :updated_by,
                   updated_at = :updated_at
             WHERE id = :id
        """), {"id": int(row_id), "updated_by": _clean(updated_by), "updated_at": _now()})


# ============================ SCRIPTS (fixed 1-6 / 1-12) ====================

def read_scripts(player_id, season_label, cycle) -> pd.DataFrame:
    """One row per script_number 1..N_SCRIPTS (fixed order), goal/measurable/
    script_type blank ("") for any script with no saved row yet."""
    ensure_tables()
    df = query_df(
        f"SELECT script_number, goal, measurable, script_type, pitch_design_result "
        f"FROM {SCRIPTS_TABLE} WHERE {_key_where()}",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})
    by_num = {int(r["script_number"]): r for _, r in df.iterrows()} if not df.empty else {}
    rows = []
    for n in range(1, N_SCRIPTS + 1):
        r = by_num.get(n)
        rows.append({
            "script_number": n,
            "goal": "" if r is None or pd.isna(r["goal"]) else str(r["goal"]),
            "measurable": "" if r is None or pd.isna(r["measurable"]) else str(r["measurable"]),
            "script_type": "" if r is None or pd.isna(r["script_type"]) else str(r["script_type"]),
            "pitch_design_result": "" if r is None or pd.isna(r["pitch_design_result"])
                                   else str(r["pitch_design_result"]),
        })
    return pd.DataFrame(rows)


def upsert_scripts(player_id, season_label, cycle, rows: list[dict], updated_by=None) -> None:
    """`rows`: [{"script_number","goal","measurable","script_type",
    "pitch_design_result"}, ...]. `pitch_design_result` is the single
    end-of-bullpen Trackman-average number a coach types for a Pitch
    Design script (no per-pitch Result there -- see `script_pitch_table`);
    blank/unused for Velo/Execution scripts."""
    pid, sl = int(player_id), season_label
    resolved = [{"player_id": pid, "season_label": sl, "cycle": cycle,
                "script_number": int(row["script_number"]), "goal": row.get("goal"),
                "measurable": row.get("measurable"), "script_type": row.get("script_type"),
                "pitch_design_result": row.get("pitch_design_result")}
               for row in rows
               if row.get("script_number") is not None and 1 <= int(row["script_number"]) <= N_SCRIPTS]
    _multi_row_upsert(SCRIPTS_TABLE, ("player_id", "season_label", "cycle", "script_number"),
                      ("goal", "measurable", "script_type", "pitch_design_result"),
                      resolved, updated_by)


def _reindex_script_rows(df: pd.DataFrame) -> pd.DataFrame:
    """df -> exactly N_SCRIPT_ROWS rows (1..12, fixed order), blank ("") for
    any row_num with no saved row. Shared by `read_script_rows` (one script)
    and `read_all_script_rows` (all six, batched)."""
    by_num = {int(r["row_num"]): r for _, r in df.iterrows()} if not df.empty else {}
    rows = []
    for n in range(1, N_SCRIPT_ROWS + 1):
        r = by_num.get(n)
        rows.append({
            "row_num": n,
            "pitch_type": "" if r is None or pd.isna(r["pitch_type"]) else str(r["pitch_type"]),
            "ball_info": "" if r is None or pd.isna(r["ball_info"]) else str(r["ball_info"]),
            "info": "" if r is None or pd.isna(r["info"]) else str(r["info"]),
            "result": "" if r is None or pd.isna(r["result"]) else str(r["result"]),
        })
    return pd.DataFrame(rows)


def read_script_rows(player_id, season_label, cycle, script_number) -> pd.DataFrame:
    """One row per row_num 1..N_SCRIPT_ROWS (fixed order) for one script.
    Rendering all six scripts should use `read_all_script_rows` instead --
    one query beats six for that case."""
    ensure_tables()
    df = query_df(
        f"SELECT row_num, pitch_type, ball_info, info, result FROM {SCRIPT_ROWS_TABLE} "
        f"WHERE {_key_where()} AND script_number = :script_number",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle,
         "script_number": int(script_number)})
    return _reindex_script_rows(df)


def read_all_script_rows(player_id, season_label, cycle) -> dict:
    """{script_number: 12-row DataFrame} for ALL N_SCRIPTS scripts in ONE
    query -- the page renders all six at once, so this replaces what used
    to be six separate `read_script_rows` round trips with one."""
    ensure_tables()
    df = query_df(
        f"SELECT script_number, row_num, pitch_type, ball_info, info, result "
        f"FROM {SCRIPT_ROWS_TABLE} WHERE {_key_where()}",
        {"player_id": int(player_id), "season_label": season_label, "cycle": cycle})
    by_script = ({n: g for n, g in df.groupby("script_number")} if not df.empty else {})
    return {n: _reindex_script_rows(by_script.get(n, pd.DataFrame(
        columns=["row_num", "pitch_type", "ball_info", "info", "result"])))
            for n in range(1, N_SCRIPTS + 1)}


def _resolve_script_rows(player_id, season_label, cycle, script_number, rows: list[dict]) -> list:
    pid = int(player_id)
    return [{"player_id": pid, "season_label": season_label, "cycle": cycle,
             "script_number": int(script_number), "row_num": int(row["row_num"]),
             "pitch_type": row.get("pitch_type"), "ball_info": row.get("ball_info"),
             "info": row.get("info"), "result": row.get("result")}
            for row in rows
            if row.get("row_num") is not None and 1 <= int(row["row_num"]) <= N_SCRIPT_ROWS]


def upsert_script_rows(player_id, season_label, cycle, script_number, rows: list[dict],
                       updated_by=None) -> None:
    """`rows`: [{"row_num","pitch_type","ball_info","info","result"}, ...]
    for ONE script. Saving all six scripts at once should use
    `upsert_all_script_rows` instead -- one round trip beats six."""
    resolved = _resolve_script_rows(player_id, season_label, cycle, script_number, rows)
    _multi_row_upsert(SCRIPT_ROWS_TABLE,
                      ("player_id", "season_label", "cycle", "script_number", "row_num"),
                      ("pitch_type", "ball_info", "info", "result"), resolved, updated_by)


def upsert_all_script_rows(player_id, season_label, cycle, script_pitch_rows: dict,
                           updated_by=None) -> None:
    """`script_pitch_rows`: {script_number: [12 row dicts]} for ALL scripts
    being saved at once -- one multi-row statement covering every script's
    rows together (up to N_SCRIPTS * N_SCRIPT_ROWS = 72 rows), instead of
    one upsert per script (which was itself already one round trip per row
    before `_multi_row_upsert` -- see that function's docstring for the
    measured cost this replaces)."""
    resolved = []
    for script_number, rows in script_pitch_rows.items():
        resolved.extend(_resolve_script_rows(player_id, season_label, cycle, script_number, rows))
    _multi_row_upsert(SCRIPT_ROWS_TABLE,
                      ("player_id", "season_label", "cycle", "script_number", "row_num"),
                      ("pitch_type", "ball_info", "info", "result"), resolved, updated_by)


def get_script_template(script_type: str) -> list[dict]:
    """[{row_num, pitch_type, ball_info, info, result}, ...] archived for
    this script_type, oldest row_num first -- [] if nothing's been
    archived for it yet. Non-blank rows only -- a template is meant to be
    the useful starting content for a new script, not padding. `result` always
    comes back "" -- a template is a starting point for a NEW bullpen, so
    a previous bullpen's actual recorded results never carry over (see
    `save_script_template`, which never persists them either)."""
    if not script_type:
        return []
    ensure_tables()
    df = query_df(
        f"SELECT row_num, pitch_type, ball_info, info FROM {SCRIPT_TEMPLATES_TABLE} "
        f"WHERE script_type = :t ORDER BY row_num",
        {"t": script_type})
    if df.empty:
        return []
    return [{"row_num": int(r["row_num"]),
             "pitch_type": "" if pd.isna(r["pitch_type"]) else str(r["pitch_type"]),
             "ball_info": "" if pd.isna(r["ball_info"]) else str(r["ball_info"]),
             "info": "" if pd.isna(r["info"]) else str(r["info"]), "result": ""}
            for _, r in df.iterrows()]


def save_script_template(script_type: str, rows: list[dict], updated_by=None) -> None:
    """Archives `rows` (a script's current pitch rows) as THE shared
    template for `script_type` -- team-wide, overwrites whatever was
    archived before, no history (see SCRIPT_TEMPLATES_TABLE's comment).
    Blank rows are dropped rather than saved, and any old template rows
    past the new (shorter) content are deleted, so re-archiving a script
    that's since been trimmed doesn't leave stale trailing rows behind."""
    if not script_type:
        return
    ensure_tables()
    non_blank = [row for row in rows
                if any((row.get(k) or "").strip() for k in ("pitch_type", "ball_info", "info"))]
    with get_engine().begin() as conn:
        conn.execute(text(f"DELETE FROM {SCRIPT_TEMPLATES_TABLE} WHERE script_type = :t"),
                    {"t": script_type})
    # Renumbered 1..len, not the source script's own row_num values -- a
    # blank row in the MIDDLE of the source (row 2 blank, row 3 filled)
    # would otherwise leave a gap (row_num 1, 3) in the template, which
    # breaks `tables.script_pitch_table`'s "row_num matches position"
    # assumption once it's pulled back into a fresh script.
    resolved = [{"script_type": script_type, "row_num": idx,
                "pitch_type": row.get("pitch_type"), "ball_info": row.get("ball_info"),
                "info": row.get("info")}
               for idx, row in enumerate(non_blank, start=1)]
    _multi_row_upsert(SCRIPT_TEMPLATES_TABLE, ("script_type", "row_num"),
                      ("pitch_type", "ball_info", "info"), resolved, updated_by)


# ============================ DRILL CATALOG ==================================

_DRILL_SEEDED = False


def _seed_drill_catalog() -> None:
    """One-time (per process) INSERT IGNORE of the old hardcoded
    FEET_DRILL_OPTIONS into the coach-managed catalog table, so switching
    the dropdown over to a DB-backed list doesn't blank out everyone's
    existing options on first deploy. Safe to call repeatedly -- IGNORE
    skips names already present (the UNIQUE KEY on `name`)."""
    global _DRILL_SEEDED
    if _DRILL_SEEDED:
        return
    ensure_tables()
    now = _now()
    value_groups, params = [], {}
    for i, name in enumerate(FEET_DRILL_OPTIONS):
        params[f"name_{i}"] = name
        params[f"created_at_{i}"] = now
        value_groups.append(f"(:name_{i}, 1, NULL, :created_at_{i})")
    sql = text(f"""
        INSERT IGNORE INTO {DRILL_CATALOG_TABLE} (name, active, created_by, created_at)
        VALUES {', '.join(value_groups)}
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, params)
    _DRILL_SEEDED = True


def read_drill_options(*, active_only: bool = True) -> list[str]:
    """Names for the Feet Set/Feet Moving/Work Day dropdowns, seeded from
    the original FEET_DRILL_OPTIONS list on first call, coach-editable
    (add_drill_option/deactivate_drill_option) after that."""
    _seed_drill_catalog()
    where = "WHERE active = 1" if active_only else ""
    df = query_df(f"SELECT name FROM {DRILL_CATALOG_TABLE} {where} ORDER BY name")
    return [] if df.empty else list(df["name"])


def add_drill_option(name: str, created_by=None) -> None:
    """Adds a new drill to the shared catalog (or reactivates it, if a
    coach previously deactivated a drill of the same name). Blank names are
    ignored."""
    name = (name or "").strip()
    if not name:
        return
    _seed_drill_catalog()
    sql = text(f"""
        INSERT INTO {DRILL_CATALOG_TABLE} (name, active, created_by, created_at)
        VALUES (:name, 1, :created_by, :created_at)
        ON DUPLICATE KEY UPDATE active = 1, created_by = VALUES(created_by),
                                created_at = VALUES(created_at)
    """)
    with get_engine().begin() as conn:
        conn.execute(sql, {"name": name, "created_by": _clean(created_by), "created_at": _now()})


def deactivate_drill_option(name: str) -> None:
    """Soft-delete: hides `name` from future dropdown choices without
    touching any plan that already saved it as text."""
    _seed_drill_catalog()
    with get_engine().begin() as conn:
        conn.execute(text(f"UPDATE {DRILL_CATALOG_TABLE} SET active = 0 WHERE name = :name"),
                    {"name": name})


# ============================ VIDEO LIBRARY ==================================
# Shared, coach-managed titled-link library for Recovery Protocols / Gas
# Station (see VIDEO_CATEGORIES + MAX_VIDEO_BYTES above for why bytes live
# in the DB for now).

def list_videos(category: str | None = None, *, active_only: bool = True) -> pd.DataFrame:
    """id/title/category/drill_category/link_url/size_bytes/created_at for
    the video library -- never selects `data` (the blob) so listing stays
    cheap even with a lot of clips; fetch one uploaded clip's bytes with
    `get_video`. `drill_category` is "" (never NULL) for a Recovery video or
    an older Gas Station upload from before drill categories existed -- the
    Gas Station filter dropdown treats that the same as any other value it
    doesn't recognize (shown, just not matched by a specific filter pick).
    `link_url` is "" (never NULL) for an uploaded (not linked) video --
    `layout.video_list_or_empty` uses its presence to decide whether a title
    opens the shared modal (an upload) or the link in a new tab (a link,
    e.g. Google Drive -- see `add_video_link`)."""
    ensure_tables()
    where = ["active = 1"] if active_only else []
    params = {}
    if category is not None:
        where.append("category = :category")
        params["category"] = category
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    df = query_df(
        f"SELECT id, title, category, drill_category, link_url, size_bytes, created_at "
        f"FROM {VIDEOS_TABLE} {clause} ORDER BY created_at DESC", params)
    if not df.empty:
        df["drill_category"] = df["drill_category"].fillna("")
        df["link_url"] = df["link_url"].fillna("")
    return df


def get_video(video_id) -> dict | None:
    """{"title","mimetype","data"} (raw bytes) for one video, or None if the
    id doesn't exist, was deactivated, or is a link-based video (see
    `add_video_link`) with no bytes of its own to stream. Used only by the
    streaming route -- never loaded onto the page itself."""
    ensure_tables()
    df = query_df(
        f"SELECT title, mimetype, data FROM {VIDEOS_TABLE} "
        f"WHERE id = :id AND active = 1 AND data IS NOT NULL",
        {"id": int(video_id)})
    if df.empty:
        return None
    r = df.iloc[0]
    return {"title": r["title"], "mimetype": r["mimetype"] or "video/mp4", "data": r["data"]}


def add_video(title: str, category: str, mimetype: str, data: bytes, created_by=None,
             drill_category: str | None = None) -> int:
    """Stores one video's bytes; returns the new row's id. Raises
    ValueError for an oversized file, an unrecognized category, or a
    `drill_category` outside GAS_STATION_DRILL_CATEGORIES -- callers (the
    upload callback) should catch that and show it as a status message, not
    a stack trace. `drill_category` is only meaningful for category="Gas
    Station" (see GAS_STATION_DRILL_CATEGORIES); pass None for a Recovery
    upload, or leave it None on a Gas Station one if the coach didn't pick
    a drill category -- it just won't show under any filter tab."""
    if category not in VIDEO_CATEGORIES:
        raise ValueError(f"unknown video category: {category!r}")
    if drill_category and drill_category not in GAS_STATION_DRILL_CATEGORIES:
        raise ValueError(f"unknown drill category: {drill_category!r}")
    if not data:
        raise ValueError("no file data")
    if len(data) > MAX_VIDEO_BYTES:
        raise ValueError(f"file is {len(data) / 1e6:.0f} MB, over the "
                         f"{MAX_VIDEO_BYTES / 1e6:.0f} MB limit")
    ensure_tables()
    sql = text(f"""
        INSERT INTO {VIDEOS_TABLE} (title, category, drill_category, mimetype, size_bytes,
                                    data, active, created_by, created_at)
        VALUES (:title, :category, :drill_category, :mimetype, :size_bytes, :data, 1,
                :created_by, :created_at)
    """)
    with get_engine().begin() as conn:
        result = conn.execute(sql, {
            "title": (title or "Untitled").strip() or "Untitled", "category": category,
            "drill_category": _clean(drill_category),
            "mimetype": mimetype, "size_bytes": len(data), "data": data,
            "created_by": _clean(created_by), "created_at": _now(),
        })
        return int(result.lastrowid)


def add_video_link(title: str, category: str, url: str, created_by=None,
                   drill_category: str | None = None) -> int:
    """Stores a titled LINK (no file, no bytes) -- for a video hosted
    somewhere the app has no business re-hosting, e.g. a Google Drive share
    link (2026-09-16: Brad's "Prescription Links" -- confirmed these open in
    a new tab rather than an inline player, so there's no embedding to
    build; `layout.video_list_or_empty` just renders an `<a target="_blank">`
    instead of the modal-opening button an upload gets). Same category/
    drill_category validation as `add_video`; raises ValueError for an
    unrecognized category, an unrecognized drill_category, or a blank URL."""
    if category not in VIDEO_CATEGORIES:
        raise ValueError(f"unknown video category: {category!r}")
    if drill_category and drill_category not in GAS_STATION_DRILL_CATEGORIES:
        raise ValueError(f"unknown drill category: {drill_category!r}")
    url = (url or "").strip()
    if not url:
        raise ValueError("no link URL")
    ensure_tables()
    sql = text(f"""
        INSERT INTO {VIDEOS_TABLE} (title, category, drill_category, link_url, active,
                                    created_by, created_at)
        VALUES (:title, :category, :drill_category, :link_url, 1, :created_by, :created_at)
    """)
    with get_engine().begin() as conn:
        result = conn.execute(sql, {
            "title": (title or "Untitled").strip() or "Untitled", "category": category,
            "drill_category": _clean(drill_category), "link_url": url,
            "created_by": _clean(created_by), "created_at": _now(),
        })
        return int(result.lastrowid)


def deactivate_video(video_id) -> None:
    """Soft-delete: hides the video from the library without dropping the
    row (mirrors deactivate_drill_option)."""
    ensure_tables()
    with get_engine().begin() as conn:
        conn.execute(text(f"UPDATE {VIDEOS_TABLE} SET active = 0 WHERE id = :id"),
                    {"id": int(video_id)})


# ============================ ONE-CLICK SAVE ================================

def save_all(player_id, season_label, cycle, *, plan_fields=None, engine_rows=None,
            gas_rows=None, script_fields=None, script_pitch_rows=None, pen_rows=None,
            movement_rows=None, updated_by=None) -> None:
    """Persist every edited section in one call -- the page's single Save
    button. Every argument is optional so a caller/test can persist just one
    section; the callback always passes all of them.

    `engine_rows`: [{"metric_key", "base_value", "now_value"}, ...] -- see
    `upsert_engine_metrics`.
    `script_fields`: {script_number: {"goal", "measurable", "script_type"}}.
    `script_pitch_rows`: {script_number: [12 row dicts]}.
    `movement_rows`: {script_number: [movement row dicts]} -- see
    `save_movement`; only Pitch Design scripts have a movement table in the
    UI, but any script_number key here is saved the same way.
    """
    if plan_fields is not None:
        upsert_plan(player_id, season_label, cycle, plan_fields, updated_by=updated_by)
    if engine_rows is not None:
        def _nows(season, cyc):
            return {r["metric_key"]: r["now_value"]
                    for r in read_engine_metrics(player_id, season, cyc).to_dict("records")}
        before = _nows(season_label, cycle)
        if all(v is None for v in before.values()):
            # A new cycle saved from the plan it carried over: numbers that
            # didn't change since then aren't a new test.
            prev = previous_plan(list_plans(player_id), season_label, cycle)
            if prev:
                before = _nows(*prev)
        upsert_engine_metrics(player_id, season_label, cycle, engine_rows, updated_by=updated_by)
        record_engine_readings(player_id, season_label, cycle, engine_rows, before,
                               updated_by=updated_by)
    if gas_rows is not None:
        replace_gas_station(player_id, season_label, cycle, gas_rows, updated_by=updated_by)
    if script_fields is not None:
        rows = [{"script_number": n, **fields} for n, fields in script_fields.items()]
        upsert_scripts(player_id, season_label, cycle, rows, updated_by=updated_by)
    if script_pitch_rows is not None:
        upsert_all_script_rows(player_id, season_label, cycle, script_pitch_rows,
                               updated_by=updated_by)
    if pen_rows is not None:
        save_pen_results(player_id, season_label, cycle, pen_rows, updated_by=updated_by)
    if movement_rows is not None:
        for script_number, rows in movement_rows.items():
            save_movement(player_id, season_label, cycle, script_number, rows,
                          updated_by=updated_by)
