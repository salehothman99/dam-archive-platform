from datetime import datetime

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect,
                   render_template, request, send_file, url_for)
from flask_login import current_user, login_required

from .. import audit
from ..extensions import db
from ..links import link, live_children, resolve_parent_ref, unlink
from ..fields import apply_values, company_fields, display_rows, form_values
from ..extract import extract_version, reindex
from ..files import PREVIEWABLE, FileRejected, remove_file, save_stream, local_path
from ..i18n import gettext as _
from ..models import (ACCESS_EDIT, ACCESS_MANAGE, ACCESS_NONE, ACCESS_VIEW, Category, Document,
                      RELATION_TYPES, DocumentVersion, Folder, utcnow)
from ..security import (can, current_company, folder_access_map, get_document_or_404,
                        get_folder_or_404, is_admin_of, location_access, require_company,
                        department_subtree_ids, managed_department_ids, manages_folder)

bp = Blueprint("docs", __name__)

FILE_ERRORS = {
    "type_not_allowed": "نوع الملف غير مسموح به.",
    "content_mismatch": "محتوى الملف لا يطابق امتداده.",
    "too_large": "حجم الملف أكبر من الحد المسموح.",
    "empty": "الملف فارغ.",
}


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(s)


def clean_tags(s):
    seen, out = set(), []
    for t in (s or "").replace("،", ",").split(","):
        t = t.strip()[:40]
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return ", ".join(out[:20])


def breadcrumbs(folder):
    crumbs, f, guard = [], folder, 0
    while f is not None and guard < 50:
        crumbs.append(f)
        f = db.session.get(Folder, f.parent_id) if f.parent_id else None
        guard += 1
    return list(reversed(crumbs))


def folder_choices(company_id, level=ACCESS_EDIT):
    """Flattened tree of folders the user can reach at `level`, for <select>s."""
    amap = folder_access_map(current_user, company_id)
    folders = Folder.query.filter(Folder.id.in_(list(amap.keys()) or [-1])).order_by(Folder.name).all()
    children = {}
    for f in folders:
        children.setdefault(f.parent_id, []).append(f)
    out = []

    def walk(pid, depth):
        for f in children.get(pid, []):
            if can(level, amap[f.id]):
                out.append((f.id, ("— " * depth) + f.name))
            walk(f.id, depth + 1)
    walk(None, 0)
    return out


# ---------------------------------------------------------------- browsing
@bp.route("/browse")
@bp.route("/folders/<int:folder_id>")
@login_required
def browse(folder_id=None):
    comp = current_company()
    if comp is None:
        abort(404)
    folder = None
    if folder_id is not None:
        folder = get_folder_or_404(folder_id)
        if folder.company_id != comp.id:
            # group admin opened a link of another company: switch context
            from flask import session
            session["company_id"] = folder.company_id
            return redirect(request.url)
    cid = comp.id
    amap = folder_access_map(current_user, cid)
    access = amap.get(folder.id) if folder else location_access(current_user, cid, None)
    subfolders = (Folder.query.filter(Folder.company_id == cid, Folder.parent_id == (folder.id if folder else None),
                                      Folder.id.in_(list(amap.keys()) or [-1]))
                  .order_by(Folder.name).all())
    counts = {}
    if subfolders:
        rows = (db.session.query(Document.folder_id, db.func.count(Document.id))
                .filter(Document.folder_id.in_([f.id for f in subfolders]), Document.deleted_at.is_(None))
                .group_by(Document.folder_id).all())
        counts = dict(rows)
    docs = (Document.query.filter(Document.company_id == cid, Document.deleted_at.is_(None),
                                  Document.folder_id == (folder.id if folder else None))
            .order_by(Document.created_at.desc()).all()) if access != ACCESS_NONE else []
    # addenda / change orders are listed under their original document
    here = {d.id for d in docs}
    kids, top = {}, []
    for d in docs:
        (kids.setdefault(d.parent_id, []) if d.parent_id in here else top).append(d)
    for lst in kids.values():
        lst.sort(key=lambda c: (c.issue_date or c.created_at.date(), c.id))
    docs = top
    categories = Category.query.filter_by(company_id=cid).order_by(Category.name).all()
    from datetime import date
    return render_template("docs/browse.html", folder=folder, crumbs=breadcrumbs(folder),
                           subfolders=subfolders, docs=docs, counts=counts, kids=kids,
                           can_edit=can(ACCESS_EDIT, access),
                           can_manage=folder is not None and can(ACCESS_MANAGE, access),
                           fields=company_fields(cid),
                           is_admin=is_admin_of(current_user, cid),
                           categories=categories, today=date.today(),
                           max_file_mb=current_app.config["MAX_FILE_MB"])


