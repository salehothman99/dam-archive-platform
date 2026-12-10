import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _bool(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _db_url():
    """Accept the plain URL Supabase/Render show (postgres:// or postgresql://)."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return "sqlite:///" + os.path.join(BASE_DIR, "instance", "archive.db")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
            break
    return url


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-change-me")
    SQLALCHEMY_DATABASE_URI = _db_url()
    # Small pool: free Supabase allows few connections through the pooler.
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 300,
                                 **({"pool_size": int(os.environ.get("DB_POOL_SIZE", "3")),
                                     "max_overflow": 2}
                                    if os.environ.get("DATABASE_URL", "").startswith(("postgres", "postgresql"))
                                    else {})}
    STORAGE_DIR = os.environ.get("STORAGE_DIR", os.path.join(BASE_DIR, "storage"))
    # Optional off-server file storage (Supabase Storage). When set, every stored file is
    # uploaded to the bucket and the local STORAGE_DIR becomes a cache, so files survive
    # restarts on hosts with an ephemeral disk (e.g. Render free).
    SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
    SUPABASE_SECRET_KEY = os.environ.get("SUPABASE_SECRET_KEY", "") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "archive")
    BACKUP_DIR = os.environ.get("BACKUP_DIR", os.path.join(BASE_DIR, "backups"))
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024
    MAX_FILE_MB = int(os.environ.get("MAX_FILE_MB", "100"))

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(os.environ.get("SESSION_HOURS", "8")))
    WTF_CSRF_TIME_LIMIT = None

    LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCK_MINUTES = int(os.environ.get("LOGIN_LOCK_MINUTES", "15"))
    TRASH_RETENTION_DAYS = int(os.environ.get("TRASH_RETENTION_DAYS", "30"))

    OCR_ENABLED = _bool("OCR_ENABLED", True)
    OCR_LANGS = os.environ.get("OCR_LANGS", "ara+eng")
    OCR_MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "30"))
    # When true, text extraction/OCR runs during upload instead of in the worker.
    PROCESS_INLINE = _bool("PROCESS_INLINE", False)

    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", "587"))
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_USE_TLS = _bool("MAIL_USE_TLS", True)
    MAIL_USE_SSL = _bool("MAIL_USE_SSL", False)
    MAIL_FROM = os.environ.get("MAIL_FROM", "archive@example.com")
    BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")

    DEFAULT_LANG = os.environ.get("DEFAULT_LANG", "ar")
    TRUST_PROXY = _bool("TRUST_PROXY", False)


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SUPABASE_URL = ""
    WTF_CSRF_ENABLED = False
    OCR_ENABLED = False
    PROCESS_INLINE = True
