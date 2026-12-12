"""Seed the "Player Example" demo pitcher's Built on the Bluff plan (2026-10-04,
Brad: a made-up player coaches can show recruits and test on, filled in as
if he'd thrown every script several times this fall).

All values are invented -- not copied from any real player -- but kept inside
the ranges the real roster's plans actually use (engine strength/ROM numbers,
script goals/measurables, pen-result values, movement shapes). The demo
player's id (`splash_report.DEMO_PLAYER_ID`) is far outside the roster's id
range and appears only in the Bluff page's player dropdown.

Writes go through the same `splash_report` functions the page's own Save
button uses. Dry run by default. Refuses to overwrite once the demo plan
exists (coaches may have edited it since) unless `--force` is passed.

2026-12-11: also a Winter plan (the Plan dropdown opens on the current cycle),
dated engine readings for the trend charts, and a Day Plan & Calendar program.
The program lives in the app DB, so run this ON the server.

Run: python scripts/seed_player_example.py [--apply] [--force]
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(ROOT, ".env"))

from app.data import splash_report as SR  # noqa: E402

SEASON = "2026/2027"
CYCLE = "Fall"

PLAN = {
    "vision_statement": "Hold 91-93 mph deep into outings\n"
                        "Land the slider for a strike in any count\n"
                        "Add 10 lbs by the end of the fall",
    "training_goals": "FB Avg Velo 92 mph\nFPS 62%\nPre2K Zone 52%\nDevelop gyro SL",
    "feet_set": "Partner Decels (Green x8)\n"
                "Front-Foot Elevated Figure 8's (Blue x6)\n"
                "Water Bag Lateral Step Back (x5)",
    "feet_moving": "Rotational StepBack (Yellow/Baseball x4)\n"
                   "Walking Windup (Yellow/Baseball x4)\n"
                   "Roll-Ins (Yellow/Baseball x4)",
    "work_day": "MedBall Split Stance Shotput (x5)\n"
                "MedBall Stepbacks Shotput (x5)\n"
                "MedBall w/CVB Drive Leg (x5)",
}

# Start of fall -> latest test. Both move from the yellow toward/into the green
# band of ENGINE_THRESHOLDS, which is what a fall of work should look like.
ENGINE = [
    ("IR", 57.4, 63.1), ("ER", 30.9, 36.2), ("Scaption", 29.2, 33.8), ("Grip", 39.6, 43.0),
    ("IROM", 53.0, 58.0), ("EROM", 112.0, 119.0), ("ScaptionROM", 188.0, 196.0),
    ("TotalArc", 172.0, 183.0),
]

GAS = [
    {"need": "Upper Body Strength", "exercise": "Prone W Lift", "sets_reps": "3x12",
     "notes": "Slow eccentric"},
    {"need": "Upper Body Strength", "exercise": "Half Kneeling Internal Rotations",
     "sets_reps": "3x10", "notes": "Light band"},
    {"need": "Upper Body Strength", "exercise": "Elevated Single Arm Serratus Press",
     "sets_reps": "3x8", "notes": None},
    {"need": "Forearm Strength", "exercise": "Weighted Wrist Extensions", "sets_reps": "3x15",
     "notes": "5lb DB"},
    {"need": "Forearm Strength", "exercise": "Wrist Flexion Isometric Holds",
     "sets_reps": "3x20 sec", "notes": None},
]

SCRIPTS = [
    {"script_number": 1, "script_type": "Velo", "goal": "FB Avg Velo 92 mph",
     "measurable": "Max FB Velo", "pitch_design_result": None},
    {"script_number": 2, "script_type": "Velo", "goal": "FB Avg Velo 92 mph",
     "measurable": "Avg FB Velo (Ladder)", "pitch_design_result": None},
    {"script_number": 3, "script_type": "Execution", "goal": "FPS 62%",
     "measurable": "0-0 Count Win%", "pitch_design_result": None},
    {"script_number": 4, "script_type": "Execution", "goal": "Pre2K Zone 52%",
     "measurable": "OS InZone%", "pitch_design_result": None},
    {"script_number": 5, "script_type": "Execution", "goal": "Pre2K Zone 52%",
     "measurable": "2/3 Win%", "pitch_design_result": None},
    {"script_number": 6, "script_type": "Pitch Design", "goal": "Develop gyro SL",
     "measurable": "SL Avg Velo", "pitch_design_result": "84.9"},
]


def _rows(*rows):
    """Pads to the fixed 12-row script with blank rows."""
    out = [{"row_num": i, "pitch_type": p, "ball_info": b, "info": n, "result": r}
           for i, (p, b, n, r) in enumerate(rows, start=1)]
    out += [{"row_num": i, "pitch_type": "", "ball_info": "", "info": "", "result": ""}
            for i in range(len(out) + 1, SR.N_SCRIPT_ROWS + 1)]
    return out


SCRIPT_ROWS = {
    1: _rows(("Shuffle", "6 oz", "100%", "86.9"), ("Shuffle", "6 oz", "100%", "87.4"),
             ("Shuffle", "5 oz", "100%", "89.8"), ("Shuffle", "5 oz", "100%", "90.3"),
             ("Wind Up", "Baseball", "100%", "92.6"), ("Wind Up", "Baseball", "100%", "93.1"),
             ("Choice", "Baseball", "100%", "93.4"), ("Choice", "4 oz", "100%", "94.8"),
             ("Choice", "4 oz", "100%", "95.2"), ("Wind Up", "Baseball", "100%", "92.9")),
    2: _rows(("Shuffle", "Baseball", "80%", "87.1"), ("Shuffle", "Baseball", "85%", "88.6"),
             ("Wind Up", "Baseball", "90%", "89.9"), ("Wind Up", "Baseball", "95%", "91.2"),
             ("Wind Up", "Baseball", "100%", "92.4"), ("Stretch", "Baseball", "100%", "91.8"),
             ("Stretch", "Baseball", "100%", "92.0"), ("Wind Up", "Baseball", "100%", "92.7"),
             ("Wind Up", "Baseball", "95%", "91.1"), ("Wind Up", "Baseball", "100%", "92.3")),
    3: _rows(("FB", "Glove-side", "0-0", "W"), ("FB", "Arm-side", "0-0", "W"),
             ("SL", "Back foot", "0-0", "L"), ("FB", "Up", "0-0", "W"),
             ("CH", "Arm-side low", "0-0", "W"), ("FB", "Glove-side", "0-0", "L"),
             ("SL", "Glove-side", "0-0", "W"), ("FB", "Arm-side", "0-0", "W"),
             ("FB", "Down", "0-0", "W"), ("CH", "Arm-side low", "0-0", "L")),
    4: _rows(("SL", "Glove-side", "0-0", "In"), ("CH", "Arm-side", "1-0", "In"),
             ("SL", "Back foot", "0-1", "Out"), ("SL", "Glove-side", "1-1", "In"),
             ("CH", "Down", "0-0", "In"), ("SL", "Middle", "1-0", "In"),
             ("CH", "Arm-side", "1-1", "Out"), ("SL", "Glove-side", "0-1", "In"),
             ("CH", "Down", "2-1", "In"), ("SL", "Glove-side", "0-0", "Out")),
    5: _rows(("FB", "Up", "2-1", "W"), ("SL", "Glove-side", "1-2", "W"),
             ("FB", "Arm-side", "3-1", "L"), ("CH", "Down", "2-2", "W"),
             ("FB", "Glove-side", "2-0", "W"), ("SL", "Back foot", "0-2", "W"),
             ("FB", "Up", "3-2", "L"), ("CH", "Arm-side low", "1-2", "W"),
             ("FB", "Down", "2-1", "W"), ("SL", "Glove-side", "2-2", "L")),
    6: _rows(("SL", "Gyro grip", "Spike", ""), ("SL", "Gyro grip", "Spike", ""),
             ("SL", "Gyro grip", "Bullet", ""), ("SL", "Gyro grip", "Bullet", ""),
             ("SL", "Gyro grip", "Bullet", ""), ("SL", "Gyro grip", "Full intent", ""),
             ("SL", "Gyro grip", "Full intent", ""), ("SL", "Gyro grip", "Full intent", ""),
             ("FB", "4-seam", "Tunnel check", ""), ("SL", "Gyro grip", "Full intent", "")),
}

# Each script thrown 6 times across the fall, trending toward its goal with
# realistic bullpen-to-bullpen noise. Velo/pitch-design values are mph,
# execution values are %.
PEN = {
    1: [("2026-08-27", 91.6), ("2026-09-03", 92.3), ("2026-09-10", 92.0), ("2026-09-17", 93.1),
        ("2026-09-24", 93.8), ("2026-10-01", 94.4)],
    2: [("2026-08-28", 87.9), ("2026-09-04", 88.6), ("2026-09-11", 89.4), ("2026-09-18", 89.1),
        ("2026-09-25", 90.2), ("2026-10-02", 90.8)],
    3: [("2026-08-29", 55.0), ("2026-09-05", 61.0), ("2026-09-12", 58.0), ("2026-09-19", 66.0),
        ("2026-09-26", 70.0), ("2026-10-02", 74.0)],
    4: [("2026-08-30", 34.0), ("2026-09-06", 39.0), ("2026-09-13", 45.0), ("2026-09-20", 43.0),
        ("2026-09-27", 49.0), ("2026-10-03", 53.0)],
    5: [("2026-08-31", 44.0), ("2026-09-07", 48.0), ("2026-09-14", 52.0), ("2026-09-21", 57.0),
        ("2026-09-28", 55.0), ("2026-10-03", 61.0)],
    6: [("2026-09-01", 81.8), ("2026-09-08", 82.6), ("2026-09-15", 83.1), ("2026-09-22", 83.9),
        ("2026-09-29", 84.3), ("2026-10-03", 84.9)],
}

# Several sessions per pitch type with natural session-to-session scatter
# (so each pitch type gets a real shape on the movement chart): fastball on
# the velo scripts, slider + changeup on the off-speed and pitch-design ones,
# the slider drifting toward a tighter gyro shape over the fall.
MOVEMENT = {
    # Max-effort fastballs (Script 1) ride a little more than the ladder's.
    1: [("2026-08-27", "Fastball", 10.6, 18.9), ("2026-09-10", "Fastball", 9.2, 17.6),
        ("2026-09-17", "Fastball", 11.4, 18.2), ("2026-09-24", "Fastball", 9.9, 19.4),
        ("2026-10-01", "Fastball", 10.8, 17.9)],
    2: [("2026-08-28", "Fastball", 7.6, 15.9), ("2026-09-11", "Fastball", 9.1, 16.8),
        ("2026-09-18", "Fastball", 8.0, 14.7), ("2026-09-25", "Fastball", 6.9, 16.2),
        ("2026-10-02", "Fastball", 8.6, 15.4)],
    # His current sweepy slider and firm changeup on the off-speed script...
    4: [("2026-09-06", "Slider", -7.4, 4.6), ("2026-09-13", "Slider", -6.1, 3.1),
        ("2026-09-20", "Slider", -7.9, 3.4), ("2026-10-03", "Slider", -6.6, 5.0),
        ("2026-09-06", "Changeup", 15.8, 8.9), ("2026-09-20", "Changeup", 17.1, 7.6),
        ("2026-10-03", "Changeup", 16.2, 9.6)],
    # ...versus the tighter gyro slider being built on the pitch-design script.
    6: [("2026-09-01", "Slider", -3.6, 1.9), ("2026-09-08", "Slider", -2.1, 0.4),
        ("2026-09-15", "Slider", -2.9, 2.3), ("2026-09-22", "Slider", -1.2, 0.9),
        ("2026-09-29", "Slider", -1.9, -0.6), ("2026-10-03", "Slider", -0.8, 0.6),
        ("2026-09-15", "Changeup", 12.9, 5.8), ("2026-09-29", "Changeup", 14.1, 4.6),
        ("2026-10-03", "Changeup", 13.4, 6.7)],
}


WINTER = "Winter"
WINTER_PEN_DATES = ("2026-12-02", "2026-12-05", "2026-12-09")


def _winter_pens() -> dict:
    """Each script's last three fall values, nudged a touch better, thrown
    in early December (2026-12-11: the Plan dropdown opens on Winter)."""
    out = {}
    for n, sessions in PEN.items():
        last = [v for _, v in sessions[-3:]]
        step = 0.3 if last[-1] > 80 else 1.0
        out[n] = [(d, round(v + step * (i + 1), 1))
                  for i, (d, v) in enumerate(zip(WINTER_PEN_DATES, last))]
    return out


def _winter_movement() -> dict:
    out = {}
    for n, rows in MOVEMENT.items():
        last_day = max(d for d, *_ in rows)
        latest = [r for r in rows if r[0] == last_day]
        out[n] = [(d, t, hb, ivb) for d in WINTER_PEN_DATES for _, t, hb, ivb in latest]
    return out


def engine_readings() -> list[tuple]:
    """(date, cycle, metric_key, value): a retest every two weeks from Aug 27,
    drifting from Base to Now with some noise, for the Build the Engine
    trend charts."""
    import random
    from datetime import date, timedelta
    rng = random.Random(7)
    dates = [date(2026, 8, 27) + timedelta(days=14 * i) for i in range(8)]
    out = []
    for k, b, n in ENGINE:
        for i, d in enumerate(dates):
            frac = i / (len(dates) - 1)
            v = n if i == len(dates) - 1 else b + (n - b) * frac + rng.uniform(-1, 1) * (n - b) * 0.15
            out.append((d, "Fall" if d.month < 12 else WINTER, k, round(v, 1)))
    return out


def _save_cycle(pid, cycle, pens, movement, engine_rows):
    SR.save_all(
        pid, SEASON, cycle,
        plan_fields=PLAN,
        engine_rows=engine_rows,
        gas_rows=[dict(r) for r in GAS],
        script_fields={s["script_number"]: {k: v for k, v in s.items() if k != "script_number"}
                       for s in SCRIPTS},
        script_pitch_rows=SCRIPT_ROWS,
        pen_rows=[{"script_number": n, "pen_date": d, "value": v}
                  for n, sessions in pens.items() for d, v in sessions],
        movement_rows={n: [{"pen_date": d, "pitch_type": t, "hb": hb, "ivb": ivb}
                           for d, t, hb, ivb in rows] for n, rows in movement.items()},
    )


def seed_program(pid, today, app=None) -> bool:
    """Day Plan & Calendar: a 10-week program starting 4 weeks back, most
    past boxes ticked and arm feel mostly 4s and 5s. App DB, so this part
    must run on the server that serves the app. False if one exists."""
    import random
    from datetime import timedelta

    from app import create_app
    from app.data import pitching_program as P
    with (app or create_app()).app_context():
        if P.program_start(pid) is not None:
            return False
        rng = random.Random(42)
        start = P.monday_of(today) - timedelta(weeks=4)
        P.build_program(pid, start, 10)
        P.save_day(pid, start + timedelta(weeks=2, days=1), "WB Velo",
                   [P.SPRINT_PLYO, P.LIFT_A], note="Bump the water bag to 8 lb this week.")
        P.save_template("Recovery", "recovery",
                        P.get_template("Recovery")["items"]
                        + [{"section": "Recovery", "title": "Elbow flexor band work",
                            "rx": "2 × 15 each arm", "note": "Just for this pitcher"}],
                        player_id=pid)
        feel = [5, 4, 4, 5, 3, 4, 5, 4, 2, 4, 5, 5, 4, 3, 4, 5, 4, 4, 5, 4, 4, 5, 3, 4, 5, 4, 4, 5]
        i = 0
        for offset in range((today - start).days + 1):
            day = start + timedelta(days=offset)
            plan = P.checklist(pid, day)
            if plan is None or plan["kind"] == "off":
                continue
            P.set_arm_feel(pid, day, feel[i % len(feel)])
            i += 1
            keys = [k for items in plan["sections"].values() for it in items for k in it["keys"]]
            share = 1.0 if day < today - timedelta(days=7) and rng.random() < 0.7 else 0.8
            if day == today:
                share = 0.35
            for k in keys:
                if rng.random() < share:
                    P.toggle_box(pid, day, k)
    return True


def main(apply: bool, force: bool, app=None) -> int:
    """Each part is skipped when it's already there (coaches may have edited
    it), unless --force."""
    from datetime import date
    pid = SR.DEMO_PLAYER_ID
    ENG = [{"metric_key": k, "base_value": b, "now_value": n} for k, b, n in ENGINE]
    readings = engine_readings()
    latest = {k: v for d, c, k, v in sorted(readings)}
    winter_eng = [{"metric_key": k, "base_value": n, "now_value": latest[k]} for k, _, n in ENGINE]
    have = {c: (SR.read_scripts(pid, SEASON, c)["goal"] != "").any() for c in ("Fall", WINTER)}
    have_readings = not SR.query_df(
        f"SELECT 1 FROM {SR.READINGS_TABLE} WHERE player_id = :p LIMIT 1", {"p": pid}).empty
    todo = [("Fall plan", force or not have["Fall"]),
            ("Winter plan", force or not have[WINTER]),
            (f"{len(readings)} dated engine readings", force or not have_readings),
            ("Day Plan & Calendar program (app DB)", True)]
    print(f"{SR.DEMO_PLAYER_NAME} ({pid}), {SEASON}:")
    for what, do in todo:
        print(f"  {what}: {'seed' if do else 'already there, skip'}")
    if not apply:
        print("Dry run -- nothing written. Re-run with --apply.")
        return 0
    if todo[0][1]:
        _save_cycle(pid, "Fall", PEN, MOVEMENT, ENG)
    if todo[1][1]:
        _save_cycle(pid, WINTER, _winter_pens(), _winter_movement(), winter_eng)
    if todo[2][1]:
        for d, cycle, k, v in readings:
            SR.record_engine_readings(pid, SEASON, cycle, [{"metric_key": k, "now_value": v}],
                                      previous={}, on=d)
    print("  program:", "seeded" if seed_program(pid, date.today(), app) else "already there, skip")
    print("Seeded. Restart the app (sudo systemctl restart paw) so it re-reads.")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    sys.exit(main(apply="--apply" in args, force="--force" in args))