@bp.route("/folders/new", methods=["POST"])
@login_required
def folder_create():
    comp = current_company()
    parent_id = request.form.get("parent_id", type=int)
    if not can(ACCESS_EDIT, location_access(current_user, comp.id, parent_id)):
        abort(403)
    name = (request.form.get("name") or "").strip()[:200]
    if not name:
        flash(_("اسم المجلد مطلوب."), "error")
    else:
        dup = Folder.query.filter_by(company_id=comp.id, parent_id=parent_id, name=name, deleted_at=None).first()
        if dup:
            flash(_("يوجد مجلد بنفس الاسم في هذا المكان."), "error")
        else:
            f = Folder(company_id=comp.id, parent_id=parent_id, name=name, created_by=current_user.id)
            if parent_id is None and request.form.get("is_department") == "1" and is_admin_of(current_user, comp.id):
                f.is_department = True
            db.session.add(f)
            db.session.flush()
            audit.log("folder_create", comp.id, "folder", f.id, name=name, department=f.is_department)
            db.session.commit()
            flash(_("تم إنشاء المجلد."), "success")
    return redirect(url_for("docs.browse", folder_id=parent_id) if parent_id else url_for("docs.browse"))


@bp.route("/folders/<int:folder_id>/rename", methods=["POST"])
@login_required
def folder_rename(folder_id):
    f = get_folder_or_404(folder_id, ACCESS_EDIT)
    name = (request.form.get("name") or "").strip()[:200]
    if name:
        old = f.name
        f.name = name
        audit.log("folder_update", f.company_id, "folder", f.id, old=old, new=name)
        db.session.commit()
        flash(_("تم تعديل اسم المجلد."), "success")
    return redirect(url_for("docs.browse", folder_id=f.id))


@bp.route("/folders/<int:folder_id>/delete", methods=["POST"])
@login_required
def folder_delete(folder_id):
    f = get_folder_or_404(folder_id, ACCESS_EDIT)
    if f.is_department and not is_admin_of(current_user, f.company_id):
        abort(403)
    if not is_admin_of(current_user, f.company_id):
        # editors may delete only folders they can fully edit (no hidden subfolders)
        amap = folder_access_map(current_user, f.company_id)
        from .main import descendant_ids
        subtree = descendant_ids(f.id, amap, f.company_id)
        all_children = Folder.query.filter(Folder.parent_id.in_(subtree), Folder.deleted_at.is_(None)).count()
        visible_children = len(subtree) - 1
        if all_children > visible_children or any(not can(ACCESS_EDIT, amap[x]) for x in subtree):
            abort(403)
    f.deleted_at = utcnow()
    f.deleted_by = current_user.id
    audit.log("folder_delete", f.company_id, "folder", f.id, name=f.name)
    db.session.commit()
    flash(_("تم نقل المجلد إلى سلة المحذوفات."), "success")
    return redirect(url_for("docs.browse", folder_id=f.parent_id) if f.parent_id else url_for("docs.browse"))


