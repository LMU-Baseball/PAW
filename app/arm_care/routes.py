"""Lions Arm Care (Robbie's rehab tracker) served by PAW at /rehab/, with the
JSON routes his page used to get from its own server. PAW's sign-in replaces
his coach PIN: coaches see and manage every rehab pitcher, a pitcher in the
Rehab group sees and checks in for himself only, and everyone else gets a
403."""
from __future__ import annotations

import json
from pathlib import Path

from flask import (Blueprint, Response, abort, jsonify, render_template, request,
                   send_from_directory)
from flask_login import current_user, login_required
from flask_wtf.csrf import CSRFError, generate_csrf, validate_csrf
from wtforms.validators import ValidationError

from app.data import arm_care as A

SOURCE = Path(__file__).resolve().parent / "source"
_FILES = {"app.js", "styles.css"}
_ASSETS = {"lmu-mark.png", "lion-head.png", "bluff-wordmark.png"}

arm_bp = Blueprint("arm_care", __name__, url_prefix="/rehab")


def _is_coach() -> bool:
    return bool(getattr(current_user, "is_coach", False))


@arm_bp.before_request
@login_required
def _guard():
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        try:
            validate_csrf(request.headers.get("X-CSRFToken", ""))
        except (ValidationError, CSRFError):
            abort(400, "Your session expired -- reload the page.")
    if request.endpoint in ("arm_care.static_file", "arm_care.asset"):
        return None
    if not _is_coach() and not A.visible_pitchers(current_user):
        abort(403)


def _mine() -> set[str]:
    return {p["id"] for p in A.visible_pitchers(current_user)}


def _coach_only():
    if not _is_coach():
        abort(403)


def page_html() -> str:
    rows = A.visible_pitchers(current_user)
    cfg = {"api": "/rehab", "csrf": generate_csrf(), "is_coach": _is_coach()}
    # json.dumps leaves "</" alone; escaping it keeps a name from ending the script.
    data = (f"window.PAW_REHAB={json.dumps(cfg)};window.GRID={json.dumps(A.schedule(rows))};"
            .replace("</", "<\\/"))
    html = (SOURCE / "index.html").read_text(encoding="utf-8")
    old = ("<script>window.__API_BASE__ = '__PORT_8000__';</script>\n"
           '<script src="data.js"></script>')
    html = html.replace("\r\n", "\n")
    if old not in html or "<body>" not in html:
        raise RuntimeError("Lions Arm Care source changed: update arm_care/routes.py")
    html = html.replace(old, f"<script>{data}</script>", 1)
    bar = render_template("partials/paw_bar.html", back_href="/pitching",
                          back_label="← Pitching")
    return html.replace("<body>", "<body>" + bar, 1)


@arm_bp.route("/")
def index():
    resp = Response(page_html(), mimetype="text/html")
    resp.cache_control.no_store = True
    return resp


@arm_bp.route("/<name>")
def static_file(name: str):
    if name not in _FILES:
        abort(404)
    return send_from_directory(SOURCE, name, max_age=300)


@arm_bp.route("/assets/<name>")
def asset(name: str):
    if name not in _ASSETS:
        abort(404)
    return send_from_directory(SOURCE / "assets", name, max_age=86400)


def _bad(msg: str, code: int = 400):
    return jsonify({"detail": msg}), code


@arm_bp.route("/api/status")
def api_status():
    return jsonify(A.status(_mine()))


@arm_bp.route("/api/profiles")
def api_profiles():
    return jsonify(A.profiles(_mine()))


@arm_bp.route("/api/checkin", methods=["POST"])
def api_checkin():
    b = request.get_json(silent=True) or {}
    pitcher = str(b.get("player") or "")
    if pitcher not in _mine():
        return _bad("You can only check in for yourself.", 403)
    try:
        A.save_checkin(pitcher, b.get("date"), b.get("phase"), b.get("score5"),
                       b.get("completed"), b.get("notes", ""), by=current_user.id)
    except A.Invalid as e:
        return _bad(str(e))
    return jsonify({"ok": True}), 201


@arm_bp.route("/api/coach/checkins")
def api_coach_checkins():
    _coach_only()
    return jsonify(A.checkins(_mine()))


@arm_bp.route("/api/coach/checkins/<int:cid>", methods=["DELETE"])
def api_coach_remove(cid: int):
    _coach_only()
    if not A.remove_checkin(cid, _mine(), by=current_user.id):
        abort(404)
    return jsonify({"deleted": cid})


@arm_bp.route("/api/coach/profiles/<path:pitcher>", methods=["PUT"])
def api_coach_profile(pitcher: str):
    _coach_only()
    if pitcher not in _mine():
        return _bad("That pitcher is not in the Rehab group.")
    try:
        return jsonify(A.save_profile(pitcher, request.get_json(silent=True) or {},
                                      by=current_user.id))
    except A.Invalid as e:
        return _bad(str(e))
