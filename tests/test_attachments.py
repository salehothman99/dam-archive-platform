import csv
import io

from openpyxl import Workbook

from app.extensions import db
from app.models import Document, FolderPermission, ImportJob, User
from conftest import PDF, ids, login, upload


def _contract(client, f, **kw):
    return upload(client, f["العقود"], "عقد.pdf", title="عقد توريد الإسمنت", doc_number="C-100", **kw).json["id"]


def _attach(client, parent, title, rel="addendum", **kw):
    data = {"title": title, "relation_type": rel, "file": (io.BytesIO(PDF), "a.pdf"), **kw}
    return client.post(f"/documents/{parent}/attachments", data=data, content_type="multipart/form-data")


def test_add_addendum_from_document_page(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    c = _contract(client, f)
    r = _attach(client, c, "ملحق رقم 1 تمديد المدة", doc_number="C-100-A1", issue_date="2025-03-01")
    assert r.status_code == 302
    _attach(client, c, "أمر تغيير كميات", rel="change_order")
    with app.app_context():
        kids = Document.query.filter_by(parent_id=c).all()
        assert {k.relation_type for k in kids} == {"addendum", "change_order"}
        assert all(k.folder_id == f["العقود"] for k in kids)
        a1 = next(k for k in kids if k.doc_number == "C-100-A1")
        assert str(a1.issue_date) == "2025-03-01"
        a1_id = a1.id
    page = client.get(f"/documents/{c}").get_data(as_text=True)
    assert "الملاحق وأوامر التغيير" in page and "ملحق رقم 1 تمديد المدة" in page and "أمر تغيير كميات" in page
    child = client.get(f"/documents/{a1_id}").get_data(as_text=True)
    assert "عقد توريد الإسمنت" in child and f"/documents/{c}" in child
    # nested under the contract in the folder listing (one row block, contract first)
    html = client.get(f"/folders/{f['العقود']}").get_data(as_text=True)
    assert html.index("عقد توريد الإسمنت") < html.index("child-row") < html.index("ملحق رقم 1")
    # searching the contract number finds the contract and its attachments
    assert "عدد النتائج: 3" in client.get("/search", query_string={"q": "C-100"}).get_data(as_text=True)
    # cannot attach to an attachment
    assert _attach(client, a1_id, "x").status_code == 400


def test_upload_api_with_parent_and_edit_link(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    c = _contract(client, f)
    # parent_id forces the parent's folder, whatever folder was sent
    r = upload(client, f["مجلد ب"] if "مجلد ب" in f else None, "co.pdf", title="أمر تغيير 2",
               parent_id=c, relation_type="change_order")
    assert r.status_code == 200
    with app.app_context():
        assert db.session.get(Document, r.json["id"]).folder_id == f["العقود"]
    # link an existing document by the contract number, from another folder
    loose = upload(client, None, "old.pdf", title="ملحق قديم").json["id"]
    r = client.post(f"/documents/{loose}/edit", data={"title": "ملحق قديم", "parent_ref": "C-100",
                                                      "relation_type": "addendum"})
    assert r.status_code == 302
    with app.app_context():
        d = db.session.get(Document, loose)
        assert d.parent_id == c and d.folder_id == f["العقود"]
    # a document with attachments cannot become an attachment; unknown refs are rejected
    other = upload(client, f["العقود"], "o.pdf", title="عقد آخر", doc_number="C-200").json["id"]
    client.post(f"/documents/{c}/edit", data={"title": "عقد توريد الإسمنت", "folder_id": f["العقود"]})
    r = client.post(f"/documents/{other}/edit", data={"title": "عقد آخر", "folder_id": f["العقود"], "parent_ref": "#99999"})
    assert "لم يُعثر" in r.get_data(as_text=True)
    # unlink by clearing the field
    client.post(f"/documents/{loose}/edit", data={"title": "ملحق قديم", "parent_ref": "", "folder_id": f["العقود"]})
    with app.app_context():
        assert db.session.get(Document, loose).parent_id is None


def test_move_delete_restore_purge_together(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    c = _contract(client, f)
    _attach(client, c, "ملحق 1")
    with app.app_context():
        kid = Document.query.filter_by(parent_id=c).one().id
    # moving the contract moves its addendum
    client.post(f"/documents/{c}/edit", data={"title": "عقد توريد الإسمنت", "folder_id": f["سري"]})
    with app.app_context():
        assert db.session.get(Document, kid).folder_id == f["سري"]
    # an attachment can't be moved away from its contract
    client.post(f"/documents/{kid}/edit", data={"title": "ملحق 1", "parent_ref": f"#{c}", "folder_id": f["العقود"]})
    with app.app_context():
        assert db.session.get(Document, kid).folder_id == f["سري"]
    # delete / restore together
    client.post(f"/documents/{c}/delete")
    with app.app_context():
        assert db.session.get(Document, kid).deleted_at is not None
    client.post(f"/trash/document/{c}/restore")
    with app.app_context():
        assert db.session.get(Document, kid).deleted_at is None
    # purge removes both
    client.post(f"/documents/{c}/delete")
    assert client.post(f"/trash/document/{c}/purge").status_code == 302
    with app.app_context():
        assert db.session.get(Document, c) is None and db.session.get(Document, kid) is None


def test_permissions_follow_the_contract_folder(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    c = upload(client, f["سري"], "hr.pdf", title="عقد موظف", doc_number="HR-1").json["id"]
    _attach(client, c, "ملحق راتب")
    with app.app_context():
        kid = Document.query.filter_by(parent_id=c).one().id
    client.post("/logout")
    # viewer has no access to HR: neither the contract nor its addendum
    login(client, "viewerA@t.sa")
    assert client.get(f"/documents/{kid}").status_code == 404
    assert "عدد النتائج: 0" in client.get("/search", query_string={"q": "HR-1"}).get_data(as_text=True)
    client.post("/logout")
    # editor only views HR: can't add addenda there, and can't link its own document into it
    with app.app_context():
        ed = User.query.filter_by(email="editorA@t.sa").one().id
        db.session.add(FolderPermission(folder_id=f["الموارد البشرية"], user_id=ed, access="view"))
        db.session.commit()
    login(client, "editorA@t.sa")
    assert client.get(f"/documents/{kid}").status_code == 200
    assert _attach(client, c, "x").status_code == 403
    mine = upload(client, f["العقود"], "m.pdf", title="مستندي").json["id"]
    r = client.post(f"/documents/{mine}/edit", data={"title": "مستندي", "parent_ref": "HR-1", "folder_id": f["العقود"]})
    assert "لا تملك صلاحية" in r.get_data(as_text=True)
    assert upload(client, None, "z.pdf", parent_id=c).status_code == 403
    client.post("/logout")
    # other companies can't reference it
    login(client, "editorB@t.sa")
    assert upload(client, None, "z.pdf", parent_id=c).status_code == 404


def test_export_and_import_links(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    c = _contract(client, f)
    _attach(client, c, "ملحق 1", rel="change_order")
    rows = list(csv.DictReader(io.StringIO(client.get("/export.csv").get_data(as_text=True).lstrip("﻿"))))
    kid = next(r for r in rows if r["title"] == "ملحق 1")
    assert kid["parent_id"] == str(c) and kid["parent_doc_number"] == "C-100" and kid["relation"] == "أمر تغيير"
    wb = Workbook()
    ws = wb.active
    ws.append(["العنوان", "رقم المستند", "مسار المجلد", "رقم المستند الأصلي", "نوع الارتباط"])
    ws.append(["عقد إيجار", "L-7", "الإيجارات", "", ""])
    ws.append(["ملحق إيجار", "L-7-A", "مجلد آخر", "L-7", "ملحق"])
    ws.append(["أمر تغيير للعقد القديم", "", "", "C-100", "أمر تغيير"])
    ws.append(["يتيم", "", "", "NOPE", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    client.post("/admin/import", data={"sheet": (buf, "s.xlsx")}, content_type="multipart/form-data")
    with app.app_context():
        job = ImportJob.query.one()
        assert (job.succeeded, job.failed) == (3, 1)
        lease = Document.query.filter_by(doc_number="L-7").one()
        add = Document.query.filter_by(doc_number="L-7-A").one()
        assert add.parent_id == lease.id and add.folder_id == lease.folder_id and add.relation_type == "addendum"
        co = Document.query.filter_by(title="أمر تغيير للعقد القديم").one()
        assert co.parent_id == c and co.relation_type == "change_order"