# ---------------------------------------------------------------- uploading
def _apply_meta(doc, form, partial=False):
    """Copy metadata fields from a form onto doc. Raises ValueError with a message."""
    if not partial or form.get("title"):
        title = (form.get("title") or "").strip()[:300]
        if not title:
            raise ValueError(_("عنوان المستند مطلوب."))
        doc.title = title
    for field, size in (("doc_number", 100), ("party", 200)):
        v = (form.get(field) or "").strip()[:size]
        if v or not partial:
            setattr(doc, field, v or None)
    try:
        for field in ("issue_date", "expiry_date"):
            raw = form.get(field)
            if raw or not partial:
                setattr(doc, field, parse_date(raw))
    except ValueError:
        raise ValueError(_("صيغة التاريخ غير صحيحة."))
    if doc.issue_date and doc.expiry_date and doc.expiry_date < doc.issue_date:
        raise ValueError(_("تاريخ الانتهاء يسبق تاريخ الإصدار."))
    if form.get("tags") or not partial:
        doc.tags = clean_tags(form.get("tags")) or None
    if form.get("notes") or not partial:
        doc.notes = (form.get("notes") or "").strip()[:5000] or None
    cat_id = form.get("category_id", type=int) if hasattr(form, "getlist") else None
    if cat_id or not partial:
        if cat_id:
            cat = db.session.get(Category, cat_id)
            if cat is None or cat.company_id != doc.company_id:
                raise ValueError(_("تصنيف غير صالح."))
            doc.category_id = cat.id
        else:
            doc.category_id = None
    apply_values(doc, form_values(form), partial=partial)


def add_version(doc, stream, filename, note=None):
    facts = save_stream(stream, filename, doc.company_id)
    for v in doc.versions:
        v.is_current = False
    no = max([v.version_no for v in doc.versions] or [0]) + 1
    v = DocumentVersion(document=doc, version_no=no, is_current=True, note=note,
                        uploaded_by=current_user.id if current_user.is_authenticated else None,
                        text_status="pending", **facts)
    db.session.add(v)
    db.session.flush()
    inline = current_app.config["PROCESS_INLINE"]
    extract_version(v, allow_ocr=inline)
    return v


@bp.route("/api/upload", methods=["POST"])
@login_required
def api_upload():
    comp = current_company()
    folder_id = request.form.get("folder_id", type=int)
    parent = None
    if request.form.get("parent_id", type=int):
        parent = db.session.get(Document, request.form.get("parent_id", type=int))
        if parent is None or parent.company_id != comp.id or parent.deleted_at is not None:
            return jsonify(ok=False, error=_("المستند الأصلي غير متاح.")), 404
        folder_id = parent.folder_id
    if not can(ACCESS_EDIT, location_access(current_user, comp.id, folder_id)):
        return jsonify(ok=False, error=_("لا تملك صلاحية الرفع في هذا المجلد.")), 403
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify(ok=False, error=_("لم يتم اختيار ملف.")), 400
    doc = Document(company_id=comp.id, folder_id=folder_id, created_by=current_user.id)
    form = request.form.to_dict()
    if not form.get("title"):
        base = f.filename.rsplit("/", 1)[-1]
        form["title"] = base.rsplit(".", 1)[0] if "." in base else base
    try:
        from werkzeug.datastructures import MultiDict
        _apply_meta(doc, MultiDict(form))
        if parent is not None:
            link(doc, parent, form.get("relation_type"))
        db.session.add(doc)
        db.session.flush()
        add_version(doc, f.stream, f.filename)
    except FileRejected as e:
        db.session.rollback()
        return jsonify(ok=False, error=_(FILE_ERRORS[e.code])), 400
    except ValueError as e:
        db.session.rollback()
        return jsonify(ok=False, error=str(e)), 400
    audit.log("doc_create", comp.id, "document", doc.id, title=doc.title, file=doc.current.original_name)
    if parent is not None:
        audit.log("doc_link", comp.id, "document", doc.id, title=doc.title, parent=parent.id,
                  relation=doc.relation_type)
    db.session.commit()
    dup = (DocumentVersion.query.join(Document)
           .filter(Document.company_id == comp.id, Document.deleted_at.is_(None),
                   DocumentVersion.sha256 == doc.current.sha256, Document.id != doc.id).first())
    return jsonify(ok=True, id=doc.id, url=url_for("docs.document", doc_id=doc.id),
                   duplicate_of=dup.document_id if dup else None)


