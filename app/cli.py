import re
import click
from flask import current_app
from sqlalchemy import text

from .extensions import db


def _add_missing_columns():
    """Lightweight forward migration for columns added after the first release."""
    from sqlalchemy import inspect
    insp = inspect(db.engine)
    wanted = {
        "company": [("parent_id", "INTEGER REFERENCES company(id)")],
        "folder": [("is_department", "BOOLEAN NOT NULL DEFAULT FALSE")],
        "document": [("extra", "JSON"),
                     ("parent_id", "INTEGER REFERENCES document(id) ON DELETE SET NULL"),
                     ("relation_type", "VARCHAR(20)")],
    }
    with db.engine.begin() as conn:
        for table, cols in wanted.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    if db.engine.dialect.name == "sqlite":
                        ddl = re.sub(r" REFERENCES .*$", "", ddl.replace("FALSE", "0"))
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    if name == "parent_id" and table == "document":
                        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_parent_id ON document (parent_id)"))


def init_db():
    db.create_all()
    _add_missing_columns()
    if db.engine.dialect.name == "postgresql":
        with db.engine.begin() as conn:
            try:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_search_trgm "
                                  "ON document USING gin (search_text gin_trgm_ops)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_document_title_trgm "
                                  "ON document USING gin (title gin_trgm_ops)"))
            except Exception as exc:  # noqa: BLE001
                click.echo(f"warning: trigram index not created ({exc})")


def register(app):
    @app.cli.command("init-db")
    def init_db_cmd():
        """Create tables and search indexes (safe to run repeatedly)."""
        init_db()
        click.echo("database ready")

    @app.cli.command("ensure-admin")
    def ensure_admin_cmd():
        """Create the first group admin from ADMIN_EMAIL / ADMIN_PASSWORD, only if missing.

        For hosts without a shell (e.g. Render free). Never changes an existing account.
        """
        import os
        from .models import ROLE_GROUP_ADMIN, User
        from .views.auth import password_problem
        email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not email or not password:
            click.echo("ensure-admin: ADMIN_EMAIL/ADMIN_PASSWORD not set, skipped")
            return
        if User.query.filter_by(email=email).first():
            click.echo(f"ensure-admin: {email} already exists")
            return
        if (p := password_problem(password)):
            raise click.ClickException(f"ADMIN_PASSWORD: {p}")
        u = User(email=email, name=os.environ.get("ADMIN_NAME", "مدير المجموعة"),
                 role=ROLE_GROUP_ADMIN, company_id=None, active=True)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f"ensure-admin: created {email}")

    @app.cli.command("storage-setup")
    def storage_setup_cmd():
        """Create the private Supabase Storage bucket if remote storage is configured."""
        from . import remote_storage
        if not remote_storage.enabled():
            click.echo("storage-setup: SUPABASE_URL/SUPABASE_SECRET_KEY not set, using local disk")
            return
        created = remote_storage.ensure_bucket()
        click.echo("storage-setup: bucket " + ("created" if created else "exists"))

    @app.cli.command("create-admin")
    @click.option("--email", required=True)
    @click.option("--name", default="مدير المجموعة")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_admin(email, name, password):
        """Create (or reset) a group administrator."""
        from .models import ROLE_GROUP_ADMIN, User
        from .views.auth import password_problem
        init_db()
        if (p := password_problem(password)):
            raise click.ClickException(p)
        u = User.query.filter_by(email=email.lower()).first() or User(email=email.lower())
        u.name, u.role, u.company_id, u.active = name, ROLE_GROUP_ADMIN, None, True
        u.set_password(password)
        u.locked_until = None
        db.session.add(u)
        db.session.commit()
        click.echo(f"group admin ready: {u.email}")

    @app.cli.command("seed-demo")
    @click.option("--force", is_flag=True, help="seed even if data exists")
    def seed_demo(force):
        """Load demo companies, users, folders and documents."""
        from .seed import seed
        init_db()
        seed(force=force)

    @app.cli.command("import-archive")
    @click.option("--company", "code", required=True, help="company code")
    @click.option("--sheet", required=True, type=click.Path(exists=True))
    @click.option("--files", "files_dir", type=click.Path(exists=True, file_okay=False))
    @click.option("--report", type=click.Path(), help="where to write the CSV report")
    @click.option("--ocr", is_flag=True, help="run OCR now instead of in the worker")
    def import_archive(code, sheet, files_dir, report, ocr):
        """Bulk import from an Excel/CSV index and a directory of files (for large archives)."""
        from .importer import run_import
        from .models import Company
        comp = Company.query.filter_by(code=code.upper()).first()
        if comp is None:
            raise click.ClickException("unknown company code")
        job = run_import(comp, sheet, files_dir, None, source_name=sheet, process_ocr=ocr)
        click.echo(f"imported: {job.succeeded} ok, {job.failed} failed (job {job.id})")
        if report:
            with open(report, "w", encoding="utf-8-sig") as f:
                f.write(job.report_csv)
            click.echo(f"report written to {report}")

    @app.cli.command("backup")
    @click.option("--keep", default=0, help="keep only the newest N backups (0 = keep all)")
    def backup_cmd(keep):
        """Create a full backup (database + files) in BACKUP_DIR."""
        from .backup import create_backup, prune_backups
        name = create_backup()
        if keep:
            prune_backups(keep)
        click.echo(f"{current_app.config['BACKUP_DIR']}/{name}")

    @app.cli.command("send-alerts")
    def send_alerts_cmd():
        """Send expiry alert e-mails now."""
        from .alerts import send_expiry_alerts
        click.echo(f"documents alerted: {send_expiry_alerts()}")

    @app.cli.command("process-text")
    @click.option("--all", "all_", is_flag=True, help="loop until nothing is pending")
    def process_text(all_):
        """Run text extraction / OCR on pending files."""
        from .extract import process_pending
        total = 0
        while True:
            n = process_pending(limit=50)
            total += n
            if not all_ or n == 0:
                break
        click.echo(f"processed {total}")

    @app.cli.command("purge-trash")
    def purge_trash_cmd():
        """Permanently delete trash older than TRASH_RETENTION_DAYS."""
        from .worker import purge_trash
        click.echo(f"purged {purge_trash(current_app)}")
