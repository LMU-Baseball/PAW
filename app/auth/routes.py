"""Login / logout / registration / password change, plus the email-driven
verify-address, forgot-password and periodic sign-in-code flows."""
import hashlib
import hmac
import os
import secrets
import time
from urllib.parse import urlparse

from flask import (Blueprint, current_app, flash, redirect, render_template, request,
                   session, url_for)
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, SelectMultipleField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length, ValidationError
from wtforms.widgets import CheckboxInput, ListWidget

from app.auth import tokens
from app.auth.access import account_admin_required
from app.auth.mail import mail_enabled, send_mail
from app.auth.models import (PLAYER_TYPES, User, is_coach_email, is_lmu_email,
                             release_expired_deletions)
from app.auth.models import _utcnow as _now
from app.extensions import db, limiter

auth_bp = Blueprint("auth", __name__)

def _email_shape(form, field):
    # No wtforms.validators.Email() here -- it requires the extra
    # `email_validator` package, which isn't a project dependency.
    local, sep, domain = (field.data or "").strip().rpartition("@")
    if not sep or not local or "." not in domain:
        raise ValidationError("Enter a valid email address.")


def _any_email_allowed(role: str) -> bool:
    """Which sign-ups may use a non-LMU email (2026-12-10, Brad). Recruits
    always can: their access is Forge-only and their code is the gate. Coaches
    signing up with the coach code can too. Players can only while a team code
    is set -- with no code, the LMU domain is the only thing keeping strangers
    out. The weekly PAW summary flags every non-LMU sign-up."""
    if role in ("recruit", "coach"):
        return True
    return bool((os.getenv("PAW_TEAM_CODE") or "").strip())


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Sign in")


def _matches_coach_code(entered: str | None) -> bool:
    """True if `entered` is the configured PAW_COACH_CODE (case-insensitive).
    Read live, not at import time, same reasoning as `_team_code` below."""
    coach_code = (os.getenv("PAW_COACH_CODE") or "").strip()
    return bool(coach_code) and (entered or "").strip().lower() == coach_code.lower()


def _matches_recruit_code(entered: str | None) -> bool:
    """True if `entered` is the configured PAW_RECRUIT_CODE (case-insensitive).
    Unset means recruits can't sign up at all."""
    code = (os.getenv("PAW_RECRUIT_CODE") or "").strip()
    return bool(code) and (entered or "").strip().lower() == code.lower()


def _team_code(form, field):
    # PAW_TEAM_CODE unset/blank = gate disabled (today's domain-only behavior).
    # Read live rather than at import time so a deployed env-var change takes
    # effect without a restart-triggering code change.
    #
    # PAW_COACH_CODE (2026-09-18, Brad: "add a team code so I can share that
    # one with coaches and their account will register as a coach / the team
    # code is for player accounts") -- a second, separate code shared only
    # with coaches. It's always accepted here regardless of PAW_TEAM_CODE's
    # own state (even if the team-code gate is currently open/unset, a coach
    # entering the coach code must never be rejected) -- which of the two
    # codes was actually entered is what decides coach vs. player role, in
    # register() below, not this validator.
    if _matches_coach_code(field.data) or _matches_recruit_code(field.data):
        return
    required = (os.getenv("PAW_TEAM_CODE") or "").strip()
    if not required:
        return
    if (field.data or "").strip().lower() != required.lower():
        raise ValidationError("Incorrect team code.")


def _full_name(form, field):
    # Players signed up as just "Will" or "Colten", which leaves coaches
    # guessing who's who in The Forge and on the Accounts page.
    if len((field.data or "").split()) < 2:
        raise ValidationError("Enter your first and last name.")


def _player_type_field():
    return SelectMultipleField("I'm a", choices=[("position", "Position player"),
                                                 ("pitcher", "Pitcher")],
                               validate_choice=False, option_widget=CheckboxInput(),
                               widget=ListWidget(prefix_label=False))


def _player_type(checked) -> str | None:
    """The stored position from the I'm-a checkboxes (either or both)."""
    picked = set(checked or ())
    if {"position", "pitcher"} <= picked:
        return "both"
    return next((t for t in ("pitcher", "position") if t in picked), None)


def _checked(player_type: str | None) -> list[str]:
    return ["position", "pitcher"] if player_type == "both" else [player_type] if player_type else []


class RegisterForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(max=255), _full_name])
    email = StringField("Email", validators=[DataRequired(), _email_shape])
    team_code = StringField("Team code", validators=[_team_code])
    player_type = _player_type_field()
    password = PasswordField(
        "Password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")])
    confirm = PasswordField("Confirm password", validators=[
        DataRequired(), EqualTo("password", message="Passwords must match.")])
    submit = SubmitField("Create account")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Current password", validators=[DataRequired()])
    new_password = PasswordField(
        "New password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")])
    confirm = PasswordField("Confirm new password", validators=[
        DataRequired(), EqualTo("new_password", message="Passwords must match.")])
    submit = SubmitField("Change password")


class AccountForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired(), Length(max=255), _full_name])
    player_type = _player_type_field()
    submit = SubmitField("Save")


class DigestForm(FlaskForm):
    digest = BooleanField("Email me new Forge messages at 5 PM and 10 PM")
    save_digest = SubmitField("Save email setting")


class WeeklyForm(FlaskForm):
    weekly = BooleanField('Email me the "All Things PAW" summary on Monday mornings')
    save_weekly = SubmitField("Save weekly setting")


class SignOutEverywhereForm(FlaskForm):
    submit = SubmitField("Sign out everywhere")


class EmailForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired()])
    submit = SubmitField("Send link")


class ResetPasswordForm(FlaskForm):
    new_password = PasswordField(
        "New password", validators=[DataRequired(), Length(min=8, message="Use at least 8 characters.")])
    confirm = PasswordField("Confirm new password", validators=[
        DataRequired(), EqualTo("new_password", message="Passwords must match.")])
    submit = SubmitField("Set new password")


_SIGNATURE = ("\n\nGo Lions,\nLMU Baseball\n\n"
              "--\nYou're getting this because this address is registered on the PAW, "
              "the LMU Baseball team's player development site. This inbox isn't "
              "monitored -- for help, ask a coach.")
# School spam filters hold mail from senders they haven't seen before; this
# goes on every "we sent you an email" message until LMU IT allowlists us.
_JUNK_HINT = "Don't see it within a few minutes? Check your Junk/Spam folder."


def _send_verify_email(user: User) -> bool:
    link = url_for("auth.verify_email", token=tokens.make_verify_token(user), _external=True)
    return send_mail(user.email, "LMU Baseball PAW: confirm your email address",
                     f"Hi {user.name},\n\nThanks for signing up for the PAW, LMU Baseball's "
                     f"player development site. To finish creating your account, confirm "
                     f"your email address by opening this link:\n\n{link}\n\n"
                     f"The link expires in 3 days. If you didn't sign up for the PAW, you "
                     f"can safely ignore this email and no account will be activated."
                     f"{_SIGNATURE}")


def _send_reset_email(user: User) -> bool:
    link = url_for("auth.reset_password", token=tokens.make_reset_token(user), _external=True)
    return send_mail(user.email, "LMU Baseball PAW: reset your password",
                     f"Hi {user.name},\n\nWe received a request to reset the password for "
                     f"your PAW account. To choose a new password, open this link:\n\n"
                     f"{link}\n\nThe link expires in 1 hour and can only be used once. "
                     f"If you didn't ask to reset your password, you can ignore this email "
                     f"-- your current password still works.{_SIGNATURE}")


class CodeForm(FlaskForm):
    code = StringField("Code", validators=[DataRequired()])
    submit = SubmitField("Sign in")


_CODE_TTL_SECONDS = 15 * 60
_CODE_MAX_TRIES = 5
_PENDING_KEY = "pending_code_login"


def _code_digest(uid: int, code: str) -> str:
    # The Flask session cookie is signed but NOT encrypted -- the browser can
    # read it -- so the code itself must never be stored there, only a keyed
    # hash the browser can't reverse without SECRET_KEY.
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, f"{uid}:{code}".encode(), hashlib.sha256).hexdigest()


def _start_code_check(user: User, next_url: str | None):
    code = f"{secrets.randbelow(1_000_000):06d}"
    sent = send_mail(user.email, f"LMU Baseball PAW: your sign-in code is {code}",
                     f"Hi {user.name},\n\nHere is your PAW sign-in code:\n\n    {code}\n\n"
                     f"Enter it on the sign-in page within 15 minutes. About once a month "
                     f"the PAW asks for a code like this to make sure only current team "
                     f"members can get in.\n\nIf you didn't just try to sign in, someone "
                     f"may know your password -- change it from the menu after you sign in, "
                     f"or ask a coach to reset it.{_SIGNATURE}")
    if not sent:
        flash("We couldn't send your sign-in code. Try again in a few minutes.", "error")
        return redirect(url_for("auth.login"))
    session[_PENDING_KEY] = {"uid": user.id, "epoch": user.session_epoch or 0,
                             "digest": _code_digest(user.id, code),
                             "exp": time.time() + _CODE_TTL_SECONDS, "tries": 0,
                             "next": next_url}
    return redirect(url_for("auth.login_code"))