# ---------------------------------------------------------------- documents
@bp.route("/documents/<int:doc_id>")
@login_required
def document(doc_id):
    doc = get_document_or_404(doc_id)
    access = location_access(current_user, doc.company_id, doc.folder_id)
    version_id = request.args.get("v", type=int)
    shown = next((v for v in doc.versions if v.id == version_id), None) or doc.current
    audit.log("doc_view", doc.company_id, "document", doc.id)
    db.session.commit()
    from datetime import date
    def visible(d):
        return can(ACCESS_VIEW, location_access(current_user, d.company_id, d.folder_id))
    parent = doc.parent if doc.parent is not None and doc.parent.deleted_at is None and visible(doc.parent) else None
    children = [c for c in live_children(doc) if visible(c)]
    return render_template("docs/document.html", doc=doc, shown=shown,
                           crumbs=breadcrumbs(doc.folder), can_edit=can(ACCESS_EDIT, access),
                           previewable=shown is not None and shown.ext in PREVIEWABLE,
                           extra_rows=display_rows(doc), today=date.today(), parent=parent,
                           children=children, fields=company_fields(doc.company_id),
                           categories=Category.query.filter_by(company_id=doc.company_id).order_by(Category.name).all())


@bp.route("/documents/<int:doc_id>/edit", methods=["GET", "POST"])
@login_required
def document_edit(doc_id):
    doc = get_document_or_404(doc_id, ACCESS_EDIT)
    categories = Category.query.filter_by(company_id=doc.company_id).order_by(Category.name).all()
    folders = folder_choices(doc.company_id)
    if request.method == "POST":
        try:
            before = {"title": doc.title, "expiry": str(doc.expiry_date or ""), "folder": doc.folder_id}
            _apply_meta(doc, request.form)
            if "parent_ref" in request.form:
                ref = request.form.get("parent_ref", "").strip()
                if not ref:
                    if doc.parent_id is not None:
                        audit.log("doc_unlink", doc.company_id, "document", doc.id, parent=doc.parent_id)
                        unlink(doc)
                else:
                    target = resolve_parent_ref(doc.company_id, ref)
                    if not can(ACCESS_EDIT, location_access(current_user, doc.company_id, target.folder_id)):
                        raise ValueError(_("لا تملك صلاحية التعديل في مجلد المستند الأصلي."))
                    if target.id != doc.parent_id:
                        audit.log("doc_link", doc.company_id, "document", doc.id, parent=target.id)
                    link(doc, target, request.form.get("relation_type"))
            if doc.parent is None:
                new_folder = request.form.get("folder_id", type=int)
                if new_folder != doc.folder_id:
                    if not can(ACCESS_EDIT, location_access(current_user, doc.company_id, new_folder)):
                        raise ValueError(_("لا تملك صلاحية النقل إلى هذا المجلد."))
                    doc.folder_id = new_folder
            for c in doc.children:  # attachments always travel with their original
                c.folder_id = doc.folder_id
                reindex(c)
            reindex(doc)
            audit.log("doc_update", doc.company_id, "document", doc.id, before=before,
                      after={"title": doc.title, "expiry": str(doc.expiry_date or ""), "folder": doc.folder_id})
            db.session.commit()
            flash(_("تم حفظ التعديلات."), "success")
            return redirect(url_for("docs.document", doc_id=doc.id))
        except ValueError as e:
            db.session.rollback()
            doc = get_document_or_404(doc_id, ACCESS_EDIT)
            flash(str(e), "error")
    return render_template("docs/edit.html", doc=doc, categories=categories, folders=folders,
                           fields=company_fields(doc.company_id), has_children=bool(live_children(doc)),
                           relations=RELATION_TYPES,
                           root_ok=can(ACCESS_EDIT, location_access(current_user, doc.company_id, None)))


