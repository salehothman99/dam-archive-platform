"""Expiry alerts by e-mail: one digest per recipient, each threshold notified once."""
import logging
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from html import escape

from flask import current_app

from . import audit
from .extensions import db
from .models import (ROLE_COMPANY_ADMIN, ROLE_GROUP_ADMIN, AlertLog, Company, Document,
                     User)
from .security import location_access

log = logging.getLogger(__name__)


def due_alerts(company, today=None):
    """Yield (document, threshold) pairs whose threshold was crossed and not yet notified."""
    today = today or date.today()
    ths = company.thresholds()
    horizon = today + timedelta(days=max(ths))
    docs = (Document.query.filter(Document.company_id == company.id, Document.deleted_at.is_(None),
                                  Document.expiry_date.isnot(None), Document.expiry_date <= horizon,
                                  Document.expiry_date >= today - timedelta(days=1)).all())
    for d in docs:
        left = (d.expiry_date - today).days
        crossed = [t for t in ths if left <= t]
        if not crossed and left >= 0:
            continue
        t = min(crossed) if crossed else 0
        if left < 0:
            t = 0
        sent = AlertLog.query.filter_by(document_id=d.id, expiry_date=d.expiry_date, threshold=t).first()
        if sent is None:
            yield d, t


def recipients(company):
    cond = (User.company_id == company.id) | (User.role == ROLE_GROUP_ADMIN)
    if company.parent_id:
        cond = cond | ((User.company_id == company.parent_id) & (User.role == ROLE_COMPANY_ADMIN))
    return User.query.filter(User.active.is_(True), User.receive_alerts.is_(True)).filter(cond).all()


def send_mail(to, subject, html, text):
    cfg = current_app.config
    if not cfg["MAIL_SERVER"]:
        log.info("MAIL_SERVER not set; would send '%s' to %s", subject, to)
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["MAIL_FROM"]
    msg["To"] = to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    cls = smtplib.SMTP_SSL if cfg["MAIL_USE_SSL"] else smtplib.SMTP
    with cls(cfg["MAIL_SERVER"], cfg["MAIL_PORT"], timeout=30) as s:
        if cfg["MAIL_USE_TLS"] and not cfg["MAIL_USE_SSL"]:
            s.starttls()
        if cfg["MAIL_USERNAME"]:
            s.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
        s.send_message(msg)
    return True


def _digest(company, items, today):
    base = current_app.config["BASE_URL"].rstrip("/")
    rows_html, rows_txt = [], []
    for d, _t in sorted(items, key=lambda x: x[0].expiry_date):
        left = (d.expiry_date - today).days
        state = "منتهي منذ %d يوم" % -left if left < 0 else ("ينتهي اليوم" if left == 0 else "متبقٍ %d يوم" % left)
        rows_html.append(
            f"<tr><td><a href='{base}/documents/{d.id}'>{escape(d.title)}</a></td>"
            f"<td>{escape(d.doc_number or '')}</td><td>{d.expiry_date}</td><td>{state}</td></tr>")
        rows_txt.append(f"- {d.title} ({d.doc_number or '-'}) — {d.expiry_date} — {state}: {base}/documents/{d.id}")
    html = (f"<div dir='rtl' style='font-family:Tahoma,Arial'><h3>تنبيه انتهاء مستندات — {escape(company.name_ar)}</h3>"
            "<table border='1' cellpadding='6' style='border-collapse:collapse'>"
            "<tr><th>المستند</th><th>الرقم</th><th>تاريخ الانتهاء</th><th>الحالة</th></tr>"
            + "".join(rows_html) + "</table></div>")
    text = f"تنبيه انتهاء مستندات — {company.name_ar}\n" + "\n".join(rows_txt)
    return html, text


def send_expiry_alerts(today=None):
    today = today or date.today()
    total = 0
    for company in Company.query.filter_by(active=True).all():
        items = list(due_alerts(company, today))
        if not items:
            continue
        for user in recipients(company):
            mine = [(d, t) for d, t in items if location_access(user, company.id, d.folder_id) != "none"]
            if not mine:
                continue
            html, text = _digest(company, mine, today)
            try:
                send_mail(user.email, f"تنبيه: {len(mine)} مستند قارب على الانتهاء — {company.name_ar}", html, text)
            except Exception as exc:  # noqa: BLE001
                log.error("mail to %s failed: %s", user.email, exc)
                db.session.rollback()
                return total
        for d, t in items:
            db.session.add(AlertLog(document_id=d.id, expiry_date=d.expiry_date, threshold=t))
        audit.log("alerts_sent", company.id, count=len(items), user_label="system")
        db.session.commit()
        total += len(items)
    return total