def _lookup(email: str | None) -> User | None:
    return User.query.filter_by(email=(email or "").strip().lower()).first()


def _safe_next(target: str | None) -> str | None:
    """Only allow same-site relative redirects (prevents open-redirect)."""
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.netloc == "" and parsed.scheme == "" and target.startswith("/"):
        return target
    return None


@auth_bp.route("/login", methods=["GET", "POST"])
# deduct_when: only count a POST against the budget when it did NOT redirect.
# A successful login returns 302 (redirect to `next`/home); a failed one
# re-renders the form with 200. Without this, correct passwords burn the same
# budget as wrong ones -- so 10 successful logins from the whole shared-account
# team lock everyone out for an hour. Do not simplify this away: the whole
# point is that only failures should ever cost budget.
@limiter.limit("10 per hour", methods=["POST"],
                deduct_when=lambda resp: resp.status_code != 302)
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))
    form = LoginForm()
    if form.validate_on_submit():
        release_expired_deletions()
        user = User.query.filter_by(email=form.email.data.strip().lower()).first()
        if user and user.is_active and user.check_password(form.password.data):
            if mail_enabled() and not user.email_verified:
                flash("Confirm your email first -- check your inbox for the link, "
                      f"or send a new one below. {_JUNK_HINT}", "error")
                return redirect(url_for("auth.resend_verification", email=user.email))
            if user.reverify_due:
                return _start_code_check(user, _safe_next(request.args.get("next")))
            user.record_login()
            db.session.commit()
            login_user(user)
            return redirect(_safe_next(request.args.get("next")) or url_for("main.index"))
        if user and not user.is_active and user.check_password(form.password.data):
            flash(REMOVED_MSG, "error")
        else:
            flash("Invalid email or password.", "error")
    return render_template("auth/login.html", form=form)


@auth_bp.route("/register", methods=["GET", "POST"])
# Same deduct_when shape as /login and for the same reason: only a rejected
# submission (200, re-rendered) should cost budget, not a successful one.
@limiter.limit("10 per hour", methods=["POST"],
                deduct_when=lambda resp: resp.status_code != 302)
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))
    from app.data import forge
    form = RegisterForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        # Coach role from EITHER the email allowlist (PAW_COACH_EMAILS,
        # pre-listed individuals) OR the coach code (self-service, no
        # allowlist maintenance needed) -- either one is sufficient.
        is_coach_signup = is_coach_email(email) or _matches_coach_code(form.team_code.data)
        is_recruit_signup = not is_coach_signup and _matches_recruit_code(form.team_code.data)
        role = "coach" if is_coach_signup else "recruit" if is_recruit_signup else "player"
        release_expired_deletions()
        existing = User.query.filter_by(email=email).first()
        if not is_lmu_email(email) and not _any_email_allowed(role):
            form.email.errors = ["Use your LMU email address (@lmu.edu or @lion.lmu.edu)."]
        elif existing and not existing.is_active:
            flash(REMOVED_MSG, "error")
        elif existing:
            flash("An account with that email already exists. Try signing in instead.", "error")
        elif role == "player" and _player_type(form.player_type.data) not in PLAYER_TYPES:
            form.player_type.errors = ["Pick position player, pitcher, or both."]
        else:
            user = User(email=email, name=form.name.data.strip(), role=role)
            user.set_password(form.password.data)
            if not mail_enabled():
                user.mark_email_verified()
            db.session.add(user)
            db.session.commit()
            if role == "player":
                forge.set_player_type(user, _player_type(form.player_type.data))
            elif role == "recruit":
                forge.sync_channels()
            if user.email_verified:
                login_user(user)
                flash("Account created.", "info")
                return redirect(url_for("main.index"))
            if _send_verify_email(user):
                flash(f"Account created. We sent a confirmation link to {email} -- "
                      f"click it to sign in. {_JUNK_HINT}", "info")
                return redirect(url_for("auth.login"))
            else:
                flash("Account created, but the confirmation email didn't send. "
                      "Try sending it again below.", "error")
            return redirect(url_for("auth.resend_verification", email=email))
    return render_template("auth/register.html", form=form)


