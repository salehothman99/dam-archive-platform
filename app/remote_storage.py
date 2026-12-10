"""Supabase Storage backend (REST API, no extra dependency).

Used only when SUPABASE_URL and SUPABASE_SECRET_KEY are set. Objects are kept at
"<company_id>/<stored_name>" inside a private bucket; the local STORAGE_DIR is a cache.
"""
import logging
import os
import shutil
import urllib.error
import urllib.request
from urllib.parse import quote

from flask import current_app

log = logging.getLogger(__name__)
TIMEOUT = 300


def enabled(app=None):
    cfg = (app or current_app).config
    return bool(cfg.get("SUPABASE_URL") and cfg.get("SUPABASE_SECRET_KEY"))


def _key(company_id, stored_name):
    return f"{int(company_id)}/{stored_name}"


def _request(method, key, data=None, headers=None, bucket_path=None):
    cfg = current_app.config
    secret = cfg["SUPABASE_SECRET_KEY"]
    path = bucket_path if bucket_path is not None else f"object/{quote(cfg['SUPABASE_BUCKET'])}/{quote(key)}"
    req = urllib.request.Request(f"{cfg['SUPABASE_URL']}/storage/v1/{path}", data=data, method=method)
    req.add_header("apikey", secret)
    if secret.startswith("eyJ"):  # legacy service_role JWT
        req.add_header("Authorization", f"Bearer {secret}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def upload(company_id, stored_name, path, mime="application/octet-stream"):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        with _request("POST", _key(company_id, stored_name), data=f,
                      headers={"Content-Type": mime, "Content-Length": str(size),
                               "x-upsert": "true", "Cache-Control": "no-store"}) as r:
            r.read()


def download(company_id, stored_name, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    try:
        with _request("GET", _key(company_id, stored_name)) as r, open(tmp, "wb") as out:
            shutil.copyfileobj(r, out, 1024 * 1024)
        os.replace(tmp, path)
        return True
    except urllib.error.HTTPError as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        if e.code in (400, 404):
            return False
        raise


def delete(company_id, stored_name):
    try:
        with _request("DELETE", _key(company_id, stored_name)) as r:
            r.read()
    except urllib.error.HTTPError as e:
        if e.code not in (400, 404):
            log.warning("remote delete failed for %s: %s", stored_name, e)


def ensure_bucket():
    """Create the private bucket if it does not exist (idempotent)."""
    import json
    name = current_app.config["SUPABASE_BUCKET"]
    try:
        with _request("GET", None, bucket_path=f"bucket/{quote(name)}") as r:
            r.read()
        return False
    except urllib.error.HTTPError as e:
        if e.code not in (400, 404):
            raise
    body = json.dumps({"id": name, "name": name, "public": False}).encode()
    with _request("POST", None, data=body, bucket_path="bucket",
                  headers={"Content-Type": "application/json"}) as r:
        r.read()
    return True
