from datetime import date, timedelta

import pytest

from app.extensions import db
from app.models import Company, Folder, FolderPermission, User
from conftest import PW, ids, login, upload


@pytest.fixture()
def tree(app):
    """Company A gets a subsidiary A1 (with admin + editor); A gets a closed department 'المالية'."""
    with app.app_context():
        a = Company.query.filter_by(code="A").one()
        a1 = Company(code="A1", name_ar="تابعة أ1", parent_id=a.id)
        db.session.add(a1)
        db.session.flush()
        for email, role in (("adminA1@t.sa", "company_admin"), ("editorA1@t.sa", "editor")):
            u = User(email=email, name=email, role=role, company_id=a1.id)
            u.set_password(PW)
            db.session.add(u)
        fa1 = Folder(company_id=a1.id, name="مجلد التابعة")
        fin = Folder(company_id=a.id, name="المالية", is_department=True)
        db.session.add_all([fa1, fin])
        db.session.flush()
        sub = Folder(company_id=a.id, name="رواتب", parent_id=fin.id)
        db.session.add(sub)
        db.session.commit()
        return {"A": a.id, "A1": a1.id, "fa1": fa1.id, "fin": fin.id, "sub": sub.id}


def _uid(app, email):
    with app.app_context():
        return User.query.filter_by(email=email).one().id


# ------------------------------------------------------------------ subsidiaries
def test_parent_admin_manages_subsidiary(app, client, tree):
    login(client, "editorA1@t.sa")
    doc = upload(client, tree["fa1"], "سري التابعة.pdf").json["id"]
    client.post("/logout")
    login(client, "adminA@t.sa")
    assert client.get(f"/documents/{doc}").status_code == 200
    assert client.post(f"/switch/{tree['A1']}").status_code == 302
    assert "تابعة أ1" in client.get("/").get_data(as_text=True)
    assert client.get("/admin/users").status_code == 200
    html = client.get("/search", query_string={"q": "سري التابعة", "scope": "all"}).get_data(as_text=True)
    assert "عدد النتائج: 1" in html
    assert client.get("/group").status_code == 200
    # can create a user inside the subsidiary
    r = client.post("/admin/users/new", data={"name": "n", "email": "n@t.sa", "role": "viewer",
                                              "company_id": tree["A1"], "password": "Password123", "active": "1"})
    assert r.status_code == 302
    with app.app_context():
        assert User.query.filter_by(email="n@t.sa").one().company_id == tree["A1"]


def test_subsidiary_isolated_from_parent_and_siblings(app, client, tree):
    f, c = ids(app)
    login(client, "editorA@t.sa")
    parent_doc = upload(client, f["العقود"], "وثيقة الأم.pdf").json["id"]
    client.post("/logout")
    for email in ("adminA1@t.sa", "editorA1@t.sa"):
        login(client, email)
        assert client.get(f"/documents/{parent_doc}").status_code == 404
        assert client.post(f"/switch/{tree['A']}").status_code == 403
        assert client.get(f"/folders/{f['العقود']}").status_code == 404
        assert client.get("/group").status_code == 403
        client.post("/logout")
    # other companies' admins don't reach the subsidiary
    login(client, "editorB@t.sa")
    assert client.get(f"/folders/{tree['fa1']}").status_code == 404
    client.post("/logout")
    # the subsidiary's own admin can't manage the parent's users
    login(client, "adminA1@t.sa")
    assert client.get(f"/admin/users/{_uid(app, 'editorA@t.sa')}").status_code == 404


def test_parent_admin_receives_subsidiary_alerts(app, client, tree, monkeypatch):
    login(client, "editorA1@t.sa")
    upload(client, tree["fa1"], "x.pdf", title="رخصة التابعة", expiry_date=(date.today() + timedelta(days=3)).isoformat())
    import app.alerts as alerts
    sent = []
    monkeypatch.setattr(alerts, "send_mail", lambda to, s, h, t: sent.append((to, h)) or True)
    with app.app_context():
        u = User.query.filter_by(email="adminA@t.sa").one()
        u.receive_alerts = True
        db.session.commit()
        alerts.send_expiry_alerts()
    assert any(to == "adminA@t.sa" and "رخصة التابعة" in h for to, h in sent)