@bp.route("/documents/<int:doc_id>/attachments", methods=["POST"])
@login_required
def attachment_add(doc_id):
    """Upload an addendum / change order directly under its original document."""
    parent = get_document_or_404(doc_id, ACCESS_EDIT)
    if parent.parent_id is not None:
        abort(400)
    f = request.files.get("file")
    if f is None or not f.filename:
        flash(_("لم يتم اختيار ملف."), "error")
        return redirect(url_for("docs.document", doc_id=parent.id))
    doc = Document(company_id=parent.company_id, folder_id=parent.folder_id, created_by=current_user.id)
    from werkzeug.datastructures import MultiDict
    form = MultiDict(request.form)
    if not form.get("title"):
        base = f.filename.rsplit("/", 1)[-1]
        form["title"] = base.rsplit(".", 1)[0] if "." in base else base
    try:
        _apply_meta(doc, form)
        link(doc, parent, form.get("relation_type"))
        db.session.add(doc)
        db.session.flush()
        add_version(doc, f.stream, f.filename)
    except FileRejected as e:
        db.session.rollback()
        flash(_(FILE_ERRORS[e.code]), "error")
        return redirect(url_for("docs.document", doc_id=doc_id))
    except ValueError as e:
        db.session.rollback()
        flash(str(e), "error")
        return redirect(url_for("docs.document", doc_id=doc_id))
    audit.log("doc_create", doc.company_id, "document", doc.id, title=doc.title, file=doc.current.original_name)
    audit.log("doc_link", doc.company_id, "document", doc.id, title=doc.title, parent=parent.id,
              relation=doc.relation_type)
    db.session.commit()
    flash(_("تمت إضافة «{t}» إلى «{p}».", t=doc.title, p=parent.title), "success")
    return redirect(url_for("docs.document", doc_id=parent.id))


@bp.route("/documents/<int:doc_id>/versions", methods=["POST"])
@login_required
def version_add(doc_id):
    doc = get_document_or_404(doc_id, ACCESS_EDIT)
    f = request.files.get("file")
    if f is None or not f.filename:
        flash(_("لم يتم اختيار ملف."), "error")
        return redirect(url_for("docs.document", doc_id=doc.id))
    try:
        v = add_version(doc, f.stream, f.filename, note=(request.form.get("note") or "").strip()[:300] or None)
    except FileRejected as e:
        db.session.rollback()
        flash(_(FILE_ERRORS[e.code]), "error")
        return redirect(url_for("docs.document", doc_id=doc_id))
    audit.log("version_add", doc.company_id, "document", doc.id, version=v.version_no, file=v.original_name)
    db.session.commit()
    flash(_("تم رفع الإصدار {n}.", n=v.version_no), "success")
    return redirect(url_for("docs.document", doc_id=doc.id))


@bp.route("/documents/<int:doc_id>/versions/<int:vid>/restore", methods=["POST"])
@login_required
def version_restore(doc_id, vid):
    doc = get_document_or_404(doc_id, ACCESS_EDIT)
    target = next((v for v in doc.versions if v.id == vid), None)
    if target is None:
        abort(404)
    for v in doc.versions:
        v.is_current = v.id == target.id
    reindex(doc)
    audit.log("version_restore", doc.company_id, "document", doc.id, version=target.version_no)
    db.session.commit()
    flash(_("أصبح الإصدار {n} هو الإصدار الحالي.", n=target.version_no), "success")
    return redirect(url_for("docs.document", doc_id=doc.id))


