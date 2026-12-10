"""Velo-fatigue study: data prep, curves, rest/workload effects, and the
"velo below expected" flag prototype.

Pure functions over the two CSVs written by extract.py, so the notebook stays
thin and every step is testable. Descriptive velo analysis only -- nothing
here says anything about injury or health.

Key definitions (also stated in README.md):

* Pitcher identity = display name (`Pitcher`), not `PitcherId`: Trackman has
  logged ~two dozen LMU pitchers under more than one PitcherId (see
  app/data/bullpen.py and pitching_caps._sibling_pitcher_ids).
* Outing = one (GameID, pitcher name).
* Pitch N = the pitcher's Nth pitch of the outing, counting ALL pitch types,
  re-derived by ordering on PitchNo (GAMES.PitchNo is the game-level number).
* Fastball = four-seam or sinker family (cutters excluded).
* Season = spring season by calendar year; Aug-Dec games are "fall" and kept
  as their own season so fall-ball velo does not blend into spring baselines.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

FB_TAGGED = {"Fastball", "FourSeamFastBall", "Sinker", "TwoSeamFastBall",
             "OneSeamFastBall"}
FB_AUTO = {"Four-Seam", "Sinker", "Fastball"}
_UNTAGGED = {"", "Undefined", "Other", "nan", "None"}
VELO_MIN, VELO_MAX = 60.0, 105.0     # mph; outside this is a tracking glitch
OPEN_N = 15                          # pitches 1..15 define an outing's "opening" velo
BIN = 10                             # pitch-number bin width for curves


# --------------------------------------------------------------------------
# 1. Load + dedupe
# --------------------------------------------------------------------------
@dataclass
class DedupeReport:
    raw_rows: int = 0
    blank_date_dropped: int = 0
    blank_uid_kept: int = 0
    dup_uids: int = 0
    dup_rows_removed: int = 0
    pitcher_conflict_uids: int = 0
    pitcher_conflict_rows_dropped: int = 0
    final_rows: int = 0
    notes: list[str] = field(default_factory=list)

    def as_series(self) -> pd.Series:
        d = {k: v for k, v in self.__dict__.items() if k != "notes"}
        return pd.Series(d)


def dedupe_games(raw: pd.DataFrame) -> tuple[pd.DataFrame, DedupeReport]:
    """Remove duplicate pitches from a raw GAMES extract.

    Method (docs/DATABASE.md s4.1 explains why a blind dedupe is wrong):
    1. Drop rows with a blank Date (they cannot be placed in time).
    2. Rows with a BLANK PitchUID are NOT duplicates of each other -- they are
       one real game whose UIDs never populated -- so they are kept as-is.
    3. For each non-blank PitchUID appearing more than once:
       - if the copies name different pitchers, drop ALL copies (we cannot
         tell which attribution is the corrected one, and attributing a pitch
         to the wrong pitcher matters more here than losing it);
       - otherwise keep one copy. RelSpeed is identical across copies (per the
         audit), so which copy is kept only matters for ordering columns; we
         keep the one with the lowest PitchNo, deterministically.
    """
    rep = DedupeReport(raw_rows=len(raw))
    df = raw.copy()
    date_s = df["Date"].astype(str).str.strip()
    blank_date = df["Date"].isna() | date_s.isin(["", "nan", "None"])
    rep.blank_date_dropped = int(blank_date.sum())
    df = df[~blank_date]

    uid = df["PitchUID"].fillna("").astype(str).str.strip()
    blank_uid = uid == ""
    rep.blank_uid_kept = int(blank_uid.sum())
    keyed = df[~blank_uid].assign(_uid=uid[~blank_uid])

    counts = keyed["_uid"].value_counts()
    dup_ids = counts[counts > 1].index
    rep.dup_uids = int(len(dup_ids))
    dups = keyed[keyed["_uid"].isin(dup_ids)]
    n_pitchers = dups.groupby("_uid")["Pitcher"].nunique()
    conflict = n_pitchers[n_pitchers > 1].index
    rep.pitcher_conflict_uids = int(len(conflict))
    rep.pitcher_conflict_rows_dropped = int(keyed["_uid"].isin(conflict).sum())
    keyed = keyed[~keyed["_uid"].isin(conflict)]

    before = len(keyed)
    keyed = (keyed.sort_values(["_uid", "PitchNo"], kind="mergesort")
                  .drop_duplicates("_uid", keep="first"))
    rep.dup_rows_removed = before - len(keyed)

    out = pd.concat([keyed.drop(columns="_uid"), df[blank_uid]], ignore_index=True)
    rep.final_rows = len(out)
    return out, rep


def season_key(d: pd.Series) -> pd.Series:
    """'2025' for spring games, '2025F' for Aug-Dec (fall) games."""
    return d.dt.year.astype(str) + np.where(d.dt.month >= 8, "F", "")


def is_fastball(df: pd.DataFrame) -> pd.Series:
    tagged = df["TaggedPitchType"].fillna("").astype(str)
    auto = df["AutoPitchType"].fillna("").astype(str)
    untagged = tagged.isin(_UNTAGGED)
    return tagged.isin(FB_TAGGED) | (untagged & auto.isin(FB_AUTO))


def prepare_games(raw: pd.DataFrame) -> tuple[pd.DataFrame, DedupeReport]:
    """Dedupe, then add date/season, outing key, pitch_n and fastball flag.

    pitch_n is computed on ALL pitch types (a pitcher's 60th pitch is his 60th
    regardless of type). Returns every pitch; filter to `fb` for velo work.
    """
    df, rep = dedupe_games(raw)
    df = df.copy()
    df["date"] = pd.to_datetime(df["Date"], errors="coerce")
    bad = df["date"].isna()
    if bad.any():
        rep.notes.append(f"{int(bad.sum())} rows had an unparseable Date and were dropped")
        df = df[~bad]
    df["season"] = season_key(df["date"])
    df["pitcher"] = df["Pitcher"].astype(str).str.strip()
    df["outing"] = df["GameID"].astype(str) + "|" + df["pitcher"]
    df = df.sort_values(["outing", "PitchNo", "Time"], kind="mergesort")
    df["pitch_n"] = df.groupby("outing").cumcount() + 1
    # Inning of the outing (1 = the first inning this pitcher worked).
    first_inn = df.groupby("outing")["Inning"].transform("min")
    df["outing_inning"] = df["Inning"] - first_inn + 1
    df["fb"] = is_fastball(df)
    velo = pd.to_numeric(df["RelSpeed"], errors="coerce")
    df["velo"] = velo.where(velo.between(VELO_MIN, VELO_MAX))
    rep.final_rows = len(df)
    return df.reset_index(drop=True), rep


def fastballs(pitches: pd.DataFrame) -> pd.DataFrame:
    return pitches[pitches["fb"] & pitches["velo"].notna()].copy()


# --------------------------------------------------------------------------
# 2. Outing table + within-outing curves
# --------------------------------------------------------------------------
def outing_table(pitches: pd.DataFrame) -> pd.DataFrame:
    """One row per outing: date, season, total pitches, FB counts, opening
    velo (mean FB velo over pitches 1..OPEN_N), first-inning FB velo."""
    fb = fastballs(pitches)
    tot = pitches.groupby("outing").agg(
        pitcher=("pitcher", "first"), date=("date", "first"),
        season=("season", "first"), game_type=("GameType", "first"),
        pitches=("pitch_n", "max"))
    opening = fb[fb["pitch_n"] <= OPEN_N].groupby("outing")["velo"].agg(
        open_velo="mean", open_fb="size")
    inn1 = fb[fb["outing_inning"] == 1].groupby("outing")["velo"].agg(
        inn1_velo="mean", inn1_fb="size")
    allfb = fb.groupby("outing")["velo"].agg(fb_velo="mean", fb_n="size")
    out = tot.join([opening, inn1, allfb]).reset_index()
    out[["open_fb", "inn1_fb", "fb_n"]] = out[["open_fb", "inn1_fb", "fb_n"]].fillna(0).astype(int)
    return out


def add_decay(fb: pd.DataFrame, outings: pd.DataFrame, min_open_fb: int = 4) -> pd.DataFrame:
    """Per fastball: delta = velo - that outing's opening velo. Outings with
    fewer than `min_open_fb` early fastballs have no reliable anchor and are
    dropped."""
    ok = outings.loc[outings["open_fb"] >= min_open_fb, ["outing", "open_velo", "pitches"]]
    f = fb.merge(ok, on="outing", how="inner")
    f["delta"] = f["velo"] - f["open_velo"]
    f["pbin"] = ((f["pitch_n"] - 1) // BIN) * BIN + 1
    return f


def _boot_ci(x: np.ndarray, n_boot: int = 500, seed: int = 0) -> tuple[float, float]:
    if len(x) < 2:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    means = rng.choice(x, size=(n_boot, len(x)), replace=True).mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def curve(f: pd.DataFrame, by: str, value: str = "delta", min_outings: int = 15) -> pd.DataFrame:
    """Team curve: average each OUTING's mean `value` within a bin first, then
    average across outings (so a 110-pitch start doesn't outweigh relievers),
    with a bootstrap 95% CI over outings."""
    per = f.groupby(["outing", by])[value].mean().reset_index()
    rows = []
    for b, g in per.groupby(by):
        x = g[value].to_numpy()
        lo, hi = _boot_ci(x)
        rows.append({by: b, "mean": x.mean(), "lo": lo, "hi": hi, "outings": len(x)})
    res = pd.DataFrame(rows)
    return res[res["outings"] >= min_outings].reset_index(drop=True)


def pitcher_curves(fb: pd.DataFrame, pitchers: list[str]) -> pd.DataFrame:
    """Absolute mph by pitch bin for chosen pitchers (outing-averaged)."""
    f = fb[fb["pitcher"].isin(pitchers)].copy()
    f["pbin"] = ((f["pitch_n"] - 1) // BIN) * BIN + 1
    per = f.groupby(["pitcher", "outing", "pbin"])["velo"].mean().reset_index()
    return (per.groupby(["pitcher", "pbin"])["velo"]
               .agg(mean="mean", outings="size").reset_index())


def pick_pitchers(outings: pd.DataFrame, k: int = 8, min_pitches: int = 45) -> list[str]:
    """Pitchers with the most outings of >= min_pitches (i.e. long enough to
    show a curve)."""
    long_ = outings[outings["pitches"] >= min_pitches]
    return long_["pitcher"].value_counts().head(k).index.tolist()


# --------------------------------------------------------------------------
# 3. Days of rest  +  4. rolling workload
# --------------------------------------------------------------------------
def activity_days(pitches: pd.DataFrame, pens: pd.DataFrame) -> pd.DataFrame:
    """Per (pitcher, day): game pitches + bullpen pitches."""
    g = (pitches.assign(day=pitches["date"].dt.normalize())
                .groupby(["pitcher", "day"]).size().rename("game_pitches"))
    p = pens.copy()
    p["pitcher"] = p["Pitcher"].astype(str).str.strip()
    p["day"] = pd.to_datetime(p["Date"], errors="coerce").dt.normalize()
    p = p.dropna(subset=["day"]).groupby(["pitcher", "day"])["pitches"].sum().rename("pen_pitches")
    act = pd.concat([g, p], axis=1).fillna(0).reset_index()
    act["total"] = act["game_pitches"] + act["pen_pitches"]
    return act.sort_values(["pitcher", "day"]).reset_index(drop=True)


def add_rest_and_workload(outings: pd.DataFrame, act: pd.DataFrame,
                          windows=(7, 14, 28)) -> pd.DataFrame:
    """For each outing: days since the pitcher's previous throwing day (game OR
    bullpen) and since his previous GAME; pitches thrown in the prior 7/14/28
    days (games + pens, excluding the outing day itself)."""
    o = outings.copy()
    o["day"] = o["date"].dt.normalize()
    res = []
    for name, grp in o.groupby("pitcher"):
        a = act[act["pitcher"] == name]
        days = a["day"].to_numpy()
        tot = a["total"].to_numpy()
        gdays = a.loc[a["game_pitches"] > 0, "day"].to_numpy()
        for idx, d in zip(grp.index, grp["day"].to_numpy()):
            prev = days[days < d]
            prevg = gdays[gdays < d]
            row = {"_i": idx,
                   "rest_any": (d - prev.max()) / np.timedelta64(1, "D") if len(prev) else np.nan,
                   "rest_game": (d - prevg.max()) / np.timedelta64(1, "D") if len(prevg) else np.nan}
            for w in windows:
                m = (days < d) & (days >= d - np.timedelta64(w, "D"))
                row[f"load_{w}d"] = float(tot[m].sum())
            res.append(row)
    r = pd.DataFrame(res).set_index("_i")
    return o.join(r)


def rest_bucket(days: pd.Series) -> pd.Series:
    bins = [0, 1, 2, 3, 4, 6, 13, np.inf]
    labels = ["1", "2", "3", "4", "5-6", "7-13", "14+"]
    return pd.cut(days, bins=bins, labels=labels, right=True)


def pitcher_season_center(o: pd.DataFrame, col: str) -> pd.Series:
    """col minus the pitcher-season mean of col (removes who-is-pitching
    differences so rest/workload effects are within-pitcher)."""
    return o[col] - o.groupby(["pitcher", "season"])[col].transform("mean")


def effect_table(o: pd.DataFrame, group: str, value: str, min_n: int = 10) -> pd.DataFrame:
    rows = []
    for b, g in o.dropna(subset=[group, value]).groupby(group, observed=True):
        x = g[value].to_numpy()
        lo, hi = _boot_ci(x)
        rows.append({group: b, "mean": x.mean(), "lo": lo, "hi": hi, "n": len(x)})
    t = pd.DataFrame(rows)
    return t[t["n"] >= min_n].reset_index(drop=True) if len(t) else t


def within_slope(o: pd.DataFrame, x: str, y: str) -> dict:
    """OLS slope of y on x after demeaning both within pitcher-season
    (fixed effects), with a cluster bootstrap over pitchers for the CI."""
    d = o.dropna(subset=[x, y]).copy()
    d = d[d.groupby(["pitcher", "season"])[y].transform("size") >= 3]
    if len(d) < 20:
        return {"slope": np.nan, "lo": np.nan, "hi": np.nan, "n": len(d)}
    for c in (x, y):
        d[c + "_c"] = d[c] - d.groupby(["pitcher", "season"])[c].transform("mean")

    def slope(df):
        xx, yy = df[x + "_c"].to_numpy(), df[y + "_c"].to_numpy()
        v = (xx * xx).sum()
        return (xx * yy).sum() / v if v > 0 else np.nan

    est = slope(d)
    rng = np.random.default_rng(1)
    names = d["pitcher"].unique()
    groups = {n: g for n, g in d.groupby("pitcher")}
    boots = []
    for _ in range(400):
        pick = rng.choice(names, size=len(names), replace=True)
        boots.append(slope(pd.concat([groups[n] for n in pick])))
    boots = np.array([b for b in boots if np.isfinite(b)])
    return {"slope": est, "lo": float(np.percentile(boots, 2.5)),
            "hi": float(np.percentile(boots, 97.5)), "n": len(d),
            "pitchers": len(names)}


# --------------------------------------------------------------------------
# 5. "Velo below expected" flag prototype
# --------------------------------------------------------------------------
@dataclass
class FlagParams:
    threshold: float = 2.0       # mph below expected
    window: int = 5              # rolling mean of the last `window` fastballs
    lookback_days: int = 365     # history used to build the expected curve
    min_prior_outings: int = 3
    min_prior_fb: int = 40
    min_pitch_n: int = 16        # don't evaluate inside the opening (pitches 1..15)


def team_slope(f_hist: pd.DataFrame) -> float:
    """mph per pitch from the team decay data (delta vs pitch_n, pitch_n>OPEN_N)."""
    d = f_hist[f_hist["pitch_n"] > OPEN_N]
    if len(d) < 50:
        return 0.0
    x = d["pitch_n"] - OPEN_N
    return float((x * d["delta"]).sum() / (x * x).sum())


def expected_curve(hist_fb: pd.DataFrame, team_b: float, p: FlagParams):
    """Pitcher's expected FB velo at pitch n, fitted on PRIOR outings only.

    expected(n) = a + b * max(n - OPEN_N, 0)
      a = mean opening velo over prior outings (pitches 1..OPEN_N)
      b = pitcher's own decay slope when he has >= 150 fastballs past pitch 15
          in the history, otherwise the team slope.
    Returns None if the history is too thin.
    """
    if hist_fb["outing"].nunique() < p.min_prior_outings or len(hist_fb) < p.min_prior_fb:
        return None
    early = hist_fb[hist_fb["pitch_n"] <= OPEN_N]
    if len(early) < 10:
        return None
    a = float(early.groupby("outing")["velo"].mean().mean())
    late = hist_fb[hist_fb["pitch_n"] > OPEN_N]
    b = team_b
    if len(late) >= 150:
        x = (late["pitch_n"] - OPEN_N).to_numpy(float)
        y = late["velo"].to_numpy() - a
        b = float((x * y).sum() / (x * x).sum())
    return a, b


def run_flag(fb: pd.DataFrame, p: FlagParams) -> pd.DataFrame:
    """Replay history: for every outing, build the pitcher's expected curve
    from his prior `lookback_days` of outings, then walk the outing's
    fastballs and record whether/when the rolling-`window` FB mean first sits
    >= threshold mph under expected. One row per evaluable outing."""
    fb = fb.sort_values(["date", "outing", "pitch_n"])
    ostart = fb.groupby("outing")["date"].first()
    rows = []
    for name, pf in fb.groupby("pitcher"):
        pf_outings = ostart[ostart.index.isin(pf["outing"].unique())].sort_values()
        for outing, d in pf_outings.items():
            d = pd.Timestamp(d)
            hist = pf[(pf["date"] < d) & (pf["date"] >= d - np.timedelta64(p.lookback_days, "D"))]
            if hist.empty:
                continue
            # team slope from everyone's history before this date (no peeking)
            exp = expected_curve(hist, _TEAM_B_CACHE.get(d, 0.0), p)
            if exp is None:
                continue
            a, b = exp
            cur = pf[pf["outing"] == outing]
            roll = cur["velo"].rolling(p.window, min_periods=p.window).mean()
            expv = a + b * np.maximum(cur["pitch_n"].to_numpy() - OPEN_N, 0)
            gap = expv - roll.to_numpy()
            evalm = (cur["pitch_n"].to_numpy() >= p.min_pitch_n) & np.isfinite(gap)
            fired = evalm & (gap >= p.threshold)
            first = cur["pitch_n"].to_numpy()[fired][0] if fired.any() else np.nan
            rows.append({"outing": outing, "pitcher": name, "date": d,
                         "pitches": int(cur["pitch_n"].max()),
                         "checks": int(evalm.sum()), "fired": bool(fired.any()),
                         "first_fire_pitch": first,
                         "max_gap": float(np.nanmax(np.where(evalm, gap, np.nan))) if evalm.any() else np.nan,
                         "exp_a": a, "exp_b": b})
    return pd.DataFrame(rows)


_TEAM_B_CACHE: dict = {}


def prime_team_slopes(f_decay: pd.DataFrame, dates, lookback_days: int = 365) -> None:
    """Precompute the as-of-date team slope for each outing date (no peeking)."""
    _TEAM_B_CACHE.clear()
    for d in sorted({pd.Timestamp(x) for x in dates}):
        h = f_decay[(f_decay["date"] < d) & (f_decay["date"] >= d - np.timedelta64(lookback_days, "D"))]
        _TEAM_B_CACHE[d] = team_slope(h)


def flag_summary(res: pd.DataFrame) -> dict:
    ev = res[res["checks"] > 0]
    return {"evaluable_outings": len(ev),
            "fired_outings": int(ev["fired"].sum()),
            "fire_rate": float(ev["fired"].mean()) if len(ev) else np.nan,
            "median_first_fire_pitch": float(ev["first_fire_pitch"].median()) if ev["fired"].any() else np.nan}
