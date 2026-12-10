"""Bulk import of an existing archive from an Excel/CSV index plus a folder of files."""
import csv
import io
import os
import zipfile
from datetime import date, datetime

from openpyxl import Workbook, load_workbook

from . import audit
from .extensions import db
from .arabic import normalize
from .extract import extract_version, reindex
from .fields import apply_values, company_fields
from .links import link, resolve_parent_ref
from .files import FileRejected, save_stream
from .models import Category, Document, DocumentVersion, Folder, ImportJob

COLUMNS = ["title", "doc_number", "folder_path", "category", "party", "issue_date",
           "expiry_date", "tags", "notes", "file_name", "parent_doc_number", "relation"]
HEADERS_AR = ["العنوان", "رقم المستند", "مسار المجلد", "التصنيف", "الجهة", "تاريخ الإصدار",
              "تاريخ الانتهاء", "الوسوم", "ملاحظات", "اسم الملف", "رقم المستند الأصلي", "نوع الارتباط"]
RELATION_NAMES = {"ملحق": "addendum", "addendum": "addendum", "أمر تغيير": "change_order",
                  "امر تغيير": "change_order", "change_order": "change_order", "change order": "change_order",
                  "مستند تابع": "related", "related": "related"}
ALIASES = {
    "title": ["title", "العنوان", "عنوان المستند", "اسم المستند", "الموضوع"],
    "doc_number": ["doc_number", "رقم المستند", "الرقم", "رقم", "number", "ref"],
    "folder_path": ["folder_path", "مسار المجلد", "المجلد", "folder", "path"],
    "category": ["category", "التصنيف", "النوع", "type"],
    "party": ["party", "الجهة", "الطرف", "issuer"],
    "issue_date": ["issue_date", "تاريخ الإصدار", "تاريخ الاصدار", "التاريخ", "date"],
    "expiry_date": ["expiry_date", "تاريخ الانتهاء", "الانتهاء", "expiry"],
    "tags": ["tags", "الوسوم", "كلمات مفتاحية"],
    "notes": ["notes", "ملاحظات", "الملاحظات"],
    "file_name": ["file_name", "اسم الملف", "الملف", "file", "filename"],
    "parent_doc_number": ["parent_doc_number", "رقم المستند الأصلي", "المستند الأصلي", "رقم العقد الأصلي",
                          "العقد الأصلي", "parent"],
    "relation": ["relation", "نوع الارتباط", "الارتباط", "relation_type"],
}
MAX_ROWS = 50000
MAX_ZIP_BYTES = 20 * 1024 ** 3


class ImportError_(Exception):
    pass


def safe_join(root, rel):
    rel = rel.replace("\\", "/").lstrip("/")
    path = os.path.normpath(os.path.join(root, rel))
    if not path.startswith(os.path.normpath(root) + os.sep):
        raise ImportError_("مسار ملف غير آمن داخل الأرشيف: " + rel)
    return path


def extract_zip(zpath, dest):
    try:
        with zipfile.ZipFile(zpath) as z:
            total = sum(i.file_size for i in z.infolist())
            if total > MAX_ZIP_BYTES:
                raise ImportError_("حجم الملف المضغوط بعد فك الضغط كبير جداً.")
            for info in z.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if not (info.flag_bits & 0x800):
                    # legacy zips from Windows often store Arabic names in cp437/cp1256
                    try:
                        name = name.encode("cp437").decode("cp1256")
                    except (UnicodeEncodeError, UnicodeDecodeError):
                        pass
                target = safe_join(dest, name)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as out:
                    while chunk := src.read(1024 * 1024):
                        out.write(chunk)
    except zipfile.BadZipFile:
        raise ImportError_("الملف المضغوط تالف أو ليس بصيغة ZIP.")


def _norm_header(h):
    return str(h or "").strip().lower().replace("‏", "")


