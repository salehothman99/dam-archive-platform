import csv
import io

import pytest
from openpyxl import Workbook, load_workbook

from app.extensions import db
from app.models import Category, CustomField, Document, ImportJob
from conftest import ids, login, upload


@pytest.fixture()
def fields(app, client):
    """Company A admin defines four custom fields through the admin page."""
    with app.app_context():
        from app.models import Company
        a = Company.query.filter_by(code="A").one()
        cat = Category(company_id=a.id, name="مركبات")
        db.session.add(cat)
        db.session.commit()
        cat_id = cat.id
    login(client, "adminA@t.sa")
    for data in (
        {"label": "قيمة العقد", "field_type": "number"},
        {"label": "المدينة", "field_type": "select", "options": "الرياض\nجدة\nالدمام", "required": "1"},
        {"label": "تاريخ التجديد", "field_type": "date"},
        {"label": "رقم اللوحة", "field_type": "text", "category_id": cat_id, "required": "1"},
    ):
        assert client.post("/admin/fields", data=data).status_code == 302
    client.post("/logout")
    with app.app_context():
        out = {f.label: f.id for f in CustomField.query.all()}
    out["cat"] = cat_id
    return out


def test_admin_only_and_company_scoped(app, client, fields):
    login(client, "editorA@t.sa")
    assert client.get("/admin/fields").status_code == 403
    client.post("/logout")
    login(client, "adminA@t.sa")
    html = client.get("/admin/fields").get_data(as_text=True)
    assert "قيمة العقد" in html and "قائمة اختيارات" in html
    # select needs choices; duplicate names refused
    client.post("/admin/fields", data={"label": "حالة", "field_type": "select"})
    client.post("/admin/fields", data={"label": "المدينة", "field_type": "text"})
    with app.app_context():
        assert CustomField.query.count() == 4
    client.post("/logout")
    # another company's admin can't touch company A's fields
    with app.app_context():
        from app.models import Company, User
        b = Company.query.filter_by(code="B").one()
        u = User(email="adminB@t.sa", name="b", role="company_admin", company_id=b.id)
        u.set_password("Test@123456")
        db.session.add(u)
        db.session.commit()
    login(client, "adminB@t.sa")
    assert "<strong>قيمة العقد</strong>" not in client.get("/admin/fields").get_data(as_text=True)
    assert client.post("/admin/fields", data={"id": fields["قيمة العقد"], "action": "delete"}).status_code == 404


def test_upload_validates_and_stores_values(app, client, fields):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    cf = lambda name: f"cf_{fields[name]}"  # noqa: E731
    # required select missing
    r = upload(client, f["العقود"], "a.pdf")
    assert r.status_code == 400 and "المدينة" in r.json["error"]
    # bad number, bad choice
    assert upload(client, f["العقود"], "a.pdf", **{cf("المدينة"): "جدة", cf("قيمة العقد"): "abc"}).status_code == 400
    assert upload(client, f["العقود"], "a.pdf", **{cf("المدينة"): "مكة"}).status_code == 400
    # Arabic-Indic digits and thousands separators are normalized; choices match ignoring hamza etc.
    r = upload(client, f["العقود"], "عقد.pdf", title="عقد صيانة",
               **{cf("المدينة"): "جده", cf("قيمة العقد"): "١٢٬٥٠٠", cf("تاريخ التجديد"): "01/02/2027"})
    assert r.status_code == 200, r.json
    doc = r.json["id"]
    with app.app_context():
        d = db.session.get(Document, doc)
        assert d.extra == {str(fields["المدينة"]): "جدة", str(fields["قيمة العقد"]): "12500",
                           str(fields["تاريخ التجديد"]): "2027-02-01"}
    html = client.get(f"/documents/{doc}").get_data(as_text=True)
    assert "قيمة العقد" in html and "12500" in html and "2027-02-01" in html
    # the category-only field is ignored for other categories, required inside its category
    r = upload(client, f["العقود"], "car.pdf", category_id=fields["cat"], **{cf("المدينة"): "الرياض"})
    assert r.status_code == 400 and "رقم اللوحة" in r.json["error"]
    r = upload(client, f["العقود"], "car.pdf", category_id=fields["cat"],
               **{cf("المدينة"): "الرياض", cf("رقم اللوحة"): "أ ب ج 1234"})
    assert r.status_code == 200


