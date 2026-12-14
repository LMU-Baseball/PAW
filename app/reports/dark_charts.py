"""Inline SVG charts for the dark bullpen and game reports (2026-12-14 redesign).

Vector instead of matplotlib PNGs so the charts stay sharp in the PDF and sit
on the report's dark panels without a white box around them.
"""
from __future__ import annotations

import math
from html import escape

import pandas as pd

PITCH_COLORS = {
    "Fastball": "#E8304A", "Sinker": "#F07F2A", "Changeup": "#4A9FDB",
    "Cutter": "#9B6FD6", "Sweeper": "#2BB3A3", "Slider": "#E6B422",
    "Curveball": "#5DBB63", "Splitter": "#E46FB0", "Knuckleball": "#C9A27A",
}
_OTHER_COLOR = "#9AA0A6"

_NAMES = {
    "changeup": "Changeup", "fourseamfastball": "Fastball", "four-seam": "Fastball",
    "4-seam": "Fastball", "twoseamfastball": "Sinker", "two-seam": "Sinker",
    "2-seam": "Sinker",
}

GRID = "#2c2c2c"
AXIS = "#e6e6e6"
MUTED = "#8a8a8a"


def pitch_name(raw) -> str:
    """Trackman's tag as the report shows it ("ChangeUp" -> "Changeup")."""
    s = str(raw or "").strip()
    return _NAMES.get(s.lower(), s)


def pitch_color(name: str) -> str:
    return PITCH_COLORS.get(pitch_name(name), _OTHER_COLOR)


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _arc(cx, cy, r_out, r_in, a0, a1) -> str:
    """Donut slice path, angles in degrees clockwise from 12 o'clock."""
    def pt(r, a):
        rad = math.radians(a - 90)
        return cx + r * math.cos(rad), cy + r * math.sin(rad)
    large = 1 if a1 - a0 > 180 else 0
    x0, y0 = pt(r_out, a0)
    x1, y1 = pt(r_out, a1)
    x2, y2 = pt(r_in, a1)
    x3, y3 = pt(r_in, a0)
    return (f"M{x0:.2f},{y0:.2f} A{r_out},{r_out} 0 {large} 1 {x1:.2f},{y1:.2f} "
            f"L{x2:.2f},{y2:.2f} A{r_in},{r_in} 0 {large} 0 {x3:.2f},{y3:.2f} Z")


def donut(slices: list[tuple[str, float]], *, size: int = 200, hole: float = 0.56,
          big: str = "", small: str = "", big_size: int = 40,
          small_size: int = 13) -> str:
    """slices: [(pitch name, value)]; zero/blank values are skipped."""
    c = size / 2
    r_out, r_in = c - 2, (c - 2) * hole
    vals = [(n, v) for n, v in slices if (_num(v) or 0) > 0]
    total = sum(float(v) for _, v in vals)
    parts = []
    if not vals:
        parts.append(f'<circle cx="{c}" cy="{c}" r="{(r_out + r_in) / 2}" fill="none" '
                     f'stroke="{GRID}" stroke-width="{r_out - r_in}"/>')
    elif len(vals) == 1:
        parts.append(f'<circle cx="{c}" cy="{c}" r="{(r_out + r_in) / 2}" fill="none" '
                     f'stroke="{pitch_color(vals[0][0])}" stroke-width="{r_out - r_in}"/>')
    else:
        a = 0.0
        for name, v in vals:
            sweep = 360 * float(v) / total
            parts.append(f'<path d="{_arc(c, c, r_out, r_in, a, a + sweep)}" '
                         f'fill="{pitch_color(name)}" stroke="#111" stroke-width="2"/>')
            a += sweep
    if big:
        dy = -small_size * 0.25 if small else big_size * 0.35
        parts.append(f'<text x="{c}" y="{c + dy:.1f}" text-anchor="middle" '
                     f'class="svg-big" font-size="{big_size}">{escape(big)}</text>')
    if small:
        y = c + small_size * 1.25 if big else c + small_size * 0.35
        parts.append(f'<text x="{c}" y="{y:.1f}" text-anchor="middle" class="svg-small" '
                     f'font-size="{small_size}">{escape(small)}</text>')
    return (f'<svg viewBox="0 0 {size} {size}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(parts) + "</svg>")


def movement(df: pd.DataFrame, pt_col: str, ivb_col: str, hb_col: str) -> str:
    """IVB vs HB scatter, -25..25 in on both axes, one color per pitch."""
    w = h = 300
    left, top, plot = 46, 14, 236
    lim = 25.0

    def sx(v):
        return left + (v + lim) / (2 * lim) * plot

    def sy(v):
        return top + (lim - v) / (2 * lim) * plot

    out = [f'<rect x="{left}" y="{top}" width="{plot}" height="{plot}" fill="none" '
           f'stroke="{AXIS}" stroke-width="1.4"/>']
    for t in (-20, -10, 10, 20):
        out.append(f'<line x1="{sx(t):.1f}" y1="{top}" x2="{sx(t):.1f}" y2="{top + plot}" '
                   f'stroke="{GRID}" stroke-width="1"/>')
        out.append(f'<line x1="{left}" y1="{sy(t):.1f}" x2="{left + plot}" y2="{sy(t):.1f}" '
                   f'stroke="{GRID}" stroke-width="1"/>')
    out.append(f'<line x1="{sx(0)}" y1="{top}" x2="{sx(0)}" y2="{top + plot}" '
               f'stroke="{AXIS}" stroke-width="1.2"/>')
    out.append(f'<line x1="{left}" y1="{sy(0)}" x2="{left + plot}" y2="{sy(0)}" '
               f'stroke="{AXIS}" stroke-width="1.2"/>')
    for t in (-20, -10, 0, 10, 20):
        out.append(f'<text x="{sx(t):.1f}" y="{top + plot + 16}" text-anchor="middle" '
                   f'class="svg-tick">{t}</text>')
        out.append(f'<text x="{left - 7}" y="{sy(t) + 4:.1f}" text-anchor="end" '
                   f'class="svg-tick">{t}</text>')
    out.append(f'<text x="{left + plot / 2}" y="{h - 2}" text-anchor="middle" '
               f'class="svg-axis">HORIZ BREAK (IN)</text>')
    out.append(f'<text x="12" y="{top + plot / 2}" text-anchor="middle" class="svg-axis" '
               f'transform="rotate(-90 12 {top + plot / 2})">IVB (IN)</text>')
    for _, r in df.iterrows():
        x, y = _num(r.get(hb_col)), _num(r.get(ivb_col))
        if x is None or y is None:
            continue
        x, y = max(-lim, min(lim, x)), max(-lim, min(lim, y))
        out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5.2" '
                   f'fill="{pitch_color(r.get(pt_col))}" stroke="#111" stroke-width="1"/>')
    return (f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(out) + "</svg>")


