from datetime import date, datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


ROLE_GROUP_ADMIN = "group_admin"
ROLE_COMPANY_ADMIN = "company_admin"
ROLE_EDITOR = "editor"
ROLE_VIEWER = "viewer"
ROLES = [ROLE_GROUP_ADMIN, ROLE_COMPANY_ADMIN, ROLE_EDITOR, ROLE_VIEWER]

ACCESS_NONE = "none"
ACCESS_VIEW = "view"
ACCESS_EDIT = "edit"
ACCESS_MANAGE = "manage"  # department manager: edit + manage members of the subtree


class Setting(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="")

    @staticmethod
    def get(key, default=""):
        s = db.session.get(Setting, key)
        return s.value if s else default

    @staticmethod
    def set(key, value):
        s = db.session.get(Setting, key)
        if s is None:
            s = Setting(key=key)
            db.session.add(s)
        s.value = value


class Company(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name_ar = db.Column(db.String(200), nullable=False)
    name_en = db.Column(db.String(200), nullable=False, default="")
    active = db.Column(db.Boolean, nullable=False, default=True)
    alert_days = db.Column(db.String(50), nullable=False, default="90,30,7")
    parent_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    parent = db.relationship("Company", remote_side=[id], backref="children")

    def name(self, lang="ar"):
        return (self.name_en or self.name_ar) if lang == "en" else self.name_ar

    def thresholds(self):
        out = []
        for p in (self.alert_days or "").split(","):
            p = p.strip()
            if p.isdigit() and 0 < int(p) <= 3650:
                out.append(int(p))
        return sorted(set(out), reverse=True) or [30]


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default=ROLE_VIEWER)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=True, index=True)
    active = db.Column(db.Boolean, nullable=False, default=True)
    receive_alerts = db.Column(db.Boolean, nullable=False, default=False)
    language = db.Column(db.String(2), nullable=False, default="ar")
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    failed_attempts = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime, nullable=True)
    last_login_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    company = db.relationship("Company")

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)

    @property
    def is_active(self):
        return self.active and (self.company is None or self.company.active or self.is_group_admin)

    @property
    def is_group_admin(self):
        return self.role == ROLE_GROUP_ADMIN

    @property
    def is_company_admin(self):
        return self.role == ROLE_COMPANY_ADMIN

    @property
    def is_locked(self):
        return self.locked_until is not None and self.locked_until > utcnow()


class Folder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("folder.id"), nullable=True, index=True)
    name = db.Column(db.String(200), nullable=False)
    # A department is a top-level folder closed by default: only members see it.
    is_department = db.Column(db.Boolean, nullable=False, default=False)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)
    deleted_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)


