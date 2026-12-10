from app.extensions import db
from app.models import AuditLog, User
from conftest import PW, login


def test_login_success_and_audit(app, client):
    r = login(client, "editorA@t.sa")
    assert r.status_code == 302
    with app.app_context():
        assert AuditLog.query.filter_by(action="login").count() == 1


def test_wrong_password_and_lockout(app, client):
    for _ in range(5):
        r = login(client, "editorA@t.sa", "wrong-password1")
        assert r.status_code == 401
    # correct password is now refused because the account is locked
    r = login(client, "editorA@t.sa")
    assert r.status_code == 401
    assert "قفل" in r.get_data(as_text=True)
    with app.app_context():
        u = User.query.filter_by(email="editorA@t.sa").first()
        assert u.is_locked
        assert AuditLog.query.filter_by(action="lockout").count() == 1


def test_unknown_email_same_message(client):
    r = login(client, "nobody@t.sa", "whatever123")
    assert r.status_code == 401
    assert "غير صحيحة" in r.get_data(as_text=True)


def test_passwords_are_hashed(app):
    with app.app_context():
        u = User.query.filter_by(email="editorA@t.sa").first()
        assert PW not in u.password_hash and u.password_hash.startswith(("scrypt:", "pbkdf2:"))


def test_requires_login(client):
    r = client.get("/browse")
    assert r.status_code == 302 and "/login" in r.location


def test_security_headers(client):
    r = client.get("/login")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "SAMEORIGIN"


def test_csrf_enforced(app):
    app.config["WTF_CSRF_ENABLED"] = True
    c = app.test_client()
    r = c.post("/login", data={"email": "editorA@t.sa", "password": PW})
    assert r.status_code == 400


def test_open_redirect_blocked(client):
    r = client.post("/login?next=https://evil.example/x", data={"email": "editorA@t.sa", "password": PW})
    assert r.location.endswith("/")


def test_inactive_user_cannot_login(app, client):
    with app.app_context():
        u = User.query.filter_by(email="viewerA@t.sa").first()
        u.active = False
        db.session.commit()
    r = login(client, "viewerA@t.sa")
    assert r.status_code == 401


def test_must_change_password_flow(app, client):
    with app.app_context():
        u = User.query.filter_by(email="viewerA@t.sa").first()
        u.must_change_password = True
        db.session.commit()
    r = login(client, "viewerA@t.sa")
    assert r.location.endswith("/account")
    assert client.get("/browse").location.endswith("/account")
    r = client.post("/account", data={"current_password": PW, "new_password": "short", "confirm_password": "short"})
    assert client.get("/browse").status_code == 302
    client.post("/account", data={"current_password": PW, "new_password": "NewPass12345", "confirm_password": "NewPass12345"})
    assert client.get("/browse").status_code == 200
