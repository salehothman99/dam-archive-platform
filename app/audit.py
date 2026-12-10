import json

from flask import has_request_context, request
from flask_login import current_user

from .extensions import db
from .models import AuditLog


def client_ip():
    if not has_request_context():
        return None
    return request.remote_addr


def log(action, company_id=None, target_type=None, target_id=None, user=None, **details):
    if user is None and has_request_context() and current_user.is_authenticated:
        user = current_user
    entry = AuditLog(
        company_id=company_id,
        user_id=user.id if user else None,
        user_label=(user.email if user else details.pop("user_label", None)),
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=json.dumps(details, ensure_ascii=False) if details else None,
        ip=client_ip(),
    )
    db.session.add(entry)
    return entry
