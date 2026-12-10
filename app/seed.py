"""Demo data: a three-company group with users, folders and generated documents."""
import io
import os
import random
from datetime import date, datetime, timedelta

import click
from flask import current_app
from PIL import Image, ImageDraw, ImageFont

from .extensions import db
from .extract import extract_version, reindex
from .files import save_stream
from .models import (ACCESS_MANAGE, ACCESS_NONE, ACCESS_VIEW, Category, Company, CustomField, Document, DocumentVersion,
                     Folder, FolderPermission, Setting, User)

DEMO_PASSWORD = "Demo@12345"
FONT = os.path.join(os.path.dirname(__file__), "static", "fonts", "NotoSansArabic-Regular.ttf")
FONT_B = os.path.join(os.path.dirname(__file__), "static", "fonts", "NotoSansArabic-Bold.ttf")

COMPANIES = [
    ("RASF-INV", "شركة رصف للإستثمار", "Rasf Investment Co."),
    ("SHATBA", "شركة شاطبة للمقاولات", "Shatba Contracting Co."),
    ("MAAQED", "شركة معاقد للمقاولات", "Maaqed Contracting Co."),
    ("RASF-BLD", "شركة رصف البناء", "Rasf Building Co."),
    ("ONWAN", "شركة عنوان الضيافة", "Onwan Hospitality Co."),
    ("MANAZEL", "شركة المنازل الاولى", "First Homes Co."),
    ("ARABAT", "شركة العربات الفاخرة", "Luxury Vehicles Co."),
    ("HANEETH", "شركة حنيذ ومرخ", "Haneeth & Markh Co."),
    ("ZAN", "شركة زان للنجارة", "Zan Carpentry Co."),
    ("MOHAMI", "شركة المحامي الاول", "First Lawyer Co."),
]
TREE = {
    "العقود": ["عقود العملاء", "عقود الموردين", "عقود الإيجار"],
    "التراخيص والشهادات": ["السجل التجاري", "تراخيص البلدية", "شهادات الجودة"],
    "الموارد البشرية": ["ملفات الموظفين", "الإقامات"],
    "المالية": ["الفواتير", "التقارير المالية"],
    "الشؤون القانونية": ["القضايا", "الوكالات"],
}
CITIES = ["الرياض", "جدة", "الدمام", "مكة المكرمة", "المدينة المنورة"]
DEPARTMENTS = {"الموارد البشرية", "المالية"}  # closed by default: members only
CATS = [("عقود", True), ("تراخيص", True), ("شهادات", True), ("فواتير", False),
        ("تقارير", False), ("مراسلات", False), ("هويات وإقامات", True)]
PARTIES = ["وزارة التجارة", "أمانة منطقة الرياض", "الهيئة السعودية للمواصفات", "شركة المصاعد الحديثة",
           "مؤسسة النخبة للتوريدات", "البنك الأهلي", "هيئة الزكاة والضريبة والجمارك", "المؤسسة العامة للتأمينات الاجتماعية",
           "شركة الاتصالات السعودية", "مكتب الصالح للمحاماة"]
DOCS = [
    ("عقود العملاء", "عقود", "عقد تنفيذ مشروع مبنى إداري", "عقد,مشروع,تنفيذ", 365),
    ("عقود العملاء", "عقود", "عقد صيانة شاملة للمرافق", "صيانة,سنوي", 120),
    ("عقود الموردين", "عقود", "اتفاقية توريد مواد البناء", "توريد,مواد", 45),
    ("عقود الموردين", "عقود", "عقد صيانة المصاعد", "صيانة,مصاعد", 20),
    ("عقود الإيجار", "عقود", "عقد إيجار المستودع الرئيسي", "إيجار,مستودع", 75),
    ("عقود الإيجار", "عقود", "عقد إيجار مكاتب الإدارة", "إيجار,مكاتب", -10),
    ("السجل التجاري", "تراخيص", "السجل التجاري للشركة", "سجل تجاري", 200),
    ("تراخيص البلدية", "تراخيص", "رخصة البلدية للمقر الرئيسي", "بلدية,رخصة", 25),
    ("تراخيص البلدية", "تراخيص", "رخصة الدفاع المدني", "سلامة,دفاع مدني", 5),
    ("شهادات الجودة", "شهادات", "شهادة الأيزو 9001", "جودة,أيزو", 150),
    ("شهادات الجودة", "شهادات", "شهادة الزكاة والدخل", "زكاة,ضريبة", 60),
    ("شهادات الجودة", "شهادات", "شهادة التأمينات الاجتماعية", "تأمينات", -3),
    ("ملفات الموظفين", "مراسلات", "خطاب تعيين مدير المشاريع", "تعيين,موظفين", None),
    ("الإقامات", "هويات وإقامات", "إقامة مهندس الموقع", "إقامة", 35),
    ("الإقامات", "هويات وإقامات", "إقامة المحاسب", "إقامة", 280),
    ("الفواتير", "فواتير", "فاتورة توريد حديد التسليح", "فاتورة,حديد", None),
    ("الفواتير", "فواتير", "فاتورة خدمات الاتصالات", "فاتورة,اتصالات", None),
    ("التقارير المالية", "تقارير", "القوائم المالية المدققة", "قوائم مالية,تدقيق", None),
    ("التقارير المالية", "تقارير", "تقرير الميزانية الربعي", "ميزانية", None),
    ("القضايا", "مراسلات", "مذكرة دفاع في قضية عمالية", "قضية,عمالية", None),
    ("الوكالات", "مراسلات", "وكالة شرعية للمدير العام", "وكالة", 400),
]