@bp.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def document_delete(doc_id):
    doc = get_document_or_404(doc_id, ACCESS_EDIT)
    doc.deleted_at = utcnow()
    doc.deleted_by = current_user.id
    for c in live_children(doc) if doc.parent_id is None else []:
        c.deleted_at, c.deleted_by = doc.deleted_at, current_user.id
    audit.log("doc_delete", doc.company_id, "document", doc.id, title=doc.title)
    db.session.commit()
    flash(_("تم نقل المستند إلى سلة المحذوفات."), "success")
    return redirect(url_for("docs.browse", folder_id=doc.folder_id) if doc.folder_id else url_for("docs.browse"))


@bp.route("/files/<int:vid>/<mode>")
@login_required
def file(vid, mode):
    if mode not in ("download", "inline"):
        abort(404)
    v = db.session.get(DocumentVersion, vid)
    if v is None:
        abort(404)
    get_document_or_404(v.document_id)
    path = local_path(v.document.company_id, v.stored_name)
    inline = mode == "inline" and v.ext in PREVIEWABLE
    if not inline:
        audit.log("doc_download", v.document.company_id, "document", v.document_id, version=v.version_no)
        db.session.commit()
    resp = send_file(path, mimetype=v.mime, as_attachment=not inline,
                     download_name=v.original_name, conditional=True, max_age=0)
    resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ---------------------------------------------------------------- trash
@bp.route("/trash")
@login_required
def trash():
    comp = current_company()
    admin = is_admin_of(current_user, comp.id)
    dq = Document.query.filter(Document.company_id == comp.id, Document.deleted_at.isnot(None))
    fq = Folder.query.filter(Folder.company_id == comp.id, Folder.deleted_at.isnot(None))
    if not admin:
        from sqlalchemy import or_
        managed = department_subtree_ids(comp.id, managed_department_ids(current_user, comp.id))
        if managed:
            dq = dq.filter(or_(Document.deleted_by == current_user.id, Document.folder_id.in_(managed)))
            fq = fq.filter(or_(Folder.deleted_by == current_user.id, Folder.parent_id.in_(managed)))
        else:
            dq = dq.filter(Document.deleted_by == current_user.id)
            fq = fq.filter(Folder.deleted_by == current_user.id)
    return render_template("docs/trash.html", docs=dq.order_by(Document.deleted_at.desc()).all(),
                           folders=fq.order_by(Folder.deleted_at.desc()).all(), is_admin=admin,
                           retention=current_app.config["TRASH_RETENTION_DAYS"])


@bp.route("/trash/document/<int:doc_id>/restore", methods=["POST"])
@login_required
def trash_restore_doc(doc_id):
    doc = get_document_or_404(doc_id, allow_deleted=True)
    if doc.deleted_at is None:
        return redirect(url_for("docs.document", doc_id=doc.id))
    target = doc.folder_id
    if not can(ACCESS_EDIT, location_access(current_user, doc.company_id, target)):
        # original folder gone or not writable: restore to the archive root
        target = None
        if not can(ACCESS_EDIT, location_access(current_user, doc.company_id, None)):
            abort(403)
    doc.folder_id = target
    for c in doc.children:  # attachments deleted together with their original come back with it
        if c.deleted_at is not None and c.deleted_at == doc.deleted_at:
            c.folder_id, c.deleted_at, c.deleted_by = target, None, None
    doc.deleted_at = None
    doc.deleted_by = None
    audit.log("doc_restore", doc.company_id, "document", doc.id, title=doc.title)
    db.session.commit()
    flash(_("تمت استعادة المستند."), "success")
    return redirect(url_for("docs.trash"))


def _get_deleted_folder(folder_id):
    f = db.session.get(Folder, folder_id)
    if f is None or f.deleted_at is None:
        abort(404)
    require_company(f.company_id)
    parent = db.session.get(Folder, f.parent_id) if f.parent_id else None
    if (not is_admin_of(current_user, f.company_id) and f.deleted_by != current_user.id
            and not (parent is not None and manages_folder(current_user, parent))):
        abort(404)
    return f


