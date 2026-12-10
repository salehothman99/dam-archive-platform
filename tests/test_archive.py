import io

from app.extensions import db
from app.models import AuditLog, Document, DocumentVersion, Folder
from conftest import PDF, PNG, ids, login, upload


def test_upload_view_download(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    r = upload(client, f["العقود"], "عقد الإيجار.pdf", expiry_date="2030-01-01", tags="إيجار، مستودع")
    assert r.status_code == 200 and r.json["ok"]
    doc_id = r.json["id"]
    page = client.get(f"/documents/{doc_id}")
    assert page.status_code == 200 and "عقد الإيجار" in page.get_data(as_text=True)
    with app.app_context():
        d = db.session.get(Document, doc_id)
        assert d.tags == "إيجار, مستودع"
        vid = d.current.id
    r = client.get(f"/files/{vid}/download")
    assert r.status_code == 200 and r.data == PDF
    assert "attachment" in r.headers["Content-Disposition"]
    r = client.get(f"/files/{vid}/inline")
    assert r.status_code == 200 and "attachment" not in r.headers.get("Content-Disposition", "")


def test_file_whitelist_and_signature(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    assert upload(client, f["العقود"], "x.exe", b"MZ....").status_code == 400
    assert upload(client, f["العقود"], "x.svg", b"<svg onload=alert(1)>").status_code == 400
    assert upload(client, f["العقود"], "fake.pdf", b"<html>not a pdf").status_code == 400
    assert upload(client, f["العقود"], "evil.txt", b"<script>alert(1)</script>").status_code == 400
    assert upload(client, f["العقود"], "empty.pdf", b"").status_code == 400
    assert upload(client, f["العقود"], "ok.png", PNG).status_code == 200


def test_viewer_cannot_upload_or_edit(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    doc_id = upload(client, f["العقود"]).json["id"]
    client.post("/logout")
    login(client, "viewerA@t.sa")
    assert upload(client, f["العقود"]).status_code == 403
    assert client.get(f"/documents/{doc_id}").status_code == 200
    assert client.post(f"/documents/{doc_id}/delete").status_code == 403
    assert client.get(f"/documents/{doc_id}/edit").status_code == 403


def test_company_isolation(app, client):
    f, c = ids(app)
    login(client, "editorA@t.sa")
    doc_id = upload(client, f["العقود"], "سري للغاية.pdf").json["id"]
    with app.app_context():
        vid = db.session.get(Document, doc_id).current.id
    client.post("/logout")
    login(client, "editorB@t.sa")
    assert client.get(f"/documents/{doc_id}").status_code == 404
    assert client.get(f"/files/{vid}/download").status_code == 404
    assert client.get(f"/folders/{f['العقود']}").status_code == 404
    r = client.get("/search?q=سري")
    assert "سري للغاية" not in r.get_data(as_text=True)
    # cannot upload into another company's folder (folder id is scoped to own company)
    assert upload(client, f["العقود"]).status_code == 403
    assert client.post(f"/switch/{c['A']}").status_code == 403
    assert client.get("/admin/users").status_code == 403


def test_folder_permission_none_hides_subtree(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    hr_doc = upload(client, f["سري"], "راتب.pdf").json["id"]
    client.post("/logout")
    login(client, "viewerA@t.sa")
    assert client.get(f"/folders/{f['الموارد البشرية']}").status_code == 404
    assert client.get(f"/folders/{f['سري']}").status_code == 404
    assert client.get(f"/documents/{hr_doc}").status_code == 404
    assert "عدد النتائج: 0" in client.get("/search?q=راتب").get_data(as_text=True)
    assert "الموارد البشرية" not in client.get("/browse").get_data(as_text=True)
    client.post("/logout")
    login(client, "editorA@t.sa")
    assert client.get(f"/documents/{hr_doc}").status_code == 200


def test_folder_permission_grant_edit_to_viewer(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    with app.app_context():
        from app.models import User
        vid = User.query.filter_by(email="viewerA@t.sa").first().id
    client.post(f"/admin/folders/{f['العقود']}/permissions", data={f"u{vid}": "edit"})
    client.post("/logout")
    login(client, "viewerA@t.sa")
    assert upload(client, f["العقود"]).status_code == 200
    assert upload(client, None).status_code == 403  # root still view-only


def test_versions_and_restore(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    doc_id = upload(client, f["العقود"], "عقد.pdf").json["id"]
    r = client.post(f"/documents/{doc_id}/versions", data={"file": (io.BytesIO(PDF + b"v2"), "عقد v2.pdf"), "note": "تجديد"},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        d = db.session.get(Document, doc_id)
        assert [v.version_no for v in d.versions] == [2, 1]
        assert d.current.version_no == 2
        v1 = [v for v in d.versions if v.version_no == 1][0].id
    client.post(f"/documents/{doc_id}/versions/{v1}/restore")
    with app.app_context():
        assert db.session.get(Document, doc_id).current.version_no == 1


def test_trash_restore_and_purge(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    doc_id = upload(client, f["العقود"], "للحذف.pdf").json["id"]
    with app.app_context():
        stored = db.session.get(Document, doc_id).current.stored_name
    client.post(f"/documents/{doc_id}/delete")
    assert client.get(f"/documents/{doc_id}").status_code == 404
    assert "للحذف" in client.get("/trash").get_data(as_text=True)
    assert "عدد النتائج: 0" in client.get("/search?q=للحذف").get_data(as_text=True)
    client.post(f"/trash/document/{doc_id}/restore")
    assert client.get(f"/documents/{doc_id}").status_code == 200
    client.post(f"/documents/{doc_id}/delete")
    assert client.post(f"/trash/document/{doc_id}/purge").status_code == 403  # editors can't purge
    client.post("/logout")
    login(client, "adminA@t.sa")
    client.post(f"/trash/document/{doc_id}/purge")
    import os
    from app.files import storage_path
    with app.app_context():
        assert db.session.get(Document, doc_id) is None
        assert not os.path.exists(storage_path(1, stored))
        assert AuditLog.query.filter_by(action="doc_purge").count() == 1


def test_folder_trash_hides_contents(app, client):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    client.post("/folders/new", data={"name": "مؤقت", "parent_id": f["العقود"]})
    with app.app_context():
        tmp = Folder.query.filter_by(name="مؤقت").first().id
    doc_id = upload(client, tmp, "داخل المؤقت.pdf").json["id"]
    client.post(f"/folders/{tmp}/delete")
    assert client.get(f"/documents/{doc_id}").status_code == 404
    client.post(f"/trash/folder/{tmp}/restore")
    assert client.get(f"/documents/{doc_id}").status_code == 200
    client.post(f"/folders/{tmp}/delete")
    client.post(f"/trash/folder/{tmp}/purge")
    with app.app_context():
        assert db.session.get(Folder, tmp) is None
        assert db.session.get(Document, doc_id) is None


def test_edit_metadata_and_xss_escaped(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    doc_id = upload(client, f["العقود"]).json["id"]
    r = client.post(f"/documents/{doc_id}/edit", data={"title": "<script>alert(1)</script>", "folder_id": f["العقود"],
                                                     "issue_date": "2024-01-01", "expiry_date": "2023-01-01"})
    assert "يسبق" in client.get(f"/documents/{doc_id}").get_data(as_text=True) or r.status_code == 200
    client.post(f"/documents/{doc_id}/edit", data={"title": "<script>alert(1)</script>", "folder_id": f["العقود"]})
    html = client.get(f"/documents/{doc_id}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_duplicate_detection(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    first = upload(client, f["العقود"], "a.pdf").json["id"]
    r = upload(client, f["العقود"], "b.pdf")
    assert r.json["duplicate_of"] == first
