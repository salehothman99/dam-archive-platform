"""Authorization helpers: company isolation and folder-level permissions."""
from functools import wraps

from flask import abort, g, session
from flask_login import current_user

from .extensions import db
from .models import (ACCESS_EDIT, ACCESS_MANAGE, ACCESS_NONE, ACCESS_VIEW, Company,
                     Document, Folder, FolderPermission, ROLE_EDITOR)

_RANK = {ACCESS_NONE: 0, ACCESS_VIEW: 1, ACCESS_EDIT: 2, ACCESS_MANAGE: 3}


def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not current_user.is_authenticated:
                abort(401)
            if current_user.role not in roles:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def managed_company_ids(user):
    """Companies a user administers: all for group admins; own + subsidiaries for company admins."""
    cache = g.setdefault("_managed_cache", {}) if _has_g() else {}
    if user.id in cache:
        return cache[user.id]
    if user.is_group_admin:
        ids = {c.id for c in Company.query.with_entities(Company.id)}
    elif user.is_company_admin and user.company_id:
        ids = {user.company_id} | {c.id for c in Company.query.filter_by(parent_id=user.company_id)
                                   .with_entities(Company.id)}
    else:
        ids = set()
    cache[user.id] = ids
    return ids


def _has_g():
    from flask import has_app_context
    return has_app_context()


def is_admin_of(user, company_id):
    return company_id in managed_company_ids(user)


def accessible_companies(user):
    q = Company.query.order_by(Company.id)
    if user.is_group_admin:
        return q.all()
    ids = managed_company_ids(user) or {user.company_id}
    comps = [c for c in q.filter(Company.id.in_(ids)).all() if c.active or c.id == user.company_id]
    # own company first, then its subsidiaries
    return sorted(comps, key=lambda c: (c.id != user.company_id, c.id))


def current_company():
    """The company the user is currently working in (group admins can switch)."""
    if "company" in g:
        return g.company
    comp = None
    if current_user.is_authenticated:
        if current_user.is_group_admin:
            cid = session.get("company_id")
            comp = db.session.get(Company, cid) if cid else None
            if comp is None:
                comp = Company.query.order_by(Company.id).first()
        else:
            cid = session.get("company_id")
            comp = current_user.company
            if cid and cid != current_user.company_id and cid in managed_company_ids(current_user):
                comp = db.session.get(Company, cid) or comp
    g.company = comp
    return comp


def require_company(company_id):
    """Abort with 404 when the user may not touch this company at all."""
    if current_user.is_group_admin:
        return
    if current_user.company_id != company_id and company_id not in managed_company_ids(current_user):
        abort(404)


def folder_access_map(user, company_id):
    """Return {folder_id: access} for every live folder of the company.

    Folders under a deleted ancestor are omitted. Admins get manage everywhere;
    editors/viewers get their role default unless an explicit permission on the
    folder or its nearest ancestor overrides it ("none" hides the subtree).
    Department folders are closed: without an explicit permission the default is none.
    """
    cache = g.setdefault("_access_cache", {})
    key = (user.id, company_id)
    if key in cache:
        return cache[key]
    folders = Folder.query.filter_by(company_id=company_id).with_entities(
        Folder.id, Folder.parent_id, Folder.deleted_at, Folder.is_department).all()
    by_id = {f.id: f for f in folders}
    admin = is_admin_of(user, company_id)
    if not admin and user.company_id != company_id:
        cache[key] = {}
        return {}
    default = ACCESS_MANAGE if admin else (ACCESS_EDIT if user.role == ROLE_EDITOR else ACCESS_VIEW)
    perms = {}
    if not admin:
        perms = {p.folder_id: p.access for p in FolderPermission.query.filter_by(user_id=user.id)
                 .join(Folder, Folder.id == FolderPermission.folder_id)
                 .filter(Folder.company_id == company_id).all()}
    result = {}

    def resolve(fid, seen=()):
        if fid in result:
            return result[fid]
        f = by_id.get(fid)
        if f is None or f.deleted_at is not None or fid in seen:
            return None
        if f.parent_id is not None:
            parent = resolve(f.parent_id, seen + (fid,))
            if parent is None:
                return None
        else:
            parent = ACCESS_NONE if (f.is_department and not admin) else default
        acc = perms.get(fid, parent)
        if not admin and acc == ACCESS_MANAGE and f.parent_id is None and not f.is_department:
            acc = ACCESS_EDIT  # "manage" only makes sense inside a department
        result[fid] = acc
        return acc

    for fid in by_id:
        resolve(fid)
    visible = {fid: acc for fid, acc in result.items() if acc != ACCESS_NONE}
    # Children of a hidden folder stay hidden unless explicitly re-granted;
    # but they must not be reachable without the parent, so drop orphans.
    final = {}
    for fid, acc in visible.items():
        p = by_id[fid].parent_id
        ok = True
        while p is not None:
            if p not in visible:
                ok = False
                break
            p = by_id[p].parent_id
        if ok:
            final[fid] = acc
    cache[key] = final
    return final


