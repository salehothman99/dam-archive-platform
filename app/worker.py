"""Background worker: OCR/text extraction, daily expiry e-mails, trash purge, nightly backup."""
import logging
import os
import time
from datetime import date, datetime, timedelta

from . import create_app
from .extensions import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("worker")


def purge_trash(app):
    from .models import Document, Folder, utcnow
    from .views.docs import purge_document, purge_folder
    cutoff = utcnow() - timedelta(days=app.config["TRASH_RETENTION_DAYS"])
    n = 0
    for d in Document.query.filter(Document.deleted_at.isnot(None), Document.deleted_at < cutoff).all():
        purge_document(d)
        n += 1
    for f in Folder.query.filter(Folder.deleted_at.isnot(None), Folder.deleted_at < cutoff).all():
        if db.session.get(Folder, f.id) is not None:
            purge_folder(f)
            n += 1
    db.session.commit()
    return n


def main():
    app = create_app()
    alert_hour = int(os.environ.get("ALERT_HOUR", "7"))
    backup_hour = int(os.environ.get("BACKUP_HOUR", "2"))
    keep = int(os.environ.get("BACKUP_KEEP", "14"))
    last_daily, last_backup = None, None
    log.info("worker started")
    while True:
        with app.app_context():
            try:
                from .extract import process_pending
                n = process_pending()
                if n:
                    log.info("processed %d pending versions", n)
                now = datetime.now()
                if now.hour >= alert_hour and last_daily != date.today():
                    from .alerts import send_expiry_alerts
                    log.info("expiry alerts: %d", send_expiry_alerts())
                    log.info("trash purge: %d", purge_trash(app))
                    last_daily = date.today()
                if keep > 0 and now.hour >= backup_hour and last_backup != date.today():
                    from .backup import create_backup, prune_backups
                    log.info("backup created: %s", create_backup())
                    prune_backups(keep)
                    last_backup = date.today()
            except Exception:  # noqa: BLE001
                log.exception("worker iteration failed")
                db.session.rollback()
            finally:
                db.session.remove()
        time.sleep(15)


if __name__ == "__main__":
    main()
