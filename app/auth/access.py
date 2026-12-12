"""Role-based access helpers."""
from functools import wraps

from flask import abort
from flask_login import current_user


def role_required(*roles):
    """Restrict a view to the given role(s). 401 if anonymous, 403 if wrong role."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# Where a recruit may go: The Forge, signing in/out and their own account
# pages. Everything else (dashboards, boards, reports, video) sends them to
# their Forge channel -- coaches decided 2026-12-10 that recruits get no pitch
# data, so they can't pass it to another program if they decommit.
_RECRUIT_BLUEPRINTS = {"forge"}
_RECRUIT_AUTH_ENDPOINTS = {
    "auth.login", "auth.logout", "auth.account", "auth.sign_out_everywhere",
    "auth.change_password", "auth.verify_email", "auth.resend_verification",
    "auth.forgot_password", "auth.reset_password", "auth.login_code",
    "auth.forge_digest_setting",
}


def recruit_allowed(endpoint: str | None, blueprint: str | None) -> bool:
    return (endpoint == "static" or blueprint in _RECRUIT_BLUEPRINTS
            or endpoint in _RECRUIT_AUTH_ENDPOINTS)


def register_recruit_guard(server) -> None:
    @server.before_request
    def _recruits_stay_in_the_forge():
        from flask import jsonify, redirect, request, url_for
        if not (current_user.is_authenticated and getattr(current_user, "is_recruit", False)):
            return None
        if recruit_allowed(request.endpoint, request.blueprint):
            return None
        if request.method == "GET" and "/_dash-" not in request.path:
            return redirect(url_for("forge.index"))
        return jsonify({"error": "Recruit accounts only have access to The Forge."}), 403


def account_admin_required(view):
    """Account management (/accounts): coaches on the PAW_ACCOUNT_ADMINS list."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(401)
        if not current_user.can_manage_accounts:
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def can_view_player(user, trackman_id) -> bool:
    """Standalone check usable outside a view (e.g. inside Dash callbacks)."""
    if not getattr(user, "is_authenticated", False):
        return False
    return user.can_view_player(trackman_id)


def can_view_pitcher_report(user, pitcher_id) -> bool:
    """Team-transparent VIEW: any authenticated account may view any pitcher
    report. (Generating/downloading a report is a read; write access to boards
    and notes is gated separately, coach-only.)"""
    return bool(getattr(user, "is_authenticated", False))


def can_view_bullpen(user, pitcher_trackman_id) -> bool:
    """Team-transparent VIEW: any authenticated account may view any bullpen."""
    return bool(getattr(user, "is_authenticated", False))
