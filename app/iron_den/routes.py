"""The Iron Den: Sean's proposed pitcher lifting app (2026-12-28), shown to
coaches only while it is under review. It is not approved and not rolled
out to players. Served as he wrote it; without the Claude artifact storage it
was built for, it keeps its entries in the browser on that device only."""
from __future__ import annotations

from pathlib import Path

from flask import Blueprint, Response, abort, render_template, send_from_directory
from flask_login import current_user, login_required

SOURCE = Path(__file__).resolve().parent / "source"
_FILES = {"lion.png", "lmu.png", "adidas.png", "banner6.mp4", "banner-calm6.jpg",
          "palm1.png", "palm2.png", "palm3.png", "palm4.png"}
REVIEW_NOTE = ("Proposed lifting app for coach review. Not approved and not shared with "
               "players. Entries save on this device only.")

iron_bp = Blueprint("iron_den", __name__, url_prefix="/iron-den")


@iron_bp.before_request
@login_required
def _coaches_only():
    if not getattr(current_user, "is_coach", False):
        abort(403)


def page_html() -> str:
    """Sean's page is a fragment (the artifact host supplies the document
    around it), so it goes inside a plain document here, under the PAW header
    and a review note."""
    body = (SOURCE / "index.html").read_text(encoding="utf-8")
    bar = render_template("partials/paw_bar.html", back_href="/pitching",
                          back_label="← Pitching", home_href="#home",
                          home_label="Iron Den home")
    note = ('<div style="background:#ab0e2e;color:#fff;font:600 13px/1.3 Barlow,system-ui,'
            f'sans-serif;padding:6px 12px;text-align:center">{REVIEW_NOTE}</div>')
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1,'
            'viewport-fit=cover"><title>The Iron Den (proposed)</title></head>'
            '<body style="margin:0">' + bar + note + body + "</body></html>")


@iron_bp.route("/")
def index():
    resp = Response(page_html(), mimetype="text/html")
    resp.cache_control.no_store = True
    return resp


@iron_bp.route("/<name>")
def asset(name: str):
    if name not in _FILES:
        abort(404)
    return send_from_directory(SOURCE, name, max_age=86400)
