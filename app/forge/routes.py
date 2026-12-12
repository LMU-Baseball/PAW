"""The Forge: page + JSON API (see app.data.forge for the model)."""
from __future__ import annotations

import logging
from datetime import datetime

from flask import Blueprint, abort, jsonify, redirect, render_template, request
from flask_login import current_user, login_required
from flask_wtf.csrf import CSRFError, generate_csrf, validate_csrf
from wtforms.validators import ValidationError

from app.data import forge as F
from app.data import forge_storage as S
from app.data.seasons import season_label_for
from app.extensions import db, limiter

log = logging.getLogger(__name__)

forge_bp = Blueprint("forge", __name__, url_prefix="/forge")


@forge_bp.before_request
@login_required
def _require_login():
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        try:
            validate_csrf(request.headers.get("X-CSRFToken", ""))
        except (ValidationError, CSRFError):
            abort(400, "Your session expired -- reload the page.")


def _json_error(msg: str, status: int = 400):
    return jsonify({"error": msg}), status


def _channel_or_404(channel_id: int):
    channel = F.get_channel(channel_id)
    if channel is None or not F.can_view(current_user, channel):
        abort(404)
    return channel


def _payload() -> dict:
    return request.get_json(silent=True) or {}


@forge_bp.route("/")
def index():
    F.sync_channels()
    return render_template(
        "forge/index.html",
        forge_config={
            "me": current_user.id,
            "is_coach": bool(current_user.is_coach),
            "is_recruit": bool(current_user.is_recruit),
            "csrf": generate_csrf(),
            "uploads_enabled": S.configured(),
            "season": season_label_for(F._now().date().isoformat()),
            "max_bytes": F.MAX_UPLOAD_BYTES,
            "max_file_bytes": F.MAX_FILE_BYTES,
            "max_duration": F.MAX_DURATION_SEC,
            "ask_player_type": F.needs_player_type(current_user),
            "emojis": F.EMOJIS,
        })


@forge_bp.route("/api/player-type", methods=["POST"])
@limiter.limit("10 per hour")
def api_player_type():
    if not F.needs_player_type(current_user):
        return _json_error("Your account already has an answer -- ask a coach to change it.")
    try:
        channel = F.set_player_type(current_user, _payload().get("player_type", ""))
    except ValueError as e:
        return _json_error(str(e))
    return jsonify({"channel_id": channel.id if channel else None})


@forge_bp.route("/api/channels")
def api_channels():
    group = request.args.get("group", "team")
    out = {"channels": F.channels_for(current_user, group if group in F.GROUPS else "team")}
    if current_user.is_coach:
        out["recruit_unread"] = F.recruit_unread(current_user)
    return jsonify(out)


@forge_bp.route("/api/channels/<int:channel_id>/posts")
def api_posts(channel_id):
    channel = _channel_or_404(channel_id)
    after = request.args.get("after", type=int) or 0
    season = request.args.get("season") or None
    since = None
    try:
        since = datetime.fromisoformat(request.args.get("since", ""))
    except ValueError:
        pass
    now = F._now()
    return jsonify({
        "now": now.isoformat(),
        "channel": {"id": channel.id, "name": channel.name, "joined": channel.joined,
                    "mine": channel.joined and channel.user_id == current_user.id,
                    "can_post": F.can_post(current_user, channel),
                    "can_upload": F.can_upload(current_user, channel),
                    "seasons": F.channel_seasons(channel.id)},
        "posts": F.list_posts(channel.id, current_user, season=season, after_id=after,
                              since=since),
        "videos": F.video_states(channel.id, request.args.get("videos", "")),
    })


@forge_bp.route("/api/channels/<int:channel_id>/posts", methods=["POST"])
@limiter.limit("60 per minute")
def api_add_post(channel_id):
    channel = _channel_or_404(channel_id)
    if not F.can_post(current_user, channel):
        return _json_error("Players can only comment in their own channel.", 403)
    data = _payload()
    try:
        post = F.add_post(channel.id, current_user, data.get("body", ""),
                          parent_id=data.get("parent_id"))
    except ValueError as e:
        return _json_error(str(e))
    return jsonify({"post": F._post_dict(post, current_user)}), 201


