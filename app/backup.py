"""Backups: a single .tar.gz containing a database dump and all stored files."""
import json
import os
import re
import subprocess
import tarfile
import tempfile
from datetime import datetime
from urllib.parse import urlparse

from flask import current_app

from .extensions import db

NAME_RE = re.compile(r"^archive-backup-\d{8}-\d{6}\.tar\.gz$")


def _dump_database(dest_dir):
    uri = current_app.config["SQLALCHEMY_DATABASE_URI"]
    if uri.startswith("postgresql"):
        u = urlparse(uri.replace("postgresql+psycopg", "postgresql"))
        env = dict(os.environ, PGPASSWORD=u.password or "")
        out = os.path.join(dest_dir, "database.sql")
        cmd = ["pg_dump", "--no-owner", "--no-privileges", "--clean", "--if-exists",
               "-h", u.hostname or "localhost", "-p", str(u.port or 5432),
               "-U", u.username or "postgres", "-f", out, (u.path or "/").lstrip("/")]
        subprocess.run(cmd, check=True, env=env, capture_output=True, timeout=3600)
        return "database.sql"
    if uri.startswith("sqlite:///"):
        import sqlite3
        src = uri[len("sqlite:///"):]
        out = os.path.join(dest_dir, "database.sqlite")
        with sqlite3.connect(src) as s, sqlite3.connect(out) as d:
            s.backup(d)
        return "database.sqlite"
    raise RuntimeError("unsupported database for backup")


def create_backup():
    bdir = current_app.config["BACKUP_DIR"]
    os.makedirs(bdir, exist_ok=True)
    name = f"archive-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}.tar.gz"
    path = os.path.join(bdir, name)
    db.session.commit()
    with tempfile.TemporaryDirectory() as tmp:
        dbfile = _dump_database(tmp)
        with open(os.path.join(tmp, "manifest.json"), "w") as f:
            json.dump({"created": datetime.now().isoformat(), "database": dbfile,
                       "format": 1}, f)
        with tarfile.open(path + ".part", "w:gz") as tar:
            tar.add(os.path.join(tmp, dbfile), arcname=dbfile)
            tar.add(os.path.join(tmp, "manifest.json"), arcname="manifest.json")
            storage = current_app.config["STORAGE_DIR"]
            if os.path.isdir(storage):
                tar.add(storage, arcname="storage")
    os.replace(path + ".part", path)
    return name


def list_backups():
    bdir = current_app.config["BACKUP_DIR"]
    if not os.path.isdir(bdir):
        return []
    out = []
    for n in sorted(os.listdir(bdir), reverse=True):
        if NAME_RE.match(n):
            st = os.stat(os.path.join(bdir, n))
            out.append({"name": n, "size": st.st_size,
                        "created": datetime.fromtimestamp(st.st_mtime)})
    return out


def backup_path(name):
    if not NAME_RE.match(name or ""):
        return None
    p = os.path.join(current_app.config["BACKUP_DIR"], name)
    return p if os.path.isfile(p) else None


def prune_backups(keep):
    for item in list_backups()[keep:]:
        os.remove(os.path.join(current_app.config["BACKUP_DIR"], item["name"]))