def test_company_hierarchy_one_level_only(app, client, tree):
    login(client, "group@t.sa")
    with app.app_context():
        b = Company.query.filter_by(code="B").one().id
    # A already has a subsidiary -> it can't become a subsidiary itself
    client.post("/admin/companies", data={"id": tree["A"], "code": "A", "name_ar": "شركة أ", "parent_id": b, "active": "1"})
    # A1 is a subsidiary -> B can't be placed under it
    client.post("/admin/companies", data={"id": b, "code": "B", "name_ar": "شركة ب", "parent_id": tree["A1"], "active": "1"})
    with app.app_context():
        assert db.session.get(Company, tree["A"]).parent_id is None
        assert db.session.get(Company, b).parent_id is None
    client.post("/admin/companies", data={"id": b, "code": "B", "name_ar": "شركة ب", "parent_id": tree["A"], "active": "1"})
    with app.app_context():
        assert db.session.get(Company, b).parent_id == tree["A"]


# ------------------------------------------------------------------ departments
def test_department_closed_by_default(app, client, tree):
    login(client, "adminA@t.sa")
    doc = upload(client, tree["sub"], "كشف الرواتب.pdf").json["id"]
    client.post("/logout")
    for email in ("editorA@t.sa", "viewerA@t.sa"):
        login(client, email)
        assert "المالية" not in client.get("/browse").get_data(as_text=True)
        assert client.get(f"/folders/{tree['fin']}").status_code == 404
        assert client.get(f"/documents/{doc}").status_code == 404
        assert "عدد النتائج: 0" in client.get("/search", query_string={"q": "الرواتب"}).get_data(as_text=True)
        assert upload(client, tree["fin"]).status_code == 403
        client.post("/logout")


def test_department_members_view_and_edit(app, client, tree):
    with app.app_context():
        db.session.add(FolderPermission(folder_id=tree["fin"], user_id=_uid(app, "viewerA@t.sa"), access="view"))
        db.session.add(FolderPermission(folder_id=tree["fin"], user_id=_uid(app, "editorA@t.sa"), access="edit"))
        db.session.commit()
    login(client, "editorA@t.sa")
    doc = upload(client, tree["sub"], "ميزانية.pdf").json["id"]
    assert doc
    client.post("/logout")
    login(client, "viewerA@t.sa")
    assert client.get(f"/documents/{doc}").status_code == 200
    assert upload(client, tree["sub"]).status_code == 403
    # members still can't manage permissions
    assert client.get(f"/admin/folders/{tree['fin']}/permissions").status_code == 403


def test_department_manager(app, client, tree):
    mgr = _uid(app, "viewerA@t.sa")
    ed = _uid(app, "editorA@t.sa")
    with app.app_context():
        db.session.add(FolderPermission(folder_id=tree["fin"], user_id=mgr, access="manage"))
        db.session.commit()
    login(client, "viewerA@t.sa")
    # a viewer appointed department manager can work inside the department
    doc = upload(client, tree["sub"], "تقرير.pdf").json["id"]
    assert client.get(f"/admin/folders/{tree['fin']}/permissions").status_code == 200
    client.post(f"/admin/folders/{tree['fin']}/permissions", data={f"u{ed}": "view"})
    with app.app_context():
        assert FolderPermission.query.filter_by(folder_id=tree["fin"], user_id=ed).one().access == "view"
    # cannot appoint another manager, cannot touch folders outside the department, no company admin pages
    client.post(f"/admin/folders/{tree['fin']}/permissions", data={f"u{ed}": "manage"})
    with app.app_context():
        assert FolderPermission.query.filter_by(folder_id=tree["fin"], user_id=ed).one().access == "view"
    f, _ = ids(app)
    assert client.get(f"/admin/folders/{f['العقود']}/permissions").status_code == 403
    assert client.get("/admin/users").status_code == 403
    assert client.post(f"/folders/{tree['fin']}/delete").status_code == 403
    # department activity and trash
    assert client.get(f"/folders/{tree['fin']}/activity").status_code == 200
    client.post("/logout")
    login(client, "adminA@t.sa")
    assert client.post(f"/documents/{doc}/delete").status_code == 302
    client.post("/logout")
    login(client, "viewerA@t.sa")
    assert "تقرير" in client.get("/trash").get_data(as_text=True)
    assert client.post(f"/trash/document/{doc}/restore").status_code == 302
    assert client.get(f"/documents/{doc}").status_code == 200