@auth_bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    """Let any logged-in account change its own password (verifies the
    current one first). No longer coach-only: accounts are per-person now,
    so there's no shared-login lockout risk."""
    form = ChangePasswordForm()
    if form.validate_on_submit():
        if not current_user.check_password(form.current_password.data):
            flash("Current password is incorrect.", "error")
        else:
            user = current_user._get_current_object()
            user.set_password(form.new_password.data)
            # Logs out every other device (e.g. someone who learned the old
            # password); re-login keeps this browser signed in under the new epoch.
            user.sign_out_everywhere()
            db.session.commit()
            login_user(user)
            flash("Password changed. Any other devices were signed out.", "info")
            return redirect(url_for("main.index"))
    return render_template("auth/change_password.html", form=form)


@auth_bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    """Each person's own settings: the name everyone sees (Forge channel,
    posts, Accounts page) and, for players, position player / pitcher / both."""
    from app.data import forge
    user = current_user._get_current_object()
    form = AccountForm(name=user.name, player_type=_checked(user.player_type))
    if form.validate_on_submit():
        player_type = _player_type(form.player_type.data)
        if user.role == "player" and player_type not in PLAYER_TYPES:
            form.player_type.errors = ["Pick position player, pitcher, or both."]
        else:
            user.name = " ".join(form.name.data.split())
            if user.role == "player" and player_type != user.player_type:
                forge.set_player_type(user, player_type)
            db.session.commit()
            flash("Saved.", "info")
            return redirect(url_for("auth.account"))
    from app.data import forge_digest, paw_weekly
    digest_form = None
    if forge_digest.gets_digests(user):
        digest_form = DigestForm(digest=not forge_digest.is_muted(user.id))
    weekly_form = (WeeklyForm(weekly=not paw_weekly.is_muted(user.id))
                   if user.can_manage_accounts else None)
    return render_template("auth/account.html", form=form, digest_form=digest_form,
                           weekly_form=weekly_form,
                           signout_form=SignOutEverywhereForm())


@auth_bp.route("/account/forge-digest", methods=["POST"])
@login_required
def forge_digest_setting():
    from app.data import forge_digest
    form = DigestForm()
    if form.validate_on_submit():
        forge_digest.set_muted(current_user.id, not form.digest.data)
        flash("Forge emails turned on." if form.digest.data else "Forge emails turned off.", "info")
    return redirect(url_for("auth.account"))


@auth_bp.route("/account/paw-weekly", methods=["POST"])
@login_required
def paw_weekly_setting():
    from app.data import paw_weekly
    form = WeeklyForm()
    if current_user.can_manage_accounts and form.validate_on_submit():
        paw_weekly.set_muted(current_user.id, not form.weekly.data)
        flash("Weekly summary turned on." if form.weekly.data else "Weekly summary turned off.",
              "info")
    return redirect(url_for("auth.account"))


@auth_bp.route("/account/sign-out-everywhere", methods=["POST"])
@login_required
def sign_out_everywhere():
    if SignOutEverywhereForm().validate_on_submit():
        user = current_user._get_current_object()
        user.sign_out_everywhere()
        db.session.commit()
        login_user(user)
        flash("Signed out on every other device.", "info")
    return redirect(url_for("auth.account"))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/verify-email/<token>")
def verify_email(token):
    user = tokens.user_from_verify_token(token)
    if user is None:
        flash("That confirmation link is invalid or has expired. Send a new one below.", "error")
        return redirect(url_for("auth.resend_verification"))
    user.mark_email_verified()
    user.record_login()
    db.session.commit()
    if not user.is_active:
        flash("Email confirmed, but this account is turned off. Ask a coach.", "error")
        return redirect(url_for("auth.login"))
    login_user(user)
    flash("Email confirmed -- welcome to the PAW.", "info")
    return redirect(url_for("main.index"))


