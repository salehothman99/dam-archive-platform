import csv
import io
import os
import tempfile
from datetime import datetime, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, redirect,
                   render_template, request, send_file, url_for)
from flask_login import current_user, login_required

from .. import audit
from ..extensions import db
from ..i18n import ACTION_LABELS, gettext as _
from ..models import (ACCESS_EDIT, ACCESS_MANAGE, ACCESS_NONE, ACCESS_VIEW, ROLE_COMPANY_ADMIN,
                      ROLE_EDITOR, ROLE_GROUP_ADMIN, ROLE_VIEWER, AuditLog, Category, CustomField,
                      Company, Document, Folder, FolderPermission, ImportJob, Setting,
                      User)
from ..security import (can, current_company, folder_access_map, get_folder_or_404, is_admin_of,
                        managed_company_ids, top_folder)
from .auth import password_problem

bp = Blueprint("admin", __name__, url_prefix="/admin")


def require_admin(company_id=None):
    if not current_user.is_authenticated:
        abort(401)
    if current_user.is_group_admin:
        return
    if not current_user.is_company_admin:
        abort(403)
    if company_id is not None and not is_admin_of(current_user, company_id):
        abort(404)


def require_group_admin():
    if not current_user.is_authenticated or not current_user.is_group_admin:
        abort(403)


# ---------------------------------------------------------------- companies
@bp.route("/companies", methods=["GET", "POST"])
@login_required
def companies():
    require_group_admin()
    if request.method == "POST":
        cid = request.form.get("id", type=int)
        comp = db.session.get(Company, cid) if cid else Company()
        if comp is None:
            abort(404)
        code = (request.form.get("code") or "").strip().upper()[:20]
        name_ar = (request.form.get("name_ar") or "").strip()[:200]
        if not code or not name_ar:
            flash(_("رمز الشركة واسمها بالعربية مطلوبان."), "error")
            return redirect(url_for("admin.companies"))
        clash = Company.query.filter(Company.code == code, Company.id != (comp.id or 0)).first()
        if clash:
            flash(_("رمز الشركة مستخدم مسبقاً."), "error")
            return redirect(url_for("admin.companies"))
        comp.code = code
        comp.name_ar = name_ar
        comp.name_en = (request.form.get("name_en") or "").strip()[:200]
        comp.alert_days = ",".join(str(x) for x in Company(alert_days=request.form.get("alert_days") or "90,30,7").thresholds())
        comp.active = request.form.get("active") == "1"
        parent_id = request.form.get("parent_id", type=int)
        if parent_id:
            parent = db.session.get(Company, parent_id)
            if (parent is None or parent_id == cid or parent.parent_id is not None
                    or (cid and Company.query.filter_by(parent_id=cid).count())):
                flash(_("لا يمكن ربط الشركة بهذه الشركة الأم. التبعية مستوى واحد فقط: الشركة الأم لا تكون تابعة، والشركة التي لها تابعات لا تكون تابعة."), "error")
                return redirect(url_for("admin.companies"))
        comp.parent_id = parent_id or None
        if not cid:
            db.session.add(comp)
        db.session.flush()
        audit.log("company_update" if cid else "company_create", comp.id, "company", comp.id, code=code)
        db.session.commit()
        flash(_("تم حفظ بيانات الشركة."), "success")
        return redirect(url_for("admin.companies"))
    all_comps = Company.query.order_by(Company.id).all()
    comps = []
    for c in all_comps:
        if c.parent_id is None:
            comps.append(c)
            comps.extend(x for x in all_comps if x.parent_id == c.id)
    comps.extend(c for c in all_comps if c not in comps)
    counts = dict(db.session.query(User.company_id, db.func.count(User.id)).group_by(User.company_id).all())
    dcounts = dict(db.session.query(Document.company_id, db.func.count(Document.id))
                   .filter(Document.deleted_at.is_(None)).group_by(Document.company_id).all())
    parents = [c for c in all_comps if c.parent_id is None]
    return render_template("admin/companies.html", comps=comps, counts=counts, dcounts=dcounts, parents=parents,
                           group_name=Setting.get("group_name"), group_name_en=Setting.get("group_name_en"))


@bp.route("/settings", methods=["POST"])
@login_required
def settings():
    require_group_admin()
    Setting.set("group_name", (request.form.get("group_name") or "").strip()[:200])
    Setting.set("group_name_en", (request.form.get("group_name_en") or "").strip()[:200])
    audit.log("settings", None)
    db.session.commit()
    flash(_("تم حفظ الإعدادات."), "success")
    return redirect(url_for("admin.companies"))


