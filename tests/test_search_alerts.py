from datetime import date, timedelta

from app.extensions import db
from app.models import AlertLog, Document, User
from conftest import ids, login, upload


def test_arabic_search_variants(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    upload(client, f["العقود"], "file1.pdf", title="عقد صيانة المصاعد", party="مؤسسة الإنشاءات")
    upload(client, f["العقود"], "file2.pdf", title="رخصة البلدية", doc_number="LIC-٢٠٢٤")
    for q in ["صيانه", "الصيانة", "صِيَانَة", "المصاعد", "انشاءات", "الإنشاءات", "lic-2024", "عقد صيانة"]:
        html = client.get("/search", query_string={"q": q}).get_data(as_text=True)
        assert ("عقد صيانة المصاعد" in html) or ("رخصة البلدية" in html), q
    html = client.get("/search", query_string={"q": "صيانة بلدية"}).get_data(as_text=True)
    assert "عدد النتائج: 0" in html


def test_search_filters_and_export(app, client):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    soon = (date.today() + timedelta(days=10)).isoformat()
    later = (date.today() + timedelta(days=200)).isoformat()
    past = (date.today() - timedelta(days=3)).isoformat()
    upload(client, f["العقود"], "a.pdf", title="ينتهي قريبا", expiry_date=soon)
    upload(client, f["العقود"], "b.pdf", title="ينتهي لاحقا", expiry_date=later)
    upload(client, f["العقود"], "c.pdf", title="انتهى", expiry_date=past)
    html = client.get("/search?expiry=30").get_data(as_text=True)
    assert "ينتهي قريبا" in html and "ينتهي لاحقا" not in html
    html = client.get("/search?expiry=expired").get_data(as_text=True)
    assert "انتهى" in html and "ينتهي قريبا" not in html
    r = client.get("/export.csv?expiry=has")
    text = r.data.decode("utf-8-sig")
    assert r.status_code == 200 and "ينتهي لاحقا" in text and text.count("\n") == 4
    html = client.get("/alerts?scope=30").get_data(as_text=True)
    assert "ينتهي قريبا" in html and "انتهى" in html


def test_group_admin_cross_company_search(app, client):
    f, c = ids(app)
    login(client, "editorA@t.sa")
    upload(client, f["العقود"], "a.pdf", title="وثيقة الشركة أ")
    client.post("/logout")
    login(client, "editorB@t.sa")
    upload(client, f["مجلد ب"], "b.pdf", title="وثيقة الشركة ب")
    client.post("/logout")
    login(client, "group@t.sa")
    html = client.get("/search?q=وثيقة&scope=all").get_data(as_text=True)
    assert "وثيقة الشركة أ" in html and "وثيقة الشركة ب" in html
    assert client.get("/group").status_code == 200


def test_expiry_alert_emails_once(app, client, monkeypatch):
    f, _ = ids(app)
    login(client, "editorA@t.sa")
    upload(client, f["العقود"], "a.pdf", title="رخصة الدفاع المدني",
           expiry_date=(date.today() + timedelta(days=5)).isoformat())
    upload(client, f["الموارد البشرية"], "b.pdf", title="إقامة موظف",
           expiry_date=(date.today() + timedelta(days=20)).isoformat())
    sent = []
    import app.alerts as alerts
    monkeypatch.setattr(alerts, "send_mail", lambda to, subj, html, text: sent.append((to, html)) or True)
    with app.app_context():
        for email in ("adminA@t.sa", "viewerA@t.sa"):
            u = User.query.filter_by(email=email).first()
            u.receive_alerts = True
        db.session.commit()
        n = alerts.send_expiry_alerts()
        assert n == 2
        by = dict(sent)
        assert "رخصة الدفاع المدني" in by["adminA@t.sa"] and "إقامة موظف" in by["adminA@t.sa"]
        # the viewer has no access to HR, so their digest excludes that document
        assert "رخصة الدفاع المدني" in by["viewerA@t.sa"] and "إقامة موظف" not in by["viewerA@t.sa"]
        sent.clear()
        assert alerts.send_expiry_alerts() == 0 and not sent
        assert AlertLog.query.count() == 2
        # renewing (new expiry date) re-arms the alert
        d = Document.query.filter_by(title="رخصة الدفاع المدني").first()
        d.expiry_date = date.today() + timedelta(days=6)
        db.session.commit()
        assert alerts.send_expiry_alerts() == 1