def _render_page(title, lines, scanned=False):
    W, H = 1240, 1754
    im = Image.new("RGB", (W, H), (255, 255, 255) if not scanned else (246, 244, 238))
    d = ImageDraw.Draw(im)
    fb = ImageFont.truetype(FONT_B, 54)
    f = ImageFont.truetype(FONT, 36)
    d.rectangle([60, 60, W - 60, 200], outline=(30, 60, 120), width=4)
    d.text((W - 100, 130), title, font=fb, fill=(20, 40, 90), anchor="rm", direction="rtl")
    y = 300
    for ln in lines:
        d.text((W - 100, y), ln, font=f, fill=(25, 25, 25), anchor="rm", direction="rtl")
        y += 70
    if scanned:
        im = im.rotate(0.6, fillcolor=(246, 244, 238)).convert("L")
    return im


def make_file(kind, title, lines):
    im = _render_page(title, lines, scanned=True)
    buf = io.BytesIO()
    if kind == "pdf":
        im.convert("RGB").save(buf, "PDF", resolution=150)
        name = title + ".pdf"
    else:
        im.convert("RGB").save(buf, "JPEG", quality=80)
        name = title + ".jpg"
    buf.seek(0)
    return buf, name


def add_attachments(parent, comp, user, number, rnd):
    from .links import link
    items = [("addendum", "ملحق رقم 1 — تمديد مدة العقد", "A1", 120),
             ("change_order", "أمر تغيير رقم 1 — زيادة الكميات", "CO1", 200)]
    for rel, title, suffix, days in items:
        issue = (parent.issue_date or date.today()) + timedelta(days=days)
        child = Document(company_id=comp.id, category_id=parent.category_id, title=title,
                         doc_number=f"{number}-{suffix}", party=parent.party, issue_date=issue,
                         created_by=user.id, extra=dict(parent.extra or {}))
        link(child, parent, rel)
        child.created_at = child.updated_at = parent.created_at + timedelta(days=days % 60 + 1)
        db.session.add(child)
        db.session.flush()
        lines = [f"رقم المستند: {child.doc_number}", f"المستند الأصلي: {number}", f"الجهة: {parent.party}",
                 f"تاريخ الإصدار: {issue.isoformat()}", title]
        buf, fn = make_file("pdf", title, lines)
        v = DocumentVersion(document=child, version_no=1, is_current=True, uploaded_by=user.id,
                            text_status="pending", **save_stream(buf, fn, comp.id))
        db.session.add(v)
        db.session.flush()
        extract_version(v, allow_ocr=current_app.config["PROCESS_INLINE"])