# ---------------------------------------------------------------- users
def _assignable_roles():
    if current_user.is_group_admin:
        return [ROLE_GROUP_ADMIN, ROLE_COMPANY_ADMIN, ROLE_EDITOR, ROLE_VIEWER]
    return [ROLE_COMPANY_ADMIN, ROLE_EDITOR, ROLE_VIEWER]


@bp.route("/users")
@login_required
def users():
    require_admin()
    comp = current_company()
    q = User.query
    show_all = current_user.is_group_admin and request.args.get("all") == "1"
    if not show_all:
        if current_user.is_group_admin:
            q = q.filter((User.company_id == comp.id) | (User.role == ROLE_GROUP_ADMIN))
        else:
            q = q.filter(User.company_id == comp.id)
    return render_template("admin/users.html", users=q.order_by(User.company_id, User.name).all(),
                           show_all=show_all)


@bp.route("/users/new", methods=["GET", "POST"])
@bp.route("/users/<int:uid>", methods=["GET", "POST"])
@login_required
def user_edit(uid=None):
    require_admin()
    user = db.session.get(User, uid) if uid else None
    if uid and user is None:
        abort(404)
    if user is not None and not current_user.is_group_admin:
        if user.company_id not in managed_company_ids(current_user) or user.role == ROLE_GROUP_ADMIN:
            abort(404)
    from ..security import accessible_companies
    comps = accessible_companies(current_user)
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()[:255]
        name = (request.form.get("name") or "").strip()[:200]
        role = request.form.get("role")
        company_id = request.form.get("company_id", type=int)
        if not current_user.is_group_admin and company_id not in managed_company_ids(current_user):
            company_id = current_company().id
        if role not in _assignable_roles():
            abort(403)
        if role == ROLE_GROUP_ADMIN:
            company_id = None
        elif company_id not in [c.id for c in comps]:
            flash(_("اختر الشركة."), "error")
            return redirect(request.url)
        if not email or "@" not in email or not name:
            flash(_("الاسم والبريد الإلكتروني مطلوبان."), "error")
            return redirect(request.url)
        clash = User.query.filter(db.func.lower(User.email) == email, User.id != (uid or 0)).first()
        if clash:
            flash(_("البريد الإلكتروني مستخدم لحساب آخر."), "error")
            return redirect(request.url)
        pw = request.form.get("password") or ""
        if user is None:
            if password_problem(pw):
                flash(password_problem(pw), "error")
                return redirect(request.url)
            user = User(must_change_password=True)
            user.set_password(pw)
            db.session.add(user)
        elif pw:
            if password_problem(pw):
                flash(password_problem(pw), "error")
                return redirect(request.url)
            user.set_password(pw)
            user.must_change_password = True
            audit.log("password_reset", user.company_id, "user", user.id)
        if user.id == current_user.id and (role != current_user.role or request.form.get("active") != "1"):
            flash(_("لا يمكنك تغيير دورك أو تعطيل حسابك بنفسك."), "error")
            return redirect(request.url)
        user.email, user.name, user.role, user.company_id = email, name, role, company_id
        user.active = request.form.get("active") == "1"
        user.receive_alerts = request.form.get("receive_alerts") == "1"
        user.language = request.form.get("language") if request.form.get("language") in ("ar", "en") else "ar"
        db.session.flush()
        audit.log("user_update" if uid else "user_create", company_id, "user", user.id, email=email, role=role)
        db.session.commit()
        flash(_("تم حفظ المستخدم."), "success")
        return redirect(url_for("admin.users"))
    return render_template("admin/user_edit.html", user=user, comps=comps, roles=_assignable_roles())


@bp.route("/users/<int:uid>/unlock", methods=["POST"])
@login_required
def user_unlock(uid):
    require_admin()
    user = db.session.get(User, uid)
    if user is None or (not current_user.is_group_admin and user.company_id not in managed_company_ids(current_user)):
        abort(404)
    user.locked_until = None
    user.failed_attempts = 0
    audit.log("user_unlock", user.company_id, "user", user.id)
    db.session.commit()
    flash(_("تم فك قفل الحساب."), "success")
    return redirect(url_for("admin.users"))


# ---------------------------------------------------------------- custom fields
def _field_usage(company_id):
    used = {}
    rows = (db.session.query(Document.extra)
            .filter(Document.company_id == company_id, Document.extra.isnot(None)).all())
    for (extra,) in rows:
        for k, v in (extra or {}).items():
            if v:
                used[k] = used.get(k, 0) + 1
    return used


