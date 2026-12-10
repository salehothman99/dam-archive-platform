import os
import secrets

from flask import Flask, g, render_template, request, session
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config
from .extensions import csrf, db, login_manager
from . import i18n


def create_app(config_object=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object or Config)
    if app.config["SECRET_KEY"] == "dev-insecure-change-me" and not app.config.get("TESTING") \
            and os.environ.get("FLASK_ENV") == "production":
        raise RuntimeError("SECRET_KEY must be set in production")
    if app.config.get("TRUST_PROXY"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    for d in (app.instance_path, app.config["STORAGE_DIR"], app.config["BACKUP_DIR"]):
        os.makedirs(d, exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = None
    login_manager.session_protection = "strong"

    from .models import User

    @login_manager.user_loader
    def load_user(uid):
        u = db.session.get(User, int(uid))
        return u if u and u.is_active else None

    from .views import admin, auth, docs, main
    app.register_blueprint(auth.bp)
    app.register_blueprint(main.bp)
    app.register_blueprint(docs.bp)
    app.register_blueprint(admin.bp)

    from . import cli
    cli.register(app)

    i18n.init_app(app)

    @app.before_request
    def _nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            f"script-src 'self' 'nonce-{g.get('csp_nonce', '')}'; object-src 'none'; "
            "frame-src 'self'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'",
        )
        if app.config.get("SESSION_COOKIE_SECURE"):
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        if current_user.is_authenticated and resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    for code in (400, 403, 404, 413, 429, 500):
        app.register_error_handler(code, _error_page(code))

    from flask_wtf.csrf import CSRFError

    @app.errorhandler(CSRFError)
    def _csrf(e):
        return render_template("error.html", code=400, message=i18n.gettext("انتهت صلاحية النموذج، أعد تحميل الصفحة وحاول مجدداً.")), 400

    return app


def _error_page(code):
    def handler(e):
        if request.path.startswith("/api/"):
            return {"ok": False, "error": str(code)}, code
        return render_template("error.html", code=code), code
    return handler