def test_search_filter_and_export(app, client, fields):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    cf = lambda name: f"cf_{fields[name]}"  # noqa: E731
    upload(client, f["العقود"], "1.pdf", title="عقد أول", **{cf("المدينة"): "جدة", cf("قيمة العقد"): "500"})
    upload(client, f["العقود"], "2.pdf", title="عقد ثان", **{cf("المدينة"): "الدمام", cf("قيمة العقد"): "900"})
    # free-text search reaches custom values
    assert "عدد النتائج: 1" in client.get("/search", query_string={"q": "الدمام"}).get_data(as_text=True)
    # field filter (exact for number/select, normalized input)
    html = client.get("/search", query_string={"cf": fields["قيمة العقد"], "cfv": "٥٠٠"}).get_data(as_text=True)
    assert "عدد النتائج: 1" in html and "عقد أول" in html
    html = client.get("/search", query_string={"cf": fields["المدينة"], "cfv": "الدمام"}).get_data(as_text=True)
    assert "عدد النتائج: 1" in html and "عقد ثان" in html
    rows = list(csv.DictReader(io.StringIO(client.get("/export.csv").get_data(as_text=True).lstrip("﻿"))))
    assert "قيمة العقد" in rows[0] and {r["المدينة"] for r in rows} == {"جدة", "الدمام"}


def test_edit_type_lock_disable_and_delete(app, client, fields):
    f, _ = ids(app)
    login(client, "adminA@t.sa")
    cf = lambda name: f"cf_{fields[name]}"  # noqa: E731
    doc = upload(client, f["العقود"], "1.pdf", title="عقد", **{cf("المدينة"): "جدة", cf("قيمة العقد"): "7"}).json["id"]
    edit = client.get(f"/documents/{doc}/edit").get_data(as_text=True)
    assert f'name="{cf("قيمة العقد")}"' in edit and 'value="7"' in edit
    r = client.post(f"/documents/{doc}/edit", data={"title": "عقد", "folder_id": f["العقود"],
                                                    cf("المدينة"): "الرياض", cf("قيمة العقد"): ""})
    assert r.status_code == 302
    with app.app_context():
        assert db.session.get(Document, doc).extra == {str(fields["المدينة"]): "الرياض"}
    # type change refused once used
    client.post("/admin/fields", data={"id": fields["المدينة"], "label": "المدينة", "field_type": "text"})
    with app.app_context():
        assert db.session.get(CustomField, fields["المدينة"]).field_type == "select"
    # disabled fields disappear from forms but values stay on the document page
    client.post("/admin/fields", data={"id": fields["المدينة"], "action": "toggle"})
    assert f'name="{cf("المدينة")}"' not in client.get(f"/documents/{doc}/edit").get_data(as_text=True)
    assert "الرياض" in client.get(f"/documents/{doc}").get_data(as_text=True)
    # delete removes the values and the search hit
    client.post("/admin/fields", data={"id": fields["المدينة"], "action": "delete"})
    with app.app_context():
        assert db.session.get(Document, doc).extra is None
    assert "عدد النتائج: 0" in client.get("/search", query_string={"q": "الرياض"}).get_data(as_text=True)


def test_import_maps_columns_and_template(app, client, fields):
    login(client, "adminA@t.sa")
    tpl = load_workbook(io.BytesIO(client.get("/admin/import/template.xlsx").data))
    header = [c.value for c in tpl.active[1]]
    assert "قيمة العقد" in header and "المدينة" in header
    wb = Workbook()
    ws = wb.active
    ws.append(["العنوان", "المدينة", "قيمة العقد", "عمود غير معروف"])
    ws.append(["مستند مستورد", "الرياض", "1,250", "x"])
    ws.append(["قيمة خاطئة", "تبوك", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/admin/import", data={"sheet": (buf, "s.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        job = ImportJob.query.one()
        assert (job.succeeded, job.failed) == (1, 1)
        d = Document.query.filter_by(title="مستند مستورد").one()
        assert d.extra == {str(fields["المدينة"]): "الرياض", str(fields["قيمة العقد"]): "1250"}
        assert "تبوك" in job.report_csv