def read_rows(path):
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in ("xlsx", "xlsm"):
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        rows = [list(r) for r in it]
        wb.close()
    elif ext == "csv":
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "cp1256"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ImportError_("تعذر قراءة ترميز ملف CSV.")
        reader = list(csv.reader(io.StringIO(text)))
        header, rows = (reader[0], reader[1:]) if reader else (None, [])
    else:
        raise ImportError_("صيغة ملف الفهرس يجب أن تكون xlsx أو csv.")
    if not header:
        raise ImportError_("ملف الفهرس فارغ.")
    mapping = {}
    hnorm = [_norm_header(h) for h in header]
    for key, names in ALIASES.items():
        for i, h in enumerate(hnorm):
            if h in [n.lower() for n in names]:
                mapping[key] = i
                break
    if "title" not in mapping and "file_name" not in mapping:
        raise ImportError_("لم يتم العثور على عمود العنوان أو اسم الملف. استخدم القالب.")
    known = set(mapping.values())
    extra_cols = {i: str(h).strip() for i, h in enumerate(header) if i not in known and str(h or "").strip()}
    out = []
    for r in rows[:MAX_ROWS]:
        if not any(c not in (None, "") for c in r):
            continue
        row = {k: (r[i] if i < len(r) else None) for k, i in mapping.items()}
        row["_extra"] = {h: r[i] for i, h in extra_cols.items() if i < len(r) and r[i] not in (None, "")}
        out.append(row)
    return out