def seed(force=False):
    if Company.query.count() and not force:
        click.echo("data already exists; use --force to add demo data anyway")
        return
    rnd = random.Random(42)
    Setting.set("group_name", "مجموعة دام القابضة")
    Setting.set("group_name_en", "Dam Holding Group")

    def mkuser(email, name, role, company=None, alerts=False):
        u = User.query.filter_by(email=email).first() or User(email=email)
        u.name, u.role, u.company_id, u.active, u.receive_alerts = name, role, company.id if company else None, True, alerts
        u.set_password(DEMO_PASSWORD)
        db.session.add(u)
        db.session.flush()
        return u

    mkuser("admin@demo.sa", "مدير المجموعة", "group_admin", alerts=True)
    today = date.today()
    for ci, (code, ar, en) in enumerate(COMPANIES):
        comp = Company.query.filter_by(code=code).first() or Company(code=code, name_ar=ar, name_en=en)
        db.session.add(comp)
        db.session.flush()
        n = ci + 1
        mkuser(f"manager{n}@demo.sa", f"مدير {ar.replace('شركة ', '')}", "company_admin", comp, alerts=True)
        editor = mkuser(f"editor{n}@demo.sa", f"محرر الأرشيف {n}", "editor", comp)
        viewer = mkuser(f"viewer{n}@demo.sa", f"موظف مشاهد {n}", "viewer", comp)
        cats = {}
        for name, exp in CATS:
            c = Category(company_id=comp.id, name=name, has_expiry=exp)
            db.session.add(c)
            db.session.flush()
            cats[name] = c
        f_value = CustomField(company_id=comp.id, label="قيمة العقد (ريال)", field_type="number",
                              category_id=cats["عقود"].id, sort_order=1)
        f_city = CustomField(company_id=comp.id, label="المدينة", field_type="select", sort_order=2,
                             options="\n".join(CITIES))
        db.session.add_all([f_value, f_city])
        db.session.flush()
        folders = {}
        for top, subs in TREE.items():
            t = Folder(company_id=comp.id, name=top, is_department=top in DEPARTMENTS)
            db.session.add(t)
            db.session.flush()
            folders[top] = t
            for s in subs:
                f = Folder(company_id=comp.id, parent_id=t.id, name=s)
                db.session.add(f)
                db.session.flush()
                folders[s] = f
        # HR and Finance are closed departments: the editor views HR and manages Finance,
        # the viewer only sees Finance
        db.session.add(FolderPermission(folder_id=folders["الموارد البشرية"].id, user_id=viewer.id, access=ACCESS_NONE))
        db.session.add(FolderPermission(folder_id=folders["الموارد البشرية"].id, user_id=editor.id, access=ACCESS_VIEW))
        db.session.add(FolderPermission(folder_id=folders["المالية"].id, user_id=editor.id, access=ACCESS_MANAGE))
        db.session.add(FolderPermission(folder_id=folders["المالية"].id, user_id=viewer.id, access=ACCESS_VIEW))
        for di, (fname, cat, title, tags, exp_days) in enumerate(DOCS):
            if (di + ci) % 7 == 6:
                continue  # vary the companies a bit
            issue = today - timedelta(days=rnd.randint(30, 700))
            expiry = today + timedelta(days=exp_days + rnd.randint(-2, 2)) if exp_days is not None else None
            number = f"{code.split('-')[0][:4]}-{issue.year}-{100 + di * 7 + ci:04d}"
            party = PARTIES[(di + ci * 3) % len(PARTIES)]
            doc = Document(company_id=comp.id, folder_id=folders[fname].id, category_id=cats[cat].id,
                           title=title, doc_number=number, party=party, issue_date=issue, expiry_date=expiry,
                           tags=tags.replace(",", ", "), created_by=editor.id,
                           notes="مستند تجريبي ضمن بيانات العرض." if di % 4 == 0 else None)
            doc.extra = {str(f_city.id): CITIES[(di + ci) % len(CITIES)]}
            if cat == "عقود":
                doc.extra[str(f_value.id)] = str(rnd.randint(2, 90) * 5000)
            created = today - timedelta(days=rnd.randint(0, 330))
            doc.created_at = doc.updated_at = datetime(created.year, created.month, created.day, 10, 0)
            db.session.add(doc)
            db.session.flush()
            lines = [f"رقم المستند: {number}", f"الجهة: {party}", f"تاريخ الإصدار: {issue.isoformat()}",
                     f"تاريخ الانتهاء: {expiry.isoformat() if expiry else 'غير محدد'}", ar,
                     "هذا مستند تجريبي لغرض عرض منصة الأرشفة الإلكترونية."]
            buf, fn = make_file("jpg" if di % 5 == 3 else "pdf", title, lines)
            facts = save_stream(buf, fn, comp.id)
            v = DocumentVersion(document=doc, version_no=1, is_current=True, uploaded_by=editor.id,
                                text_status="pending", **facts)
            db.session.add(v)
            db.session.flush()
            extract_version(v, allow_ocr=current_app.config["PROCESS_INLINE"])
            if di in (1, 3):  # a renewed contract with two versions
                for old in doc.versions:
                    old.is_current = False
                buf, fn = make_file("pdf", title + " - مجدد", lines[:4] + ["نسخة محدثة بعد التجديد"])
                facts = save_stream(buf, fn, comp.id)
                v2 = DocumentVersion(document=doc, version_no=2, is_current=True, uploaded_by=editor.id,
                                     text_status="pending", note="تجديد العقد", **facts)
                db.session.add(v2)
                db.session.flush()
                extract_version(v2, allow_ocr=current_app.config["PROCESS_INLINE"])
            reindex(doc)
            if di == 1:  # the renewed contract also has an addendum and a change order filed under it
                add_attachments(doc, comp, editor, number, rnd)
        db.session.commit()
    click.echo(f"demo data loaded. users: admin@demo.sa, manager1..{len(COMPANIES)}@demo.sa, editor1..{len(COMPANIES)}@demo.sa, "
               f"viewer1..{len(COMPANIES)}@demo.sa — password: {DEMO_PASSWORD}")