# A batter in his stance facing left (toward the plate when he stands to the
# pitcher's right, i.e. a right-handed hitter in pitcher view). Units: a
# 100 x 260 box, feet at the bottom.
_BATTER = (
    '<g fill="#3d3d3d" stroke="#555" stroke-width="1.2" stroke-linejoin="round">'
    '<path d="M44 34 C44 20 54 12 64 12 C75 12 83 21 82 33 L86 36 L80 38 '
    'C78 48 70 54 62 54 C51 54 44 46 44 34 Z"/>'
    '<path d="M50 58 C60 52 76 54 82 62 L88 98 C90 112 86 124 80 132 L54 134 '
    'C48 120 44 104 44 88 C44 74 45 64 50 58 Z"/>'
    '<path d="M52 64 C44 66 36 70 34 62 C36 52 46 44 58 44 L70 46 C64 54 58 60 52 64 Z"/>'
    '<path d="M78 64 C86 60 94 52 92 44 L84 40 C80 46 74 52 70 58 Z"/>'
    '<path d="M54 132 L80 130 C86 150 88 168 84 186 L80 252 L66 254 L68 192 '
    'C64 178 62 168 60 160 C56 178 50 196 40 214 L32 250 L18 248 L26 208 '
    'C34 188 44 160 54 132 Z"/>'
    '<path d="M16 246 L36 248 L36 256 L10 256 Z"/><path d="M62 250 L84 250 L88 258 L62 258 Z"/>'
    '</g>'
    '<path d="M74 42 L120 -14" stroke="#4a4a4a" stroke-width="7" stroke-linecap="round"/>'
)


def _batter(x: float, y_feet: float, height: float, *, faces_left: bool) -> str:
    s = height / 260
    flip = f"translate({x + (0 if faces_left else 100 * s):.1f},{y_feet - height:.1f}) " \
           f"scale({s if faces_left else -s:.3f},{s:.3f})"
    return f'<g transform="{flip}" opacity="0.95">{_BATTER}</g>'


_ZONE_W, _ZONE_B, _ZONE_T = 1.66, 1.5, 3.5


