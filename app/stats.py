from datetime import date, timedelta

from sqlalchemy import func

from .extensions import db
from .models import Category, Document, DocumentVersion, Folder


def _month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def company_stats(company_ids, visible=None, today=None):
    """Statistics for the given companies. `visible` restricts counts to what a user may see."""
    today = today or date.today()
    live = visible if visible is not None else Document.query.filter(
        Document.company_id.in_(company_ids), Document.deleted_at.is_(None))
    total = live.count()
    ids_sq = live.with_entities(Document.id).scalar_subquery() if visible is not None else None
    size_q = (db.session.query(func.coalesce(func.sum(DocumentVersion.size), 0))
              .join(Document, Document.id == DocumentVersion.document_id)
              .filter(Document.company_id.in_(company_ids)))
    if ids_sq is not None:
        size_q = size_q.filter(Document.id.in_(ids_sq))
    size = size_q.scalar() or 0
    month_start = today.replace(day=1)
    added_month = live.filter(Document.created_at >= month_start).count()
    expired = live.filter(Document.expiry_date < today).count()
    soon = live.filter(Document.expiry_date >= today,
                       Document.expiry_date <= today + timedelta(days=30)).count()
    upcoming = live.filter(Document.expiry_date > today + timedelta(days=30),
                           Document.expiry_date <= today + timedelta(days=90)).count()

    cat_q = (db.session.query(Category.name, func.count(Document.id))
             .join(Document, Document.category_id == Category.id)
             .filter(Document.company_id.in_(company_ids), Document.deleted_at.is_(None)))
    if ids_sq is not None:
        cat_q = cat_q.filter(Document.id.in_(ids_sq))
    by_cat = cat_q.group_by(Category.name).order_by(func.count(Document.id).desc()).all()
    uncategorized = live.filter(Document.category_id.is_(None)).count()
    by_cat = [(n, c) for n, c in by_cat]
    if uncategorized:
        by_cat.append((None, uncategorized))

    # uploads per month, last 12 months (computed in Python for DB portability)
    start = (month_start - timedelta(days=330)).replace(day=1)
    rows = (live.filter(Document.created_at >= start).order_by(None)
            .with_entities(Document.created_at).all())
    months = []
    cur = start
    for _ in range(12):
        months.append(_month_key(cur))
        cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)
    counts = {m: 0 for m in months}
    for (dt,) in rows:
        k = _month_key(dt)
        if k in counts:
            counts[k] += 1
    folders = Folder.query.filter(Folder.company_id.in_(company_ids), Folder.deleted_at.is_(None)).count()
    return {
        "total": total, "size": size, "added_month": added_month,
        "expired": expired, "soon": soon, "upcoming": upcoming, "folders": folders,
        "by_category": by_cat[:10],
        "monthly": [(m, counts[m]) for m in months],
    }


def expiring_documents(query, days=90, today=None, limit=50):
    today = today or date.today()
    return (query.filter(Document.expiry_date.isnot(None),
                         Document.expiry_date <= today + timedelta(days=days))
            .order_by(Document.expiry_date.asc()).limit(limit).all())
