import csv
import io
from datetime import date, datetime, timedelta

from flask import (Blueprint, Response, abort, redirect, render_template,
                   request, session, url_for)
from flask_login import current_user, login_required
from sqlalchemy import or_

from .. import audit
from ..arabic import normalize, strip_al, tokens
from ..extensions import db
from ..i18n import RELATION_LABELS, gettext as _
from ..models import Category, Company, Document, DocumentVersion, Folder, AuditLog
from ..security import (accessible_companies, current_company, folder_access_map,
                        is_admin_of, managed_company_ids, visible_documents_query)
from ..fields import company_fields
from ..stats import company_stats, expiring_documents

bp = Blueprint("main", __name__)


@bp.before_app_request
def force_password_change():
    if (current_user.is_authenticated and current_user.must_change_password
            and request.endpoint not in ("auth.account", "auth.logout", "auth.set_lang", "static")):
        return redirect(url_for("auth.account"))


@bp.route("/")
@login_required
def dashboard():
    comp = current_company()
    if comp is None:
        if current_user.is_group_admin:
            return redirect(url_for("admin.companies"))
        abort(403)
    visible = visible_documents_query(current_user, [comp.id])
    stats = company_stats([comp.id], None if is_admin_of(current_user, comp.id) else visible)
    expiring = expiring_documents(visible, days=max(comp.thresholds()), limit=10)
    recent = visible.order_by(Document.created_at.desc()).limit(8).all()
    activity = []
    if is_admin_of(current_user, comp.id):
        activity = (AuditLog.query.filter_by(company_id=comp.id)
                    .order_by(AuditLog.id.desc()).limit(8).all())
    return render_template("dashboard.html", stats=stats, expiring=expiring, recent=recent,
                           activity=activity, today=date.today())


def rollup_companies(user):
    """Companies shown on the roll-up dashboard: all for group admins; parent + subsidiaries."""
    ids = managed_company_ids(user)
    if user.is_group_admin:
        return Company.query.order_by(Company.id).all()
    if len(ids) > 1:
        return accessible_companies(user)
    return []


@bp.route("/group")
@login_required
def group_dashboard():
    comps = rollup_companies(current_user)
    if not comps and not current_user.is_group_admin:
        abort(403)
    ids = [c.id for c in comps]
    overall = company_stats(ids) if ids else None
    per = [(c, company_stats([c.id])) for c in comps]
    visible = visible_documents_query(current_user, ids)
    expiring = expiring_documents(visible, days=30, limit=15)
    parent = None if current_user.is_group_admin else current_user.company
    return render_template("group_dashboard.html", overall=overall, per=per,
                           expiring=expiring, today=date.today(), parent=parent)


@bp.route("/switch/<int:cid>", methods=["POST"])
@login_required
def switch_company(cid):
    if cid not in managed_company_ids(current_user) or db.session.get(Company, cid) is None:
        abort(403)
    session["company_id"] = cid
    nxt = request.form.get("next") or ""
    # stay on generic pages; folder/document pages belong to the old company
    if nxt.startswith("/") and not nxt.startswith("//") and nxt.split("?")[0] in (
            "/", "/alerts", "/search", "/browse", "/trash", "/admin/users", "/admin/categories",
            "/admin/audit", "/admin/import"):
        return redirect(nxt)
    return redirect(url_for("main.dashboard"))


@bp.route("/alerts")
@login_required
def alerts():
    comp = current_company()
    if comp is None:
        abort(404)
    scope = request.args.get("scope", "90")
    visible = visible_documents_query(current_user, [comp.id])
    days = {"30": 30, "90": 90, "365": 365}.get(scope, 90)
    docs = expiring_documents(visible, days=days, limit=500)
    return render_template("alerts.html", docs=docs, scope=scope, today=date.today())