def test_admin_toggles_department_and_dashboard_hides_counts(app, client, tree):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    upload(client, tree["sub"], "a.pdf")
    upload(client, f["العقود"], "b.pdf")
    client.post(f"/admin/folders/{f['العقود']}/permissions", data={"is_department": "1"})
    with app.app_context():
        assert db.session.get(Folder, f["العقود"]).is_department
    client.post("/logout")
    login(client, "editorA@t.sa")
    html = client.get("/").get_data(as_text=True)
    import re
    total = re.search(r'إجمالي المستندات</div><div class="value">(\d+)<', html.replace("\n", ""))
    assert total and total.group(1) == "0"
    client.post("/logout")
    login(client, "adminA@t.sa")
    client.post(f"/admin/folders/{f['العقود']}/permissions", data={})
    client.post("/logout")
    login(client, "editorA@t.sa")
    assert "العقود" in client.get("/browse").get_data(as_text=True)


def test_admin_creates_department_folder(app, client):
    login(client, "adminA@t.sa")
    client.post("/folders/new", data={"name": "الإدارة القانونية", "parent_id": "", "is_department": "1"})
    client.post("/logout")
    login(client, "editorA@t.sa")
    client.post("/folders/new", data={"name": "مجلد محرر", "parent_id": "", "is_department": "1"})
    with app.app_context():
        assert Folder.query.filter_by(name="الإدارة القانونية").one().is_department
        assert not Folder.query.filter_by(name="مجلد محرر").one().is_department


def test_migration_adds_columns(tmp_path):
    import sqlite3
    from app import create_app
    from app.cli import init_db
    from app.config import TestConfig
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE company (id INTEGER PRIMARY KEY, code VARCHAR(20), name_ar VARCHAR(200), name_en VARCHAR(200), active BOOLEAN, alert_days VARCHAR(50), created_at DATETIME)")
    con.execute("CREATE TABLE document (id INTEGER PRIMARY KEY, company_id INTEGER, folder_id INTEGER, category_id INTEGER, title VARCHAR(300), doc_number VARCHAR(100), party VARCHAR(200), issue_date DATE, expiry_date DATE, tags VARCHAR(500), notes TEXT, search_text TEXT, created_by INTEGER, created_at DATETIME, updated_at DATETIME, deleted_at DATETIME, deleted_by INTEGER)")
    con.execute("CREATE TABLE folder (id INTEGER PRIMARY KEY, company_id INTEGER, parent_id INTEGER, name VARCHAR(200), created_by INTEGER, created_at DATETIME, deleted_at DATETIME, deleted_by INTEGER)")
    con.commit()
    con.close()

    class Cfg(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{path}"
        STORAGE_DIR = str(tmp_path / "s")
        BACKUP_DIR = str(tmp_path / "b")
    app = create_app(Cfg)
    with app.app_context():
        init_db()
    con = sqlite3.connect(path)
    assert "parent_id" in [r[1] for r in con.execute("PRAGMA table_info(company)")]
    assert "is_department" in [r[1] for r in con.execute("PRAGMA table_info(folder)")]
    cols = [r[1] for r in con.execute("PRAGMA table_info(document)")]
    assert {"extra", "parent_id", "relation_type"} <= set(cols)
