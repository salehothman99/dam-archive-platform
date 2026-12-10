import csv
import io
import os
import tarfile
import zipfile

from openpyxl import Workbook

from app.extensions import db
from app.models import Company, Document, Folder, ImportJob, User
from conftest import PDF, ids, login


def _sheet(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["العنوان", "رقم المستند", "مسار المجلد", "التصنيف", "الجهة", "تاريخ الإصدار", "تاريخ الانتهاء", "الوسوم", "ملاحظات", "اسم الملف"])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def test_bulk_import_with_report(app, client):
    login(client, "adminA@t.sa")
    sheet = _sheet([
        ["عقد توريد", "C-1", "العقود/2024", "عقود", "مورد", "2024-01-01", "2026-01-01", "توريد", "", "contracts/c1.pdf"],
        ["رخصة", "L-1", "التراخيص", "تراخيص جديدة", "", "15/03/2024", "", "", "", "l1.pdf"],
        ["ملف مفقود", "X", "", "", "", "", "", "", "", "missing.pdf"],
        ["تاريخ خاطئ", "Y", "", "", "", "2024-99-99", "", "", "", ""],
        ["ملف ممنوع", "Z", "", "", "", "", "", "", "", "bad.exe"],
        ["بيانات فقط", "M-1", "أرشيف قديم", "", "", "", "", "", "", ""],
    ])
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("contracts/c1.pdf", PDF)
        zf.writestr("l1.pdf", PDF)
        zf.writestr("bad.exe", b"MZ")
    z.seek(0)
    r = client.post("/admin/import", data={"sheet": (sheet, "archive.xlsx"), "bundle": (z, "files.zip")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        job = ImportJob.query.one()
        assert (job.succeeded, job.failed) == (3, 3)
        rows = list(csv.DictReader(io.StringIO(job.report_csv)))
        reasons = {r["title"]: r["message"] for r in rows if r["status"] == "failed"}
        assert "غير موجود" in reasons["ملف مفقود"] and "تاريخ" in reasons["تاريخ خاطئ"]
        f2024 = Folder.query.filter_by(name="2024").one()
        assert db.session.get(Folder, f2024.parent_id).name == "العقود"
        d = Document.query.filter_by(title="عقد توريد").one()
        assert d.folder_id == f2024.id and d.current is not None and d.category.name == "عقود"
        assert Document.query.filter_by(title="رخصة").one().issue_date.isoformat() == "2024-03-15"
    page = client.get(f"/admin/import/{job.id}").get_data(as_text=True)
    assert "ملف مفقود" in page
    rep = client.get(f"/admin/import/{job.id}/report.csv")
    assert rep.status_code == 200 and "missing.pdf" in rep.data.decode("utf-8-sig")


def test_import_zip_slip_rejected(app, client):
    login(client, "adminA@t.sa")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../../evil.pdf", PDF)
    z.seek(0)
    r = client.post("/admin/import", data={"sheet": (_sheet([["x", "", "", "", "", "", "", "", "", "evil.pdf"]]), "a.xlsx"),
                                           "bundle": (z, "f.zip")}, content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        assert ImportJob.query.count() == 0


def test_import_template_download(client):
    login(client, "adminA@t.sa")
    r = client.get("/admin/import/template.xlsx")
    assert r.status_code == 200 and r.data[:2] == b"PK"


def test_editor_cannot_admin(client):
    login(client, "editorA@t.sa")
    for p in ("/admin/users", "/admin/import", "/admin/audit", "/admin/categories", "/admin/companies", "/admin/backups"):
        assert client.get(p).status_code == 403, p


def test_company_admin_user_management_scoped(app, client):
    login(client, "adminA@t.sa")
    r = client.post("/admin/users/new", data={"name": "جديد", "email": "new@t.sa", "role": "editor",
                                              "password": "Password123", "active": "1"})
    assert r.status_code == 302
    # cannot create a group admin
    assert client.post("/admin/users/new", data={"name": "x", "email": "x@t.sa", "role": "group_admin",
                                                 "password": "Password123", "active": "1"}).status_code == 403
    with app.app_context():
        u = User.query.filter_by(email="new@t.sa").one()
        assert u.company_id == Company.query.filter_by(code="A").one().id and u.must_change_password
        other = User.query.filter_by(email="editorB@t.sa").one().id
    assert client.get(f"/admin/users/{other}").status_code == 404


def test_group_admin_companies_and_switch(app, client):
    login(client, "group@t.sa")
    client.post("/admin/companies", data={"code": "c", "name_ar": "شركة ج", "alert_days": "60, 15,abc", "active": "1"})
    with app.app_context():
        c = Company.query.filter_by(code="C").one()
        assert c.alert_days == "60,15"
        cid = c.id
    client.post(f"/switch/{cid}")
    assert "شركة ج" in client.get("/").get_data(as_text=True)


def test_backup_contains_db_and_files(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    from conftest import upload
    upload(client, f["العقود"])
    client.post("/logout")
    login(client, "group@t.sa")
    r = client.post("/admin/backups")
    assert r.status_code == 302
    from app.backup import list_backups
    with app.app_context():
        items = list_backups()
        assert len(items) == 1
        path = os.path.join(app.config["BACKUP_DIR"], items[0]["name"])
    with tarfile.open(path) as t:
        names = t.getnames()
    assert "database.sqlite" in names and any(n.startswith("storage/") and len(n.split("/")) == 4 for n in names)
    assert client.get(f"/admin/backups/{items[0]['name']}").status_code == 200
    assert client.get("/admin/backups/..%2Fetc%2Fpasswd").status_code == 404


def test_audit_log_page_and_csv(client):
    login(client, "adminA@t.sa")
    assert client.get("/admin/audit").status_code == 200
    r = client.get("/admin/audit.csv")
    assert r.status_code == 200 and "login" in r.data.decode("utf-8-sig")


def test_dashboard_pages_render(client):
    login(client, "group@t.sa")
    for p in ("/", "/group", "/browse", "/alerts", "/trash", "/search?q=x", "/admin/users", "/admin/categories"):
        assert client.get(p).status_code == 200, p
    client.post("/lang/en")
    html = client.get("/").get_data(as_text=True)
    assert 'dir="ltr"' in html and "Total documents" in html