def root_access(user, company_id):
    if is_admin_of(user, company_id):
        return ACCESS_MANAGE
    if user.company_id != company_id:
        return ACCESS_NONE
    return ACCESS_EDIT if user.role == ROLE_EDITOR else ACCESS_VIEW


def folder_access(user, folder):
    if folder is None:
        return ACCESS_NONE
    return folder_access_map(user, folder.company_id).get(folder.id, ACCESS_NONE)


def location_access(user, company_id, folder_id):
    if folder_id is None:
        return root_access(user, company_id)
    return folder_access_map(user, company_id).get(folder_id, ACCESS_NONE)


def can(level, have):
    return _RANK.get(have, 0) >= _RANK[level]


def get_folder_or_404(folder_id, level=ACCESS_VIEW):
    f = db.session.get(Folder, folder_id)
    if f is None:
        abort(404)
    require_company(f.company_id)
    acc = folder_access(current_user, f)
    if acc == ACCESS_NONE:
        abort(404)
    if not can(level, acc):
        abort(403)
    return f


def get_document_or_404(doc_id, level=ACCESS_VIEW, allow_deleted=False):
    d = db.session.get(Document, doc_id)
    if d is None or (d.deleted_at is not None and not allow_deleted):
        abort(404)
    require_company(d.company_id)
    if d.deleted_at is not None:
        if (not is_admin_of(current_user, d.company_id) and d.deleted_by != current_user.id
                and not (d.folder is not None and manages_folder(current_user, d.folder))):
            abort(404)
        return d
    acc = location_access(current_user, d.company_id, d.folder_id)
    if acc == ACCESS_NONE:
        abort(404)
    if not can(level, acc):
        abort(403)
    return d


def department_of(folder):
    """The top-level department folder containing `folder`, or None."""
    f, guard = folder, 0
    while f is not None and f.parent_id is not None and guard < 60:
        f = db.session.get(Folder, f.parent_id)
        guard += 1
    return f if f is not None and f.is_department else None


def managed_department_ids(user, company_id):
    """Department folders where the user holds 'manage' (admins: all departments)."""
    amap = folder_access_map(user, company_id)
    deps = Folder.query.filter(Folder.company_id == company_id, Folder.parent_id.is_(None),
                               Folder.is_department.is_(True), Folder.deleted_at.is_(None)).all()
    return [d.id for d in deps if amap.get(d.id) == ACCESS_MANAGE]


def top_folder(folder):
    f, guard = folder, 0
    while f is not None and f.parent_id is not None and guard < 60:
        f = db.session.get(Folder, f.parent_id)
        guard += 1
    return f


def manages_folder(user, folder):
    """True when the user administers the company or manages the department holding `folder`."""
    if folder is None:
        return False
    if is_admin_of(user, folder.company_id):
        return True
    top = top_folder(folder)
    return bool(top and top.is_department and top.id in managed_department_ids(user, folder.company_id))


def department_subtree_ids(company_id, dept_ids):
    """All folder ids (live or deleted) under the given department folders."""
    rows = Folder.query.filter_by(company_id=company_id).with_entities(Folder.id, Folder.parent_id).all()
    children = {}
    for fid, pid in rows:
        children.setdefault(pid, []).append(fid)
    out, stack = set(), list(dept_ids)
    while stack:
        f = stack.pop()
        if f not in out:
            out.add(f)
            stack.extend(children.get(f, []))
    return out


def visible_documents_query(user, company_ids):
    """Live documents across the given companies that the user may view."""
    from sqlalchemy import false, or_
    conds = []
    for cid in company_ids:
        amap = folder_access_map(user, cid)
        parts = []
        if amap:
            parts.append(Document.folder_id.in_(list(amap.keys())))
        if root_access(user, cid) != ACCESS_NONE:
            parts.append(Document.folder_id.is_(None))
        if parts:
            conds.append((Document.company_id == cid) & or_(*parts))
    q = Document.query.filter(Document.deleted_at.is_(None))
    return q.filter(or_(*conds)) if conds else q.filter(false())