@forge_bp.route("/api/posts/<int:post_id>", methods=["PATCH"])
@limiter.limit("60 per minute")
def api_edit_post(post_id):
    post = db.session.get(F.ForgePost, post_id)
    if post is None or post.deleted_at is not None:
        abort(404)
    _channel_or_404(post.channel_id)
    if not F.can_edit(current_user, post):
        abort(403)
    try:
        F.edit_post(post, _payload().get("body", ""))
    except ValueError as e:
        return _json_error(str(e))
    return jsonify({"post": F._post_dict(post, current_user)})


@forge_bp.route("/api/posts/<int:post_id>", methods=["DELETE"])
def api_delete_post(post_id):
    post = db.session.get(F.ForgePost, post_id)
    if post is None or post.deleted_at is not None:
        abort(404)
    if not F.can_delete(current_user, post):
        abort(403)
    F.delete_post(post, current_user)
    return jsonify({"ok": True})


@forge_bp.route("/api/posts/<int:post_id>/reactions", methods=["POST"])
@limiter.limit("120 per minute")
def api_toggle_reaction(post_id):
    post = db.session.get(F.ForgePost, post_id)
    if post is None or post.deleted_at is not None:
        abort(404)
    if not F.can_post(current_user, _channel_or_404(post.channel_id)):
        return _json_error("Players can only react in their own channel.", 403)
    try:
        F.toggle_reaction(post, current_user, _payload().get("emoji", ""))
    except ValueError as e:
        return _json_error(str(e))
    return jsonify({"post": F._post_dict(post, current_user)})


@forge_bp.route("/api/channels/<int:channel_id>/read", methods=["POST"])
def api_mark_read(channel_id):
    _channel_or_404(channel_id)
    F.mark_read(current_user.id, channel_id)
    return jsonify({"ok": True})


@forge_bp.route("/api/channels/<int:channel_id>/uploads", methods=["POST"])
@limiter.limit("30 per hour")
def api_start_upload(channel_id):
    channel = _channel_or_404(channel_id)
    if not F.can_upload(current_user, channel):
        abort(403)
    if not S.configured():
        return _json_error("Video uploads aren't set up yet.", 503)
    data = _payload()
    size = int(data.get("size") or 0)
    duration = float(data.get("duration") or 0)
    if size <= 0:
        return _json_error("That file is empty.")
    if size > F.MAX_UPLOAD_BYTES:
        return _json_error("That video is over 4 GB. Trim it in Photos and try again.")
    if duration > F.MAX_DURATION_SEC + 30:
        return _json_error("Videos can be up to 20 minutes. Trim it in Photos and try again.")
    video = F.create_video(channel.id, current_user, data.get("name", ""), size,
                           strip_audio=bool(data.get("strip_audio")))
    key = S.original_key(channel.id, video.id, video.original_name)
    try:
        upload_id, urls = S.start_multipart(key, data.get("type", ""), size)
    except Exception:
        log.exception("forge: couldn't start upload for video %s", video.id)
        F.set_video(video, status="failed", error="couldn't start upload")
        return _json_error("Couldn't start the upload. Try again in a minute.", 502)
    F.set_video(video, original_key=key, upload_id=upload_id)
    return jsonify({"video_id": video.id, "part_size": S.PART_SIZE, "urls": urls}), 201


def _own_upload_or_404(video_id):
    video = db.session.get(F.ForgeVideo, video_id)
    if video is None or video.status != "uploading" or video.uploader_id != current_user.id:
        abort(404)
    return video


@forge_bp.route("/api/uploads/<int:video_id>/complete", methods=["POST"])
def api_complete_upload(video_id):
    video = _own_upload_or_404(video_id)
    data = _payload()
    parts = data.get("parts") or []
    if len(parts) != S.part_count(video.original_size):
        return _json_error("The upload is missing pieces -- try again.")
    try:
        S.complete_multipart(video.original_key, video.upload_id, parts)
    except Exception:
        log.exception("forge: couldn't complete upload for video %s", video.id)
        return _json_error("Couldn't finish the upload. Try again.", 502)
    F.set_video(video, status="queued", upload_id=None)
    post = F.add_post(video.channel_id, current_user, data.get("note", ""), video_id=video.id)
    return jsonify({"post": F._post_dict(post, current_user)}), 201


