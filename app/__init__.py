"""PAW — LMU Baseball analytics web app (Flask + Dash).

Application factory. Wires the user store, login, blueprints, the Dash
dashboards, and CLI commands.
"""
import os

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config


def create_app(config_object=Config) -> Flask:
    server = Flask(__name__, instance_relative_config=True)
    server.config.from_object(config_object)

    # Render terminates TLS at its edge and nginx does the same on Lightsail;
    # both forward plain HTTP with X-Forwarded-* headers. Without this, Flask
    # believes every request is insecure -- which silently disables Secure
    # cookies and hands the rate limiter the proxy's IP instead of the client's.
    # Safe with no proxy in front: ProxyFix only overrides when the header
    # is actually present.
    server.wsgi_app = ProxyFix(server.wsgi_app, x_for=1, x_proto=1, x_host=1)

    @server.before_request
    def _make_session_permanent():
        # Opts every session into PERMANENT_SESSION_LIFETIME. Without this the
        # cookie is a browser-session cookie and the 30-day sliding window
        # never applies.
        from flask import session
        session.permanent = True

    # Ensure the instance folder exists (for the default SQLite app DB).
    os.makedirs(server.instance_path, exist_ok=True)
    default_db_dir = os.path.join(os.path.dirname(server.root_path), "instance")
    os.makedirs(default_db_dir, exist_ok=True)

    from app.extensions import db, login_manager
    db.init_app(server)
    login_manager.init_app(server)

    from app.extensions import limiter
    # Never throttle the test suite -- unless a config subclass explicitly
    # opts back in (RATELIMIT_ENABLED set in its own class body, not just
    # inherited from Config), which is how
    # tests/test_security.py::test_repeated_failed_logins_are_blocked
    # exercises the limiter under TESTING.
    #
    # `Config` itself carries RATELIMIT_ENABLED in its own class body, so a bare
    # `vars(config_object)` check would treat the default as an opt-in and leave
    # the limiter live under TESTING. Only a real subclass can opt back in.
    explicit_opt_in = (config_object is not Config
                       and "RATELIMIT_ENABLED" in vars(config_object))
    if server.config.get("TESTING") and not explicit_opt_in:
        server.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(server)

    # Import models so they register with SQLAlchemy + the login user_loader.
    from app.auth import models  # noqa: F401
    from app.data import notes  # noqa: F401  (registers GameNote for create_all)
    from app.data import dev_plans  # noqa: F401  (registers DevPlan for create_all)
    from app.data import practice_plans  # noqa: F401  (registers practice-plan models)
    from app.data import forge  # noqa: F401  (registers Forge models)
    from app.data import inventory  # noqa: F401  (registers the inventory table)
    from app.data import forge_digest  # noqa: F401  (registers digest tables)
    from app.data import paw_weekly  # noqa: F401  (registers weekly-summary tables)
    from app.data import pitching_program  # noqa: F401  (registers program tables)
    from app.data import pitching_grid  # noqa: F401  (registers Pitching Grid tables)
    from app.data import arm_care  # noqa: F401  (registers Lions Arm Care tables)

    from app.auth.routes import auth_bp
    from app.main.routes import main_bp
    server.register_blueprint(auth_bp)
    server.register_blueprint(main_bp)

    from app.reports.routes import report_bp
    server.register_blueprint(report_bp)

    from app.forge.routes import forge_bp
    server.register_blueprint(forge_bp)

    from app.pitching_grid.routes import grid_bp
    server.register_blueprint(grid_bp)

    from app.iron_den.routes import iron_bp
    server.register_blueprint(iron_bp)
    from app.arm_care.routes import arm_bp
    server.register_blueprint(arm_bp)

    from app.auth.access import register_recruit_guard
    register_recruit_guard(server)

    from app.security import register_rate_limit_handler, register_security_headers
    register_security_headers(server)
    register_rate_limit_handler(server)

    from app.dashboards import register_dashboards
    register_dashboards(server)

    from app.cli import register_cli
    register_cli(server)

    # Cross-process cache invalidation: web workers poll the precalc data-version
    # stamp and clear their in-process caches when a separate-process rebuild
    # (the daily cron) bumps it.
    from app.data import cache, precalc
    cache.configure(version_reader=precalc.read_data_version)

    # Warm the per-open serve_layout caches in the background so even the first
    # dashboard open is fast. Guarded by PAW_WARM_CACHE (run.py sets it) so
    # tests/CLI never spawn the thread or hit the DB at import.
    if os.getenv("PAW_WARM_CACHE"):
        from app.warmup import start_warm_thread
        start_warm_thread()

    with server.app_context():
        db.create_all()
        from app.auth.models import ensure_user_columns
        ensure_user_columns()
        from app.data.forge import ensure_columns as ensure_forge_columns
        ensure_forge_columns()
        from app.data.pitching_program import ensure_columns as ensure_program_columns
        ensure_program_columns()
        from app.data.practice_plans import seed_plans
        seed_plans()
        # Provision shared logins from env vars when present (lets a shell-less
        # host with an ephemeral disk — e.g. Render free tier — seed its own
        # accounts on every boot). No-op when the PAW_SEED_* vars are unset.
        from app.auth.models import seed_users_from_env
        seed_users_from_env()

    return server
