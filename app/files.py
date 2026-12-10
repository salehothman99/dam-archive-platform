"""File type whitelist, signature checks and storage."""
import hashlib
import os
import uuid

from flask import current_app

ALLOWED = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "bmp": "image/bmp",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "txt": "text/plain",
    "csv": "text/csv",
}
PREVIEWABLE = {"pdf", "png", "jpg", "jpeg", "gif", "webp", "bmp"}
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp"}

_SIGS = {
    "pdf": [b"%PDF-"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "gif": [b"GIF87a", b"GIF89a"],
    "webp": [b"RIFF"],
    "tif": [b"II*\x00", b"MM\x00*"],
    "tiff": [b"II*\x00", b"MM\x00*"],
    "bmp": [b"BM"],
    "doc": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "xls": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "ppt": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "docx": [b"PK\x03\x04"],
    "xlsx": [b"PK\x03\x04"],
    "pptx": [b"PK\x03\x04"],
}


class FileRejected(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def ext_of(filename):
    name = os.path.basename(filename or "")
    return name.rsplit(".", 1)[1].lower() if "." in name else ""


def clean_name(filename):
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*')
    return name[:250] or "file"


def check(filename, head):
    ext = ext_of(filename)
    if ext not in ALLOWED:
        raise FileRejected("type_not_allowed")
    sigs = _SIGS.get(ext)
    if sigs and not any(head.startswith(s) for s in sigs):
        raise FileRejected("content_mismatch")
    if ext in ("txt", "csv"):
        if b"\x00" in head or head.lstrip().lower().startswith((b"<html", b"<!doctype", b"<script", b"<svg")):
            raise FileRejected("content_mismatch")
    if ext == "webp" and head[8:12] != b"WEBP":
        raise FileRejected("content_mismatch")
    return ext


def storage_path(company_id, stored_name):
    root = current_app.config["STORAGE_DIR"]
    return os.path.join(root, str(int(company_id)), stored_name[:2], stored_name)


def local_path(company_id, stored_name):
    """Path of a stored file on local disk, fetching it from remote storage if needed."""
    path = storage_path(company_id, stored_name)
    if not os.path.exists(path):
        from . import remote_storage
        if remote_storage.enabled():
            remote_storage.download(company_id, stored_name, path)
    return path


def save_stream(stream, filename, company_id):
    """Validate and persist an uploaded stream. Returns dict of file facts."""
    head = stream.read(16)
    ext = check(filename, head)
    stored = uuid.uuid4().hex
    path = storage_path(company_id, stored)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    h = hashlib.sha256()
    size = 0
    limit = current_app.config["MAX_FILE_MB"] * 1024 * 1024
    try:
        with open(path, "wb") as out:
            chunk = head
            while chunk:
                size += len(chunk)
                if size > limit:
                    raise FileRejected("too_large")
                h.update(chunk)
                out.write(chunk)
                chunk = stream.read(1024 * 1024)
        if size == 0:
            raise FileRejected("empty")
    except FileRejected:
        os.remove(path)
        raise
    from . import remote_storage
    if remote_storage.enabled():
        try:
            remote_storage.upload(company_id, stored, path, ALLOWED[ext])
        except Exception:
            os.remove(path)
            raise
    return {"stored_name": stored, "ext": ext, "mime": ALLOWED[ext], "size": size,
            "sha256": h.hexdigest(), "original_name": clean_name(filename)}


def remove_file(company_id, stored_name):
    from . import remote_storage
    if remote_storage.enabled():
        remote_storage.delete(company_id, stored_name)
    try:
        os.remove(storage_path(company_id, stored_name))
    except FileNotFoundError:
        pass
