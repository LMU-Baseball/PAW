"""The Pitching Grid page (Sean's source, served as he wrote it) and the JSON
routes its PAW bridge (paw-bridge.js) saves through. Everyone signed in sees
the grid; only coaches change it."""
from __future__ import annotations

import json
from pathlib import Path

from flask import (Blueprint, Response, abort, jsonify, render_template, request,
                   send_from_directory)
from flask_login import current_user, login_required
from flask_wtf.csrf import CSRFError, generate_csrf, validate_csrf
from markupsafe import Markup
from wtforms.validators import ValidationError

from app.data import pitching_grid as G

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "source"
_FILES = {"lion.png", "lmu.png", "adidas.png"}

grid_bp = Blueprint("pitching_grid", __name__, url_prefix="/pitching-grid")


@grid_bp.before_request
@login_required
def _require_login():
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        try:
            validate_csrf(request.headers.get("X-CSRFToken", ""))
        except (ValidationError, CSRFError):
            abort(400, "Your session expired -- reload the page.")
        if not current_user.is_coach:
            abort(403)


def _is_coach() -> bool:
    return bool(getattr(current_user, "is_coach", False))


def page_html() -> str:
    """Sean's page with the PAW bridge loaded ahead of its own script and the
    PAW header above his."""
    html = (SOURCE / "index.html").read_text(encoding="utf-8")
    cfg = json.dumps({"csrf": generate_csrf(), "can_write": _is_coach(),
                      "api": "/pitching-grid/api"})
    inject = Markup(f'<script>window.PAW_GRID={cfg};</script>'
                    '<script src="/pitching-grid/paw-bridge.js"></script>')
    if "</head>" not in html or "<body>" not in html:
        raise RuntimeError("Pitching Grid source has no </head> or <body>")
    bar = render_template("partials/paw_bar.html", back_href="/pitching",
                          back_label="← Pitching")
    html = html.replace("</head>", str(inject) + "</head>", 1)
    return html.replace("<body>", "<body>" + bar, 1)


@grid_bp.route("/")
def index():
    resp = Response(page_html(), mimetype="text/html")
    resp.cache_control.no_store = True
    return resp


@grid_bp.route("/paw-bridge.js")
def bridge():
    return send_from_directory(HERE, "paw-bridge.js", mimetype="text/javascript", max_age=0)


@grid_bp.route("/<name>")
def asset(name: str):
    if name not in _FILES:
        abort(404)
    return send_from_directory(SOURCE, name, max_age=86400)


@grid_bp.route("/api/state")
def state():
    return jsonify(G.state(can_write=_is_coach()))


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _cells(raw) -> dict:
    if not isinstance(raw, dict):
        abort(400, "Expected {day: text}.")
    return raw


@grid_bp.route("/api/throws", methods=["POST"])
def save_throws():
    body = _body()
    try:
        G.save_throws(str(body.get("id") or ""), _cells(body.get("d")),
                      updated_by=current_user.id)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


@grid_bp.route("/api/events", methods=["POST"])
def save_events():
    try:
        G.save_events(_cells(_body().get("d")), updated_by=current_user.id)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True})


@grid_bp.route("/api/pitchers", methods=["POST"])
def save_pitcher():
    body = _body()
    fields = {k: body[k] for k in ("name", "group", "order", "hidden") if k in body}
    try:
        return jsonify(G.save_pitcher(str(body.get("id") or ""), fields,
                                      updated_by=current_user.id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
