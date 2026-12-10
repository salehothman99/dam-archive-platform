import io
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app  # noqa: E402
from app.config import TestConfig  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import (Category, Company, Folder, FolderPermission, User)  # noqa: E402

PW = "Test@123456"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture()
def app(tmp_path):
    class Cfg(TestConfig):
        STORAGE_DIR = str(tmp_path / "storage")
        BACKUP_DIR = str(tmp_path / "backups")
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + str(tmp_path / "t.db")
    app = create_app(Cfg)
    with app.app_context():
        db.create_all()
        a = Company(code="A", name_ar="شركة أ", name_en="A Co")
        b = Company(code="B", name_ar="شركة ب", name_en="B Co")
        db.session.add_all([a, b])
        db.session.flush()

        def mk(email, role, comp=None):
            u = User(email=email, name=email.split("@")[0], role=role, company_id=comp.id if comp else None)
            u.set_password(PW)
            db.session.add(u)
            return u
        mk("group@t.sa", "group_admin")
        mk("adminA@t.sa", "company_admin", a)
        mk("editorA@t.sa", "editor", a)
        mk("viewerA@t.sa", "viewer", a)
        mk("editorB@t.sa", "editor", b)
        db.session.add(Category(company_id=a.id, name="عقود", has_expiry=True))
        fa = Folder(company_id=a.id, name="العقود")
        hr = Folder(company_id=a.id, name="الموارد البشرية")
        fb = Folder(company_id=b.id, name="مجلد ب")
        db.session.add_all([fa, hr, fb])
        db.session.flush()
        sub = Folder(company_id=a.id, name="سري", parent_id=hr.id)
        db.session.add(sub)
        db.session.flush()
        viewer = User.query.filter_by(email="viewerA@t.sa").first()
        db.session.add(FolderPermission(folder_id=hr.id, user_id=viewer.id, access="none"))
        db.session.commit()
    yield app


@pytest.fixture()
def client(app):
    return app.test_client()


def login(client, email, pw=PW):
    return client.post("/login", data={"email": email, "password": pw})


def upload(client, folder_id, name="عقد.pdf", data=PDF, **meta):
    form = {"folder_id": "" if folder_id is None else str(folder_id), **meta}
    form["file"] = (io.BytesIO(data), name)
    return client.post("/api/upload", data=form, content_type="multipart/form-data")


def ids(app):
    with app.app_context():
        f = {x.name: x.id for x in Folder.query.all()}
        c = {x.code: x.id for x in Company.query.all()}
        return f, c