@bp.route("/fields", methods=["GET", "POST"])
@login_required
def fields():
    from ..fields import company_fields
    from ..models import FIELD_TYPES
    comp = current_company()
    require_admin(comp.id)
    usage = _field_usage(comp.id)
    if request.method == "POST":
        action = request.form.get("action")
        fid = request.form.get("id", type=int)
        f = db.session.get(CustomField, fid) if fid else None
        if fid and (f is None or f.company_id != comp.id):
            abort(404)
        if action == "delete" and f:
            from ..extract import reindex
            key = str(f.id)
            for d in Document.query.filter(Document.company_id == comp.id, Document.extra.isnot(None)):
                if key in (d.extra or {}):
                    extra = dict(d.extra)
                    extra.pop(key)
                    d.extra = extra or None
                    reindex(d)
            audit.log("field_delete", comp.id, "field", f.id, name=f.label)
            db.session.delete(f)
        elif action == "toggle" and f:
            f.active = not f.active
            audit.log("field_update", comp.id, "field", f.id, name=f.label, active=f.active)
        else:
            label = (request.form.get("label") or "").strip()[:150]
            ftype = request.form.get("field_type") or "text"
            if not label:
                flash(_("اسم الحقل مطلوب."), "error")
                return redirect(url_for("admin.fields"))
            if ftype not in FIELD_TYPES:
                abort(400)
            if CustomField.query.filter(CustomField.company_id == comp.id, CustomField.label == label,
                                        CustomField.id != (fid or 0)).first():
                flash(_("يوجد حقل بالاسم نفسه."), "error")
                return redirect(url_for("admin.fields"))
            options = "\n".join(o.strip()[:150] for o in (request.form.get("options") or "").splitlines()
                                if o.strip())[:5000]
            if ftype == "select" and not options:
                flash(_("أضف خياراً واحداً على الأقل للقائمة."), "error")
                return redirect(url_for("admin.fields"))
            cat_id = request.form.get("category_id", type=int)
            if cat_id:
                cat = db.session.get(Category, cat_id)
                if cat is None or cat.company_id != comp.id:
                    abort(400)
            if f is None:
                f = CustomField(company_id=comp.id, active=True)
                db.session.add(f)
            elif f.field_type != ftype and usage.get(str(f.id)):
                flash(_("لا يمكن تغيير نوع حقل مستخدم في مستندات."), "error")
                return redirect(url_for("admin.fields"))
            f.label = label
            f.field_type = ftype
            f.options = options or None
            f.required = request.form.get("required") == "1"
            f.category_id = cat_id or None
            f.sort_order = request.form.get("sort_order", type=int) or 0
            db.session.flush()
            audit.log("field_update" if fid else "field_create", comp.id, "field", f.id, name=label)
        db.session.commit()
        flash(_("تم الحفظ."), "success")
        return redirect(url_for("admin.fields"))
    cats = Category.query.filter_by(company_id=comp.id).order_by(Category.name).all()
    return render_template("admin/fields.html", fields=company_fields(comp.id, active_only=False),
                           cats=cats, usage=usage, types=FIELD_TYPES)


# ---------------------------------------------------------------- categories
@bp.route("/categories", methods=["GET", "POST"])
@login_required
def categories():
    comp = current_company()
    require_admin(comp.id)
    if request.method == "POST":
        action = request.form.get("action")
        cid = request.form.get("id", type=int)
        cat = db.session.get(Category, cid) if cid else None
        if cat is not None and cat.company_id != comp.id:
            abort(404)
        if action == "delete" and cat:
            Document.query.filter_by(category_id=cat.id).update({"category_id": None})
            audit.log("category_delete", comp.id, "category", cat.id, name=cat.name)
            db.session.delete(cat)
        else:
            name = (request.form.get("name") or "").strip()[:150]
            if not name:
                flash(_("اسم التصنيف مطلوب."), "error")
                return redirect(url_for("admin.categories"))
            if Category.query.filter(Category.company_id == comp.id, Category.name == name,
                                     Category.id != (cid or 0)).first():
                flash(_("التصنيف موجود مسبقاً."), "error")
                return redirect(url_for("admin.categories"))
            if cat is None:
                cat = Category(company_id=comp.id)
                db.session.add(cat)
            cat.name = name
            cat.has_expiry = request.form.get("has_expiry") == "1"
            db.session.flush()
            audit.log("category_update" if cid else "category_create", comp.id, "category", cat.id, name=name)
        db.session.commit()
        flash(_("تم الحفظ."), "success")
        return redirect(url_for("admin.categories"))
    cats = Category.query.filter_by(company_id=comp.id).order_by(Category.name).all()
    counts = dict(db.session.query(Document.category_id, db.func.count(Document.id))
                  .filter(Document.company_id == comp.id, Document.deleted_at.is_(None))
                  .group_by(Document.category_id).all())
    return render_template("admin/categories.html", cats=cats, counts=counts)