def _zone_frame(cx, ground, ft) -> str:
    x0 = cx - _ZONE_W / 2 * ft
    y0 = ground - _ZONE_T * ft
    zw, zh = _ZONE_W * ft, (_ZONE_T - _ZONE_B) * ft
    out = [f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{zw:.1f}" height="{zh:.1f}" '
           f'fill="none" stroke="#fff" stroke-width="2.4"/>']
    for i in (1, 2):
        out.append(f'<line x1="{x0 + zw * i / 3:.1f}" y1="{y0:.1f}" x2="{x0 + zw * i / 3:.1f}" '
                   f'y2="{y0 + zh:.1f}" stroke="#777" stroke-width="1"/>')
        out.append(f'<line x1="{x0:.1f}" y1="{y0 + zh * i / 3:.1f}" x2="{x0 + zw:.1f}" '
                   f'y2="{y0 + zh * i / 3:.1f}" stroke="#777" stroke-width="1"/>')
    pw = 0.71 * ft
    out.append(f'<path d="M{cx - pw:.1f},{ground} L{cx - pw * 0.8:.1f},{ground - 9} '
               f'L{cx + pw * 0.8:.1f},{ground - 9} L{cx + pw:.1f},{ground} Z" fill="#d9d9d9"/>')
    return "".join(out)


def _marker(kind: str, x: float, y: float, color: str, r: float = 6.5) -> str:
    if kind == "Barrel":
        d = r * 0.9
        return (f'<path d="M{x - d:.1f},{y - d:.1f} L{x + d:.1f},{y + d:.1f} '
                f'M{x + d:.1f},{y - d:.1f} L{x - d:.1f},{y + d:.1f}" stroke="{color}" '
                f'stroke-width="3.2" stroke-linecap="round"/>')
    if kind == "In Play":
        return (f'<rect x="{x - r:.1f}" y="{y - r:.1f}" width="{2 * r:.1f}" '
                f'height="{2 * r:.1f}" fill="{color}" stroke="#111" stroke-width="1"/>')
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{color}" stroke="#111" stroke-width="1"/>'


def _pitch_xy(r, cx, ground, ft, half_w, top_y):
    side, height = _num(r.get("plate_loc_side")), _num(r.get("plate_loc_height"))
    if side is None or height is None:
        return None
    # Trackman's PlateLocSide is catcher view; these charts are pitcher view.
    x = cx - side * ft
    y = ground - height * ft
    return (max(cx - half_w, min(cx + half_w, x)), max(top_y, min(ground - 6, y)))


def zone_both(df: pd.DataFrame, pt_col: str) -> str:
    """Bullpen zone: every pitch, both hitters drawn, pitcher view."""
    w, h, ft = 520, 330, 62
    cx, ground = w / 2, h - 14
    out = [_batter(cx - 252, ground, 286, faces_left=False),
           _batter(cx + 252 - 286 * 100 / 260, ground, 286, faces_left=True),
           f'<text x="{cx - 82}" y="22" text-anchor="middle" class="svg-label">LHH</text>',
           f'<text x="{cx + 82}" y="22" text-anchor="middle" class="svg-label">RHH</text>',
           _zone_frame(cx, ground, ft)]
    for _, r in df.iterrows():
        xy = _pitch_xy(r, cx, ground, ft, 2.6 * ft, 10)
        if xy:
            out.append(_marker("Whiff", *xy, pitch_color(r.get(pt_col)), r=6))
    return (f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(out) + "</svg>")


def zone_results(df: pd.DataFrame, pt_col: str, side: str, contact) -> str:
    """Game zone vs one side: whiffs, barrels and balls in play, pitcher view.
    `contact` is a Series of "Whiff" / "Barrel" / "In Play" / NaN per pitch."""
    w, h, ft = 300, 250, 52
    righty = side == "Right"
    cx, ground = (124 if righty else 176), h - 10
    bx = cx + 70 if righty else cx - 70 - 228 * 100 / 260
    out = [_batter(bx, ground, 228, faces_left=righty), _zone_frame(cx, ground, ft)]
    d = df[(df["batter_side"] == side) & contact.notna()]
    for i, r in d.iterrows():
        xy = _pitch_xy(r, cx, ground, ft, 2.1 * ft, 8)
        if xy:
            out.append(_marker(contact[i], *xy, pitch_color(r.get(pt_col))))
    return (f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">'
            + "".join(out) + "</svg>")


def goal_bar(value, goal, *, lower_is_better: bool) -> dict:
    """Positions (0-100) for the K%/BB%/Barrel% bar plus its pill text."""
    v, g = _num(value), _num(goal)
    if v is None or g is None:
        return {"ok": False}
    top = max(g * 2, v * 1.15, 1.0)
    vp, gp = v / top * 100, g / top * 100
    diff = abs(v - g)
    if lower_is_better:
        good = v <= g
        text = f"{diff:.1f} pts {'under' if good else 'over'}"
    else:
        good = v >= g
        text = f"{diff:.1f} pts {'over' if good else 'short'}"
    return {"ok": True, "value_pos": vp, "goal_pos": gp, "lo": min(vp, gp),
            "width": abs(vp - gp), "good": good, "text": text}