def _parse_date(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date() if s else None
    except ValueError:
        return None


def descendant_ids(folder_id, amap, company_id):
    rows = Folder.query.filter(Folder.company_id == company_id, Folder.id.in_(list(amap.keys()))) \
        .with_entities(Folder.id, Folder.parent_id).all()
    children = {}
    for fid, pid in rows:
        children.setdefault(pid, []).append(fid)
    out, stack = [], [folder_id]
    while stack:
        f = stack.pop()
        if f in amap:
            out.append(f)
            stack.extend(children.get(f, []))
    return out


def build_search(args):
    """Return (query, company_ids, filters) honouring permissions and filters."""
    comp = current_company()
    multi = [c.id for c in accessible_companies(current_user)]
    scope_all = len(multi) > 1 and args.get("scope") == "all"
    company_ids = multi if scope_all else [comp.id]
    q = visible_documents_query(current_user, company_ids)
    text = (args.get("q") or "").strip()
    toks = [strip_al(t) for t in tokens(text)]
    for t in toks:
        q = q.filter(Document.search_text.contains(t, autoescape=True))
    if not scope_all:
        fid = args.get("folder", type=int)
        if fid:
            amap = folder_access_map(current_user, comp.id)
            q = q.filter(Document.folder_id.in_(descendant_ids(fid, amap, comp.id) or [-1]))
        cid = args.get("category", type=int)
        if cid:
            q = q.filter(Document.category_id == cid)
        cf = args.get("cf", type=int)
        cfv = (args.get("cfv") or "").strip()
        if cf and cfv:
            from ..fields import parse_value
            from ..models import CustomField
            field = db.session.get(CustomField, cf)
            if field is not None and field.company_id == comp.id:
                val = Document.extra[str(field.id)].as_string()
                if field.field_type == "text":
                    q = q.filter(val.ilike(f"%{cfv}%"))
                else:
                    try:
                        q = q.filter(val == parse_value(field, cfv))
                    except ValueError:
                        from sqlalchemy import false
                        q = q.filter(false())
    party = (args.get("party") or "").strip()
    if party:
        q = q.filter(Document.party.ilike(f"%{party}%"))
    if (d := _parse_date(args.get("from"))):
        q = q.filter(Document.issue_date >= d)
    if (d := _parse_date(args.get("to"))):
        q = q.filter(Document.issue_date <= d)
    today = date.today()
    exp = args.get("expiry")
    if exp == "expired":
        q = q.filter(Document.expiry_date < today)
    elif exp in ("30", "90"):
        q = q.filter(Document.expiry_date >= today, Document.expiry_date <= today + timedelta(days=int(exp)))
    elif exp == "has":
        q = q.filter(Document.expiry_date.isnot(None))
    tag = (args.get("tag") or "").strip()
    if tag:
        q = q.filter(Document.tags.ilike(f"%{tag}%"))
    sort = args.get("sort", "recent")
    order = {
        "recent": Document.created_at.desc(),
        "title": Document.title.asc(),
        "expiry": Document.expiry_date.asc(),
        "issue": Document.issue_date.desc(),
    }.get(sort, Document.created_at.desc())
    q = q.order_by(order, Document.id.desc())
    return q, toks, company_ids, scope_all


def snippet(doc, toks, width=90):
    if not toks:
        return ""
    s = doc.search_text or ""
    i = s.find(toks[0])
    if i < 0:
        return ""
    a = max(0, i - width // 2)
    return ("…" if a else "") + s[a:i + width // 2] + ("…" if i + width // 2 < len(s) else "")


@bp.route("/search")
@login_required
def search():
    comp = current_company()
    if comp is None:
        abort(404)
    q, toks, company_ids, scope_all = build_search(request.args)
    page = max(1, request.args.get("page", 1, type=int))
    per = 25
    total = q.count()
    docs = q.offset((page - 1) * per).limit(per).all()
    categories = Category.query.filter_by(company_id=comp.id).order_by(Category.name).all()
    amap = folder_access_map(current_user, comp.id)
    folders = Folder.query.filter(Folder.id.in_(list(amap.keys()) or [-1])).order_by(Folder.name).all()
    searched = any(request.args.get(k) for k in ("q", "folder", "category", "party", "from", "to", "expiry", "tag", "cfv"))
    return render_template("search.html", docs=docs, total=total, page=page, per=per,
                           toks=toks, categories=categories, folders=folders, args=request.args,
                           fields=company_fields(comp.id),
                           scope_all=scope_all, searched=searched,
                           snippet=lambda d: snippet(d, toks), today=date.today())


@bp.route("/export.csv")
@login_required
def export_csv():
    comp = current_company()
    if comp is None:
        abort(404)
    q, _t, company_ids, scope_all = build_search(request.args)
    docs = q.limit(100000).all()
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    labels, by_company = [], {}
    for cid in company_ids:
        by_company[cid] = {f.label: str(f.id) for f in company_fields(cid, active_only=False)}
        labels += [lb for lb in by_company[cid] if lb not in labels]
    w.writerow(["id", "company", "title", "doc_number", "folder_path", "category", "party",
                "issue_date", "expiry_date", "tags", "notes", "file_name", "versions",
                "size_bytes", "created_at", "parent_id", "parent_doc_number", "relation"] + labels)
    paths = {}
    for d in docs:
        cur = d.current
        fmap, extra = by_company.get(d.company_id, {}), d.extra or {}
        custom = [extra.get(fmap.get(lb, ""), "") for lb in labels]
        w.writerow([d.id, d.company.code, d.title, d.doc_number or "", folder_path(d.folder, paths),
                    d.category.name if d.category else "", d.party or "",
                    d.issue_date or "", d.expiry_date or "", d.tags or "", d.notes or "",
                    cur.original_name if cur else "", len(d.versions), cur.size if cur else 0,
                    d.created_at.strftime("%Y-%m-%d %H:%M"), d.parent_id or "",
                    (d.parent.doc_number or "") if d.parent else "",
                    _(RELATION_LABELS.get(d.relation_type, "")) if d.parent_id else ""] + custom)
    audit.log("export", None if scope_all else comp.id, count=len(docs))
    db.session.commit()
    name = f"archive-export-{date.today().isoformat()}.csv"
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={name}"})


def folder_path(folder, cache=None):
    if folder is None:
        return ""
    cache = cache if cache is not None else {}
    if folder.id in cache:
        return cache[folder.id]
    parts, f, guard = [], folder, 0
    while f is not None and guard < 50:
        parts.append(f.name)
        f = db.session.get(Folder, f.parent_id) if f.parent_id else None
        guard += 1
    cache[folder.id] = "/".join(reversed(parts))
    return cache[folder.id]


@bp.app_context_processor
def nav_counts():
    def alert_count():
        comp = current_company()
        if comp is None:
            return 0
        today = date.today()
        return (visible_documents_query(current_user, [comp.id])
                .filter(Document.expiry_date >= today - timedelta(days=30),
                        Document.expiry_date <= today + timedelta(days=30)).count())
    def show_rollup():
        return current_user.is_authenticated and (current_user.is_group_admin
                                                  or len(managed_company_ids(current_user)) > 1)
    return {"alert_count": alert_count, "is_admin_of": is_admin_of, "show_rollup": show_rollup}