# ---------------------------------------------------------------- folder permissions
@bp.route("/folders/<int:folder_id>/permissions", methods=["GET", "POST"])
@login_required
def folder_permissions(folder_id):
    f = get_folder_or_404(folder_id, ACCESS_MANAGE)
    admin = is_admin_of(current_user, f.company_id)
    top = top_folder(f)
    in_department = bool(top and top.is_department)
    users = (User.query.filter(User.company_id == f.company_id,
                               User.role.in_([ROLE_EDITOR, ROLE_VIEWER]), User.id != current_user.id)
             .order_by(User.name).all())
    perms = {p.user_id: p for p in FolderPermission.query.filter_by(folder_id=f.id).all()}
    allowed = [ACCESS_NONE, ACCESS_VIEW, ACCESS_EDIT] + ([ACCESS_MANAGE] if admin and in_department else [])
    if request.method == "POST":
        changes = {}
        if admin and f.parent_id is None:
            want = request.form.get("is_department") == "1"
            if want != f.is_department:
                f.is_department = want
                changes["is_department"] = want
                if not want:
                    FolderPermission.query.filter_by(folder_id=f.id, access=ACCESS_MANAGE).update({"access": ACCESS_EDIT})
                    db.session.flush()
                    perms = {p.user_id: p for p in FolderPermission.query.filter_by(folder_id=f.id).all()}
        for u in users:
            val = request.form.get(f"u{u.id}", "inherit")
            p = perms.get(u.id)
            if not admin and ((p and p.access == ACCESS_MANAGE) or val == ACCESS_MANAGE):
                continue  # only company admins appoint or remove department managers
            if val == "inherit":
                if p:
                    db.session.delete(p)
                    changes[u.email] = "inherit"
            elif val in allowed:
                if p is None:
                    db.session.add(FolderPermission(folder_id=f.id, user_id=u.id, access=val))
                    changes[u.email] = val
                elif p.access != val:
                    p.access = val
                    changes[u.email] = val
        if changes:
            audit.log("perm_change", f.company_id, "folder", f.id, folder=f.name, changes=changes)
        db.session.commit()
        flash(_("تم حفظ الصلاحيات."), "success")
        return redirect(url_for("admin.folder_permissions", folder_id=f.id))
    from .docs import breadcrumbs
    return render_template("admin/permissions.html", folder=f, users=users, perms=perms,
                           crumbs=breadcrumbs(f), admin=admin, allowed=allowed,
                           in_department=in_department, is_top=f.parent_id is None)


# ---------------------------------------------------------------- audit log
def _audit_query():
    comp = current_company()
    require_admin(comp.id)
    q = AuditLog.query
    if request.args.get("scope") == "all":
        if not current_user.is_group_admin:
            q = q.filter(AuditLog.company_id.in_(managed_company_ids(current_user)))
    else:
        q = q.filter(AuditLog.company_id == comp.id)
    if (a := request.args.get("action")):
        q = q.filter(AuditLog.action == a)
    if (u := (request.args.get("user") or "").strip()):
        q = q.filter(AuditLog.user_label.ilike(f"%{u}%"))
    for key, op in (("from", "ge"), ("to", "le")):
        raw = request.args.get(key)
        if raw:
            try:
                d = datetime.strptime(raw, "%Y-%m-%d")
            except ValueError:
                continue
            q = q.filter(AuditLog.created_at >= d) if op == "ge" else q.filter(AuditLog.created_at < d + timedelta(days=1))
    return q.order_by(AuditLog.id.desc())


@bp.route("/audit")
@login_required
def audit_log():
    q = _audit_query()
    page = max(1, request.args.get("page", 1, type=int))
    total = q.count()
    rows = q.offset((page - 1) * 50).limit(50).all()
    return render_template("admin/audit.html", rows=rows, total=total, page=page, per=50,
                           actions=sorted(ACTION_LABELS.keys()), args=request.args)