def _to_date(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError("تاريخ غير صالح: " + s)


def _s(v, n):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()[:n]


def _ensure_folder(company_id, path, cache, user):
    path = "/".join(p.strip() for p in path.replace("\\", "/").split("/") if p.strip())
    if not path:
        return None
    if path in cache:
        return cache[path]
    parent_id = None
    built = []
    for part in path.split("/"):
        built.append(part[:200])
        key = "/".join(built)
        if key in cache:
            parent_id = cache[key]
            continue
        f = Folder.query.filter_by(company_id=company_id, parent_id=parent_id,
                                   name=part[:200], deleted_at=None).first()
        if f is None:
            f = Folder(company_id=company_id, parent_id=parent_id, name=part[:200],
                       created_by=user.id if user else None)
            db.session.add(f)
            db.session.flush()
        cache[key] = f.id
        parent_id = f.id
    return parent_id


def _index_files(files_dir):
    idx = {}
    if not files_dir or not os.path.isdir(files_dir):
        return idx
    for root, _d, names in os.walk(files_dir):
        for n in names:
            full = os.path.join(root, n)
            rel = os.path.relpath(full, files_dir).replace(os.sep, "/")
            idx.setdefault(rel.lower(), full)
            idx.setdefault(n.lower(), full)
    return idx


def run_import(company, sheet_path, files_dir, user, source_name=None, process_ocr=False):
    rows = read_rows(sheet_path)
    files = _index_files(files_dir)
    folder_cache, cat_cache = {}, {c.name: c.id for c in Category.query.filter_by(company_id=company.id)}
    field_by_label = {normalize(f.label): f for f in company_fields(company.id)}
    report = io.StringIO()
    w = csv.writer(report)
    w.writerow(["row", "status", "title", "file_name", "message", "document_id"])
    ok = bad = 0
    for i, r in enumerate(rows, start=2):
        title = _s(r.get("title"), 300)
        fname = _s(r.get("file_name"), 500)
        if not title and fname:
            title = os.path.basename(fname).rsplit(".", 1)[0]
        sp = db.session.begin_nested()
        try:
            if not title:
                raise ValueError("العنوان مفقود")
            issue, expiry = _to_date(r.get("issue_date")), _to_date(r.get("expiry_date"))
            folder_id = _ensure_folder(company.id, _s(r.get("folder_path"), 1000), folder_cache, user)
            cat_name = _s(r.get("category"), 150)
            cat_id = None
            if cat_name:
                if cat_name not in cat_cache:
                    c = Category(company_id=company.id, name=cat_name)
                    db.session.add(c)
                    db.session.flush()
                    cat_cache[cat_name] = c.id
                cat_id = cat_cache[cat_name]
            doc = Document(company_id=company.id, folder_id=folder_id, category_id=cat_id, title=title,
                           doc_number=_s(r.get("doc_number"), 100) or None,
                           party=_s(r.get("party"), 200) or None, issue_date=issue, expiry_date=expiry,
                           tags=_s(r.get("tags"), 500).replace("،", ",") or None,
                           notes=_s(r.get("notes"), 5000) or None,
                           created_by=user.id if user else None)
            values = {}
            for h, v in (r.get("_extra") or {}).items():
                f = field_by_label.get(normalize(h))
                if f is not None:
                    values[f.id] = v
            if values:
                apply_values(doc, values, enforce_required=False)
            parent_ref = _s(r.get("parent_doc_number"), 100)
            if parent_ref:
                db.session.flush()  # rows earlier in the same sheet are findable
                rel = RELATION_NAMES.get(_s(r.get("relation"), 30).lower(), "addendum")
                link(doc, resolve_parent_ref(company.id, parent_ref), rel)
            db.session.add(doc)
            db.session.flush()
            if fname:
                key = fname.replace("\\", "/").lstrip("/").lower()
                src = files.get(key) or files.get(os.path.basename(key))
                if src is None:
                    raise ValueError("الملف غير موجود في المجلد المرفق: " + fname)
                with open(src, "rb") as fh:
                    facts = save_stream(fh, os.path.basename(src), company.id)
                v = DocumentVersion(document=doc, version_no=1, is_current=True,
                                    uploaded_by=user.id if user else None, text_status="pending",
                                    note="import", **facts)
                db.session.add(v)
                db.session.flush()
                extract_version(v, allow_ocr=process_ocr)
            else:
                reindex(doc)
            sp.commit()
            ok += 1
            w.writerow([i, "success", title, fname, "", doc.id])
        except FileRejected as e:
            sp.rollback()
            bad += 1
            msg = {"type_not_allowed": "نوع الملف غير مسموح", "content_mismatch": "محتوى الملف لا يطابق امتداده",
                   "too_large": "الملف أكبر من الحد المسموح", "empty": "الملف فارغ"}[e.code]
            w.writerow([i, "failed", title, fname, msg, ""])
        except (ValueError, ImportError_) as e:
            sp.rollback()
            bad += 1
            w.writerow([i, "failed", title, fname, str(e), ""])
        if i % 200 == 0:
            db.session.commit()
    job = ImportJob(company_id=company.id, user_id=user.id if user else None, source_name=source_name,
                    total=ok + bad, succeeded=ok, failed=bad, report_csv=report.getvalue())
    db.session.add(job)
    db.session.flush()
    audit.log("import", company.id, "import", job.id, user=user, succeeded=ok, failed=bad)
    db.session.commit()
    return job


def build_template(fields=()):
    wb = Workbook()
    ws = wb.active
    ws.title = "archive"
    ws.sheet_view.rightToLeft = True
    ws.append(HEADERS_AR + [f.label for f in fields])
    ws.append(["عقد صيانة المصاعد", "C-2024-017", "العقود/الصيانة", "عقود", "شركة المصاعد الحديثة",
               "2024-01-15", "2025-01-14", "صيانة, مبنى رئيسي", "يجدد سنوياً", "contracts/elevator-2024.pdf", "", ""])
    ws.append(["ملحق تمديد عقد المصاعد", "C-2024-017-A1", "", "عقود", "شركة المصاعد الحديثة",
               "2025-01-10", "2026-01-14", "", "", "contracts/elevator-addendum1.pdf", "C-2024-017", "ملحق"])
    for col, wdt in zip("ABCDEFGHIJKL", (32, 16, 24, 14, 24, 14, 14, 22, 24, 30, 18, 14)):
        ws.column_dimensions[col].width = wdt
    help_ws = wb.create_sheet("تعليمات")
    help_ws.sheet_view.rightToLeft = True
    for line in [
        "كل صف = مستند واحد. العمود الوحيد الإلزامي: العنوان أو اسم الملف.",
        "مسار المجلد: استخدم / للفصل بين المجلدات المتداخلة، مثل: العقود/2024. تُنشأ المجلدات تلقائياً.",
        "التواريخ بصيغة YYYY-MM-DD أو DD/MM/YYYY.",
        "الوسوم مفصولة بفواصل.",
        "اسم الملف: المسار النسبي داخل المجلد المرفوع أو ملف ZIP (أو اسم الملف فقط).",
        "التصنيفات غير الموجودة تُنشأ تلقائياً.",
        "الملاحق وأوامر التغيير: اكتب رقم المستند الأصلي ونوع الارتباط (ملحق / أمر تغيير / مستند تابع)، فيُحفظ مع عقده في مجلده.",
        "الحقول الإضافية للشركة: أي عمود يطابق اسمه اسم حقل إضافي تُحفظ قيمته فيه.",
    ]:
        help_ws.append([line])
    help_ws.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