class FolderPermission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    folder_id = db.Column(db.Integer, db.ForeignKey("folder.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    access = db.Column(db.String(10), nullable=False)
    __table_args__ = (db.UniqueConstraint("folder_id", "user_id"),)

    user = db.relationship("User")


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    name = db.Column(db.String(150), nullable=False)
    has_expiry = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (db.UniqueConstraint("company_id", "name"),)


FIELD_TYPES = ("text", "number", "date", "select")
RELATION_TYPES = ("addendum", "change_order", "related")


class CustomField(db.Model):
    """Extra metadata field defined by a company admin (shown on add/edit, indexed for search)."""
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    label = db.Column(db.String(150), nullable=False)
    field_type = db.Column(db.String(10), nullable=False, default="text")
    options = db.Column(db.Text, nullable=True)  # one choice per line, for "select"
    required = db.Column(db.Boolean, nullable=False, default=False)
    category_id = db.Column(db.Integer, db.ForeignKey("category.id", ondelete="SET NULL"), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    active = db.Column(db.Boolean, nullable=False, default=True)
    category = db.relationship("Category")
    __table_args__ = (db.UniqueConstraint("company_id", "label"),)

    def choices(self):
        return [o.strip() for o in (self.options or "").splitlines() if o.strip()]

    def applies_to(self, category_id):
        return self.category_id is None or self.category_id == category_id


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    folder_id = db.Column(db.Integer, db.ForeignKey("folder.id"), nullable=True, index=True)
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=True, index=True)
    title = db.Column(db.String(300), nullable=False)
    doc_number = db.Column(db.String(100), nullable=True, index=True)
    party = db.Column(db.String(200), nullable=True)
    issue_date = db.Column(db.Date, nullable=True)
    expiry_date = db.Column(db.Date, nullable=True, index=True)
    tags = db.Column(db.String(500), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    extra = db.Column(db.JSON, nullable=True)  # {custom_field_id: value}
    # addenda / change orders filed under their original document (one level deep)
    parent_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="SET NULL"), nullable=True, index=True)
    relation_type = db.Column(db.String(20), nullable=True)
    search_text = db.Column(db.Text, nullable=False, default="")
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)
    deleted_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    category = db.relationship("Category")
    folder = db.relationship("Folder")
    company = db.relationship("Company")
    creator = db.relationship("User", foreign_keys=[created_by])
    parent = db.relationship("Document", remote_side=[id], backref=db.backref(
        "children", order_by="(Document.issue_date, Document.created_at)"))
    versions = db.relationship(
        "DocumentVersion", order_by="DocumentVersion.version_no.desc()",
        back_populates="document", cascade="all, delete-orphan",
    )

    @property
    def current(self):
        cur = [v for v in self.versions if v.is_current]
        return cur[0] if cur else (self.versions[0] if self.versions else None)

    def tag_list(self):
        return [t.strip() for t in (self.tags or "").split(",") if t.strip()]

    def days_left(self, today=None):
        if not self.expiry_date:
            return None
        return (self.expiry_date - (today or date.today())).days

    def expiry_state(self, today=None):
        d = self.days_left(today)
        if d is None:
            return None
        if d < 0:
            return "expired"
        max_t = max(self.company.thresholds()) if self.company else 30
        if d <= 30:
            return "soon"
        if d <= max_t:
            return "upcoming"
        return "valid"


class DocumentVersion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True)
    version_no = db.Column(db.Integer, nullable=False)
    is_current = db.Column(db.Boolean, nullable=False, default=True)
    original_name = db.Column(db.String(300), nullable=False)
    stored_name = db.Column(db.String(100), nullable=False, unique=True)
    ext = db.Column(db.String(10), nullable=False)
    mime = db.Column(db.String(100), nullable=False)
    size = db.Column(db.BigInteger, nullable=False, default=0)
    sha256 = db.Column(db.String(64), nullable=False, index=True)
    text = db.Column(db.Text, nullable=True)
    text_status = db.Column(db.String(10), nullable=False, default="pending")  # pending|done|ocr|failed|na
    note = db.Column(db.String(300), nullable=True)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    document = db.relationship("Document", back_populates="versions")
    uploader = db.relationship("User")


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=True, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    user_label = db.Column(db.String(255), nullable=True)
    action = db.Column(db.String(40), nullable=False, index=True)
    target_type = db.Column(db.String(20), nullable=True)
    target_id = db.Column(db.Integer, nullable=True)
    details = db.Column(db.Text, nullable=True)
    ip = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)

    user = db.relationship("User")
    company = db.relationship("Company")


class AlertLog(db.Model):
    """Records which expiry thresholds were already notified, so emails go out once."""
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True)
    expiry_date = db.Column(db.Date, nullable=False)
    threshold = db.Column(db.Integer, nullable=False)
    sent_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint("document_id", "expiry_date", "threshold"),)


class ImportJob(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    source_name = db.Column(db.String(300), nullable=True)
    total = db.Column(db.Integer, nullable=False, default=0)
    succeeded = db.Column(db.Integer, nullable=False, default=0)
    failed = db.Column(db.Integer, nullable=False, default=0)
    report_csv = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    user = db.relationship("User")