@bp.route("/audit.csv")
@login_required
def audit_csv():
    rows = _audit_query().limit(200000).all()
    buf = io.StringIO()
    buf.write("﻿")
    w = csv.writer(buf)
    w.writerow(["time_utc", "company", "user", "action", "target_type", "target_id", "details", "ip"])
    for r in rows:
        w.writerow([r.created_at.strftime("%Y-%m-%d %H:%M:%S"), r.company.code if r.company else "",
                    r.user_label or "", r.action, r.target_type or "", r.target_id or "", r.details or "", r.ip or ""])
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=audit-log.csv"})


# ---------------------------------------------------------------- import
@bp.route("/import", methods=["GET", "POST"])
@login_required
def import_page():
    comp = current_company()
    require_admin(comp.id)
    from ..importer import ImportError_, run_import
    if request.method == "POST":
        sheet = request.files.get("sheet")
        bundle = request.files.get("bundle")
        folder_files = [f for f in request.files.getlist("folder") if f and f.filename]
        if sheet is None or not sheet.filename:
            flash(_("اختر ملف Excel أو CSV."), "error")
            return redirect(url_for("admin.import_page"))
        with tempfile.TemporaryDirectory() as tmp:
            sheet_path = os.path.join(tmp, "sheet." + sheet.filename.rsplit(".", 1)[-1].lower()[:5])
            sheet.save(sheet_path)
            files_dir = os.path.join(tmp, "files")
            os.makedirs(files_dir)
            try:
                if bundle and bundle.filename:
                    from ..importer import extract_zip
                    zpath = os.path.join(tmp, "bundle.zip")
                    bundle.save(zpath)
                    extract_zip(zpath, files_dir)
                for f in folder_files:
                    from ..importer import safe_join
                    rel = f.filename.replace("\\", "/").split("/", 1)[-1] if "/" in f.filename else f.filename
                    dest = safe_join(files_dir, rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    f.save(dest)
                job = run_import(comp, sheet_path, files_dir, current_user, source_name=sheet.filename)
            except ImportError_ as e:
                flash(str(e), "error")
                return redirect(url_for("admin.import_page"))
        flash(_("اكتمل الاستيراد: نجح {ok} وفشل {bad}.", ok=job.succeeded, bad=job.failed),
              "success" if job.failed == 0 else "warning")
        return redirect(url_for("admin.import_report", job_id=job.id))
    jobs = ImportJob.query.filter_by(company_id=comp.id).order_by(ImportJob.id.desc()).limit(20).all()
    return render_template("admin/import.html", jobs=jobs)


@bp.route("/import/<int:job_id>")
@login_required
def import_report(job_id):
    job = db.session.get(ImportJob, job_id)
    if job is None:
        abort(404)
    require_admin(job.company_id)
    rows = list(csv.DictReader(io.StringIO(job.report_csv or "")))
    return render_template("admin/import_report.html", job=job, rows=rows)


@bp.route("/import/<int:job_id>/report.csv")
@login_required
def import_report_csv(job_id):
    job = db.session.get(ImportJob, job_id)
    if job is None:
        abort(404)
    require_admin(job.company_id)
    return Response("﻿" + (job.report_csv or ""), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=import-report-{job.id}.csv"})


@bp.route("/import/template.xlsx")
@login_required
def import_template():
    comp = current_company()
    require_admin(comp.id)
    from ..fields import company_fields
    from ..importer import build_template
    buf = build_template(company_fields(comp.id))
    return send_file(buf, as_attachment=True, download_name="archive-import-template.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---------------------------------------------------------------- backups
@bp.route("/backups", methods=["GET", "POST"])
@login_required
def backups():
    require_group_admin()
    from ..backup import create_backup, list_backups
    if request.method == "POST":
        try:
            name = create_backup()
            audit.log("backup", None, file=name)
            db.session.commit()
            flash(_("تم إنشاء النسخة الاحتياطية {n}.", n=name), "success")
        except Exception as e:  # noqa: BLE001
            current_app.logger.exception("backup failed")
            flash(_("فشل إنشاء النسخة الاحتياطية: {e}", e=str(e)[:200]), "error")
        return redirect(url_for("admin.backups"))
    return render_template("admin/backups.html", items=list_backups())


@bp.route("/backups/<name>")
@login_required
def backup_download(name):
    require_group_admin()
    from ..backup import backup_path
    path = backup_path(name)
    if path is None:
        abort(404)
    return send_file(path, as_attachment=True, download_name=name)