# Every POST costs budget (no deduct_when): each one can send an email, so this
# limit is what stops the form being used to spam someone's inbox.
@auth_bp.route("/resend-verification", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def resend_verification():
    if not mail_enabled():
        return redirect(url_for("auth.login"))
    form = EmailForm()
    if request.method == "GET" and request.args.get("email"):
        form.email.data = request.args["email"]
    if form.validate_on_submit():
        user = _lookup(form.email.data)
        if user and user.is_active and not user.email_verified:
            _send_verify_email(user)
        # Same answer whether or not the account exists, so this form can't be
        # used to discover who has a PAW account.
        flash("If that account is waiting on confirmation, a new link is on its way. "
              f"{_JUNK_HINT}", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/email_form.html", form=form, title="Confirm your email",
                           intro="Didn't get the confirmation email? Enter your LMU email "
                                 "and we'll send a new link.",
                           action=url_for("auth.resend_verification"))


NO_ACCOUNT = "There's no PAW account for that email. Check the spelling, or create an account."


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for("auth.change_password"))
    form = EmailForm()
    if mail_enabled() and form.validate_on_submit():
        # Coaches chose a clear "no account" answer over hiding who has one:
        # it's a team-only app and a typo'd email otherwise looks like a lost
        # email. The 5/hour limit above still caps lookups.
        release_expired_deletions()
        user = _lookup(form.email.data)
        if user is None:
            form.email.errors.append(NO_ACCOUNT)
        elif not user.is_active:
            form.email.errors.append(REMOVED_MSG)
        elif not _send_reset_email(user):
            form.email.errors.append("Couldn't send the email right now. Try again in a few "
                                     "minutes, or ask a coach.")
        else:
            flash(f"Reset link sent to {user.email}. It expires in 1 hour. {_JUNK_HINT}", "info")
            return redirect(url_for("auth.login"))
    return render_template("auth/email_form.html", form=form, title="Forgot password",
                           intro="Enter your LMU email and we'll send you a link to choose "
                                 "a new password.",
                           action=url_for("auth.forgot_password"),
                           disabled=not mail_enabled())


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = tokens.user_from_reset_token(token)
    if user is None:
        flash("That reset link is invalid, expired, or already used. Request a new one.", "error")
        return redirect(url_for("auth.forgot_password"))
    form = ResetPasswordForm()
    if form.validate_on_submit():
        user.set_password(form.new_password.data)
        # Receiving the link proves they own the address.
        user.mark_email_verified()
        user.sign_out_everywhere()
        db.session.commit()
        logout_user()
        flash("Password updated -- sign in with your new password.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html", form=form, token=token)


class AccountActionForm(FlaskForm):
    """Empty form -- exists only to carry the CSRF token on the per-row
    action buttons of the accounts page."""


_ACCOUNT_ACTIONS = ("deactivate", "activate", "make-coach", "make-player",
                    "sign-out", "send-reset", "reset-password", "delete", "restore",
                    "release")
_SELF_BLOCKED = {"deactivate", "make-player", "sign-out", "reset-password", "delete",
                 "release"}
REMOVED_MSG = "This email was removed from the PAW. Ask a coach if you think that's a mistake."
# Until account email is live, a coach resets a forgotten password to this
# and tells the player to change it after signing in.
DEFAULT_RESET_PASSWORD = "golions"


@auth_bp.route("/accounts")
@login_required
@account_admin_required
def accounts():
    release_expired_deletions()
    users = User.query.filter_by(is_active=True).order_by(User.role, User.name).all()
    removed = (User.query.filter_by(is_active=False).filter(User.released_at.is_(None))
               .order_by(User.removed_at.desc(), User.name).all())
    return render_template("auth/accounts.html", users=users, removed=removed,
                           form=AccountActionForm(), mail_on=mail_enabled())


