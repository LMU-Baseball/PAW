import pandas as pd

from app.reports import dark_charts as DC
from app.reports import dark_report as DR


def test_pitch_names_and_colors():
    assert DC.pitch_name("ChangeUp") == "Changeup"
    assert DC.pitch_name("FourSeamFastBall") == "Fastball"
    assert DC.pitch_color("Fastball") != DC.pitch_color("Sinker")
    assert DC.pitch_color("Eephus") == DC._OTHER_COLOR


def test_donut_skips_empty_slices_and_handles_none():
    svg = DC.donut([("Fastball", 10), ("Sinker", 0), ("Slider", None)], big="10")
    assert svg.count("<path") == 0 and "circle" in svg  # one pitch -> full ring
    assert DC.donut([("Fastball", 3), ("Slider", 1)]).count("<path") == 2
    assert "<svg" in DC.donut([])


def test_zone_is_pitcher_view():
    df = pd.DataFrame({"name": ["Fastball"], "plate_loc_side": [1.0],
                       "plate_loc_height": [2.5]})
    svg = DC.zone_both(df, "name")
    # catcher-view +1 ft lands left of center in pitcher view
    x = float(svg.rsplit('<circle cx="', 1)[1].split('"')[0])
    assert x < 520 / 2


def test_zone_results_only_marks_contact():
    df = pd.DataFrame({"name": ["Fastball", "Slider", "Slider"],
                       "plate_loc_side": [0.0, 0.2, 0.1], "plate_loc_height": [2.5, 2.0, 3.0],
                       "batter_side": ["Right", "Right", "Left"]})
    contact = pd.Series(["Barrel", None, "Whiff"])
    rhh = DC.zone_results(df, "name", "Right", contact)
    assert "stroke-linecap=\"round\"/>" in rhh  # the barrel X
    assert rhh.count('<circle cx="') == 0      # the take isn't drawn


def test_goal_bar_text():
    assert DC.goal_bar(12.5, 27, lower_is_better=False)["text"] == "14.5 pts short"
    assert DC.goal_bar(12.5, 6, lower_is_better=True)["text"] == "6.5 pts over"
    assert DC.goal_bar(4.0, 7, lower_is_better=True)["good"] is True
    assert DC.goal_bar(None, 7, lower_is_better=True) == {"ok": False}


def test_split_name_and_date():
    assert DR.split_name("Bresaw, Ryan") == ("Ryan", "Bresaw")
    assert DR.split_name("Corbin Giesen") == ("Corbin", "Giesen")
    assert DR.long_date("2026-10-06") == "OCTOBER 6, 2026"


def test_missing_photo_is_blank_not_an_error():
    assert DR.photo_uri("") == ""
    assert DR.photo_uri("http://127.0.0.1:9/nope.jpg") == ""


def test_batters_use_the_silhouette_and_mirror_for_lefties():
    df = pd.DataFrame({"name": ["Fastball"], "plate_loc_side": [0.0], "plate_loc_height": [2.5],
                       "batter_side": ["Left"]})
    contact = pd.Series(["Whiff"])
    rhh = DC.zone_results(df, "name", "Right", contact)
    lhh = DC.zone_results(df, "name", "Left", contact)
    assert "<image" in rhh and "scale(-1,1)" not in rhh
    assert "scale(-1,1)" in lhh
    assert DC.zone_both(df, "name").count("<image") == 2


def test_long_names_get_the_fit_script():
    from app.reports import pitcher_postgame as PG  # noqa: F401  (template env)
    from app.reports.bullpen_report import _env
    html = _env.get_template("_dark.html").module.player_card(
        {"first": "Caleb", "last": "Sweeney-Longername", "hand": "LHP", "date": "X",
         "photo": "", "opponent": ""})
    assert "fit-name" in html and "scrollWidth" in html
