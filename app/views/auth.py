import re
from datetime import timedelta
from urllib.parse import urlparse

from flask import (Blueprint, current_app, flash, redirect, render_template,
                   request, session, url_for)
from flask_login import current_user, login_required, login_user, logout_user

from .. import audit
from ..extensions import db
from ..i18n import gettext as _
from ..models import User, utcnow

bp = Blueprint("auth", __name__)

# Pre-computed hash so unknown e-mails take as long as known ones.
_DUMMY = None


def password_problem(pw):
    if len(pw or "") < 10:
        return _("كلمة المرور يجب ألا تقل عن 10 أحرف.")
    if not re.search(r"[A-Za-z؀-ۿ]", pw) or not re.search(r"\d", pw):
        return _("كلمة المرور يجب أن تحتوي على حروف وأرقام.")
    return None


def _safe_next(target):
    if not target:
        return None
    p = urlparse(target)
    if p.scheme or p.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


@bp.route("/login", methods=["GET", "POST"])
def login():
    global _DUMMY
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    error = None
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        user = User.query.filter(db.func.lower(User.email) == email).first()
        cfg = current_app.config
        if user and user.is_locked:
            error = _("تم قفل الحساب مؤقتاً بسبب محاولات دخول فاشلة. حاول بعد {m} دقيقة.",
                      m=max(1, int((user.locked_until - utcnow()).total_seconds() // 60) + 1))
            audit.log("login_failed", user.company_id, "user", user.id, user=user, reason="locked")
            db.session.commit()
        elif user and user.check_password(pw):
            if not user.is_active:
                error = _("الحساب غير مفعّل. تواصل مع مدير النظام.")
            else:
                user.failed_attempts = 0
                user.locked_until = None
                user.last_login_at = utcnow()
                session.clear()
                session.permanent = True
                login_user(user)
                session["lang"] = user.language
                audit.log("login", user.company_id, "user", user.id, user=user)
                db.session.commit()
                if user.must_change_password:
                    return redirect(url_for("auth.account"))
                return redirect(_safe_next(request.args.get("next")) or url_for("main.dashboard"))
        else:
            if user is None:
                if _DUMMY is None:
                    from werkzeug.security import generate_password_hash
                    _DUMMY = generate_password_hash("dummy-password")
                from werkzeug.security import check_password_hash
                check_password_hash(_DUMMY, pw)
                audit.log("login_failed", None, user_label=email[:200], reason="unknown")
            else:
                user.failed_attempts += 1
                if user.failed_attempts >= cfg["LOGIN_MAX_ATTEMPTS"]:
                    user.locked_until = utcnow() + timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"])
                    user.failed_attempts = 0
                    audit.log("lockout", user.company_id, "user", user.id, user=user)
                else:
                    audit.log("login_failed", user.company_id, "user", user.id, user=user, reason="password")
            db.session.commit()
            error = _("البريد الإلكتروني أو كلمة المرور غير صحيحة.")
    return render_template("auth/login.html", error=error), (401 if error else 200)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    audit.log("logout", current_user.company_id, "user", current_user.id)
    db.session.commit()
    lang = session.get("lang")
    logout_user()
    session.clear()
    if lang:
        session["lang"] = lang
    return redirect(url_for("auth.login"))


@bp.route("/lang/<code>", methods=["POST"])
def set_lang(code):
    if code in ("ar", "en"):
        session["lang"] = code
        if current_user.is_authenticated:
            current_user.language = code
            db.session.commit()
    return redirect(_safe_next(request.form.get("next")) or url_for("main.dashboard"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        cur = request.form.get("current_password") or ""
        new = request.form.get("new_password") or ""
        conf = request.form.get("confirm_password") or ""
        if not current_user.check_password(cur):
            flash(_("كلمة المرور الحالية غير صحيحة."), "error")
        elif new != conf:
            flash(_("كلمتا المرور غير متطابقتين."), "error")
        elif password_problem(new):
            flash(password_problem(new), "error")
        else:
            current_user.set_password(new)
            current_user.must_change_password = False
            audit.log("password_change", current_user.company_id, "user", current_user.id)
            db.session.commit()
            flash(_("تم تغيير كلمة المرور."), "success")
            return redirect(url_for("main.dashboard"))
    return render_template("auth/account.html")