@auth_bp.route("/accounts/<int:user_id>/<action>", methods=["POST"])
@login_required
@account_admin_required
def account_action(user_id, action):
    form = AccountActionForm()
    user = db.session.get(User, user_id)
    if action not in _ACCOUNT_ACTIONS or user is None or not form.validate_on_submit():
        flash("That action couldn't be completed.", "error")
        return redirect(url_for("auth.accounts"))
    # The confirm checkbox is enforced here too, not just in the popup's JS.
    if request.form.get("confirm") != "yes":
        flash("Tick the confirmation box to perform that action.", "error")
        return redirect(url_for("auth.accounts"))
    if user.id == current_user.id and action in _SELF_BLOCKED:
        # A coach turning off or demoting their own account would lock them
        # out of this page with no way back in except the server CLI.
        flash("You can't do that to your own account.", "error")
        return redirect(url_for("auth.accounts"))

    if action in ("deactivate", "delete"):
        # Kept, not erased: they're signed out, can't sign in, and the email
        # stays taken so they can't sign up again. Undo with Restore account.
        user.is_active = False
        user.removed_at = _now()
        user.sign_out_everywhere()
        msg = (f"Deleted {user.name} ({user.email}). They can't sign in or sign up again "
               "unless you restore them under Deleted accounts.")
    elif action in ("activate", "restore"):
        if user.released_at is not None:
            flash("That account's email was already freed for a new sign-up.", "error")
            return redirect(url_for("auth.accounts"))
        user.is_active = True
        user.removed_at = None
        msg = f"Restored {user.name} ({user.email}). They can sign in again."
    elif action == "release":
        if user.is_active or user.released_at is not None:
            flash("Delete the account first.", "error")
            return redirect(url_for("auth.accounts"))
        email = user.email
        user.release_email()
        msg = f"{email} can sign up for a new PAW account now."
    elif action == "make-coach":
        user.role = "coach"
        msg = f"{user.email} is now a coach."
    elif action == "make-player":
        user.role = "player"
        msg = f"{user.email} is now a player."
    elif action == "sign-out":
        user.sign_out_everywhere()
        msg = f"Signed {user.email} out of every device."
    elif action == "reset-password":
        user.set_password(DEFAULT_RESET_PASSWORD)
        user.sign_out_everywhere()
        msg = (f"Reset {user.email}'s password to \"{DEFAULT_RESET_PASSWORD}\". "
               "Have them change it after signing in.")
    else:
        if not (mail_enabled() and user.is_active and _send_reset_email(user)):
            flash(f"Couldn't send a reset email to {user.email}.", "error")
            return redirect(url_for("auth.accounts"))
        msg = (f"Sent a password reset link to {user.email}. Tell them to check "
               "Junk/Spam if it doesn't show up.")
    db.session.commit()
    flash(msg, "info")
    return redirect(url_for("auth.accounts"))


@auth_bp.route("/accounts/<int:user_id>/info", methods=["POST"])
@login_required
@account_admin_required
def account_info(user_id):
    """A coach fixing someone's name (e.g. adding a last name for The Forge),
    switching them between player and coach, and for players setting
    position player / pitcher / both (e.g. a two-way player in the fall
    who's only pitching in the spring)."""
    from app.data import forge
    user = db.session.get(User, user_id)
    if user is None or not AccountActionForm().validate_on_submit():
        flash("That action couldn't be completed.", "error")
        return redirect(url_for("auth.accounts"))
    name = " ".join((request.form.get("name") or "").split())
    if len(name.split()) < 2 or len(name) > 255:
        flash("Enter a first and last name.", "error")
        return redirect(url_for("auth.accounts"))
    role = request.form.get("role", user.role)
    # Demoting yourself would lock you out of this page (same rule as Make player).
    if role not in ("player", "coach") or user.id == current_user.id:
        role = user.role
    player_type = None
    if role == "player":
        player_type = _player_type(request.form.getlist("player_type"))
        if player_type is None:
            flash("Pick position player, pitcher, or both.", "error")
            return redirect(url_for("auth.accounts"))
    user.name = name
    user.role = role
    if player_type is not None and player_type != user.player_type:
        forge.set_player_type(user, player_type)
    db.session.commit()
    flash(f"Saved {user.name}'s info.", "info")
    return redirect(url_for("auth.accounts"))


# The tries counter lives in the client's cookie, so a replayed cookie could
# reset it -- this per-IP limit is the real brute-force bound (10 guesses an
# hour against a 1-in-a-million code that expires in 15 minutes).
@auth_bp.route("/login/code", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def login_code():
    pending = session.get(_PENDING_KEY)
    if not pending or time.time() > pending.get("exp", 0):
        session.pop(_PENDING_KEY, None)
        flash("That sign-in code expired. Sign in again to get a new one.", "error")
        return redirect(url_for("auth.login"))
    user = db.session.get(User, pending["uid"])
    if user is None or not user.is_active or (user.session_epoch or 0) != pending["epoch"]:
        session.pop(_PENDING_KEY, None)
        return redirect(url_for("auth.login"))
    form = CodeForm()
    if form.validate_on_submit():
        entered = "".join(ch for ch in form.code.data if ch.isdigit())
        if hmac.compare_digest(_code_digest(user.id, entered), pending["digest"]):
            session.pop(_PENDING_KEY, None)
            user.mark_email_checked()
            user.record_login()
            db.session.commit()
            login_user(user)
            return redirect(pending.get("next") or url_for("main.index"))
        pending["tries"] += 1
        if pending["tries"] >= _CODE_MAX_TRIES:
            session.pop(_PENDING_KEY, None)
            flash("Too many wrong codes. Sign in again to get a new one.", "error")
            return redirect(url_for("auth.login"))
        session[_PENDING_KEY] = pending
        flash("That code didn't match. Check the most recent email.", "error")
    return render_template("auth/login_code.html", form=form, email=user.email)