@bp.route("/trash/folder/<int:folder_id>/restore", methods=["POST"])
@login_required
def trash_restore_folder(folder_id):
    f = _get_deleted_folder(folder_id)
    parent_ok = f.parent_id is None or f.parent_id in folder_access_map(current_user, f.company_id)
    if not parent_ok:
        f.parent_id = None
    f.deleted_at = None
    f.deleted_by = None
    audit.log("folder_restore", f.company_id, "folder", f.id, name=f.name)
    db.session.commit()
    flash(_("تمت استعادة المجلد."), "success")
    return redirect(url_for("docs.trash"))


def purge_document(doc):
    if doc in db.session.deleted:
        return
    for c in list(doc.children):
        if c.deleted_at is not None:
            purge_document(c)
        else:
            unlink(c)
    for v in doc.versions:
        remove_file(doc.company_id, v.stored_name)
    db.session.delete(doc)


def purge_folder(folder):
    """Permanently remove a folder, its subfolders and all their documents."""
    ids, stack = [], [folder.id]
    while stack:
        fid = stack.pop()
        ids.append(fid)
        stack.extend(x for (x,) in Folder.query.filter_by(parent_id=fid).with_entities(Folder.id).all())
    for d in Document.query.filter(Document.folder_id.in_(ids)).all():
        purge_document(d)
    from ..models import FolderPermission
    FolderPermission.query.filter(FolderPermission.folder_id.in_(ids)).delete(synchronize_session=False)
    db.session.flush()
    for fid in reversed(ids):
        db.session.delete(db.session.get(Folder, fid))


@bp.route("/trash/document/<int:doc_id>/purge", methods=["POST"])
@login_required
def trash_purge_doc(doc_id):
    doc = get_document_or_404(doc_id, allow_deleted=True)
    if doc.deleted_at is None or not is_admin_of(current_user, doc.company_id):
        abort(403)
    audit.log("doc_purge", doc.company_id, "document", doc.id, title=doc.title)
    purge_document(doc)
    db.session.commit()
    flash(_("تم حذف المستند نهائياً."), "success")
    return redirect(url_for("docs.trash"))


@bp.route("/trash/folder/<int:folder_id>/purge", methods=["POST"])
@login_required
def trash_purge_folder(folder_id):
    f = _get_deleted_folder(folder_id)
    if not is_admin_of(current_user, f.company_id):
        abort(403)
    audit.log("folder_purge", f.company_id, "folder", f.id, name=f.name)
    purge_folder(f)
    db.session.commit()
    flash(_("تم حذف المجلد ومحتوياته نهائياً."), "success")
    return redirect(url_for("docs.trash"))


# ---------------------------------------------------------------- department activity
@bp.route("/folders/<int:folder_id>/activity")
@login_required
def department_activity(folder_id):
    from ..models import AuditLog
    from sqlalchemy import and_, or_
    f = get_folder_or_404(folder_id, ACCESS_MANAGE)
    ids = department_subtree_ids(f.company_id, [f.id])
    doc_ids = [d for (d,) in Document.query.filter(Document.folder_id.in_(ids)).with_entities(Document.id)]
    conds = [and_(AuditLog.target_type == "folder", AuditLog.target_id.in_(ids))]
    if doc_ids:
        conds.append(and_(AuditLog.target_type == "document", AuditLog.target_id.in_(doc_ids)))
    page = max(1, request.args.get("page", 1, type=int))
    q = AuditLog.query.filter(AuditLog.company_id == f.company_id, or_(*conds)).order_by(AuditLog.id.desc())
    total = q.count()
    rows = q.offset((page - 1) * 50).limit(50).all()
    return render_template("docs/activity.html", folder=f, rows=rows, total=total, page=page, per=50,
                           crumbs=breadcrumbs(f), args=_args_with(folder_id=f.id))


def _args_with(**extra):
    from werkzeug.datastructures import MultiDict
    a = MultiDict(request.args)
    for k, v in extra.items():
        a[k] = v
    return a