@forge_bp.route("/api/uploads/<int:video_id>/abort", methods=["POST"])
def api_abort_upload(video_id):
    video = _own_upload_or_404(video_id)
    try:
        S.abort_multipart(video.original_key, video.upload_id)
    except Exception:
        log.warning("forge: abort failed for video %s", video.id, exc_info=True)
    F.set_video(video, status="failed", error="cancelled", upload_id=None)
    return jsonify({"ok": True})


def _ready_video_or_404(video_id):
    video = db.session.get(F.ForgeVideo, video_id)
    if video is None or video.status != "ready":
        abort(404)
    _channel_or_404(video.channel_id)
    post = F.ForgePost.query.filter_by(video_id=video.id).first()
    if post is None or post.deleted_at is not None:
        abort(404)
    return video


@forge_bp.route("/video/<int:video_id>/play")
def play(video_id):
    video = _ready_video_or_404(video_id)
    return redirect(S.view_url(video.playback_key, "video/mp4"))


@forge_bp.route("/video/<int:video_id>/thumb")
def thumb(video_id):
    video = _ready_video_or_404(video_id)
    if not video.thumb_key:
        abort(404)
    return redirect(S.view_url(video.thumb_key, "image/jpeg"))


# --- photos, PDFs and other files: same direct-to-S3 handshake, no processing ---

@forge_bp.route("/api/channels/<int:channel_id>/files", methods=["POST"])
@limiter.limit("60 per hour")
def api_start_file(channel_id):
    channel = _channel_or_404(channel_id)
    if not F.can_upload(current_user, channel):
        abort(403)
    if not S.configured():
        return _json_error("File uploads aren't set up yet.", 503)
    data = _payload()
    size = int(data.get("size") or 0)
    if size <= 0:
        return _json_error("That file is empty.")
    if size > F.MAX_FILE_BYTES:
        return _json_error("Files can be up to 500 MB.")
    f = F.create_file(channel.id, current_user, data.get("name", ""), size, tag=data.get("tag"))
    key = S.file_key(channel.id, f.id, f.name)
    try:
        upload_id, urls = S.start_multipart(key, f.content_type, size)
    except Exception:
        log.exception("forge: couldn't start upload for file %s", f.id)
        F.set_file(f, status="failed")
        return _json_error("Couldn't start the upload. Try again in a minute.", 502)
    F.set_file(f, key=key, upload_id=upload_id)
    return jsonify({"file_id": f.id, "part_size": S.PART_SIZE, "urls": urls}), 201


def _own_file_upload_or_404(file_id):
    f = db.session.get(F.ForgeFile, file_id)
    if f is None or f.status != "uploading" or f.uploader_id != current_user.id:
        abort(404)
    return f


@forge_bp.route("/api/files/<int:file_id>/complete", methods=["POST"])
def api_complete_file(file_id):
    f = _own_file_upload_or_404(file_id)
    data = _payload()
    parts = data.get("parts") or []
    if len(parts) != S.part_count(f.size):
        return _json_error("The upload is missing pieces -- try again.")
    try:
        S.complete_multipart(f.key, f.upload_id, parts)
    except Exception:
        log.exception("forge: couldn't complete upload for file %s", f.id)
        return _json_error("Couldn't finish the upload. Try again.", 502)
    F.set_file(f, status="ready", upload_id=None)
    post = F.add_post(f.channel_id, current_user, data.get("note", ""), file_id=f.id)
    return jsonify({"post": F._post_dict(post, current_user)}), 201


@forge_bp.route("/api/files/<int:file_id>/abort", methods=["POST"])
def api_abort_file(file_id):
    f = _own_file_upload_or_404(file_id)
    try:
        S.abort_multipart(f.key, f.upload_id)
    except Exception:
        log.warning("forge: abort failed for file %s", f.id, exc_info=True)
    F.set_file(f, status="failed", upload_id=None)
    return jsonify({"ok": True})


@forge_bp.route("/file/<int:file_id>")
def view_file(file_id):
    f = db.session.get(F.ForgeFile, file_id)
    if f is None or f.status != "ready":
        abort(404)
    _channel_or_404(f.channel_id)
    post = F.ForgePost.query.filter_by(file_id=f.id).first()
    if post is None or post.deleted_at is not None:
        abort(404)
    inline = f.kind in ("image", "pdf") and not request.args.get("download")
    return redirect(S.view_url(f.key, f.content_type,
                               S.disposition("inline" if inline else "attachment", f.name)))
