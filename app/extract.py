"""Text extraction (PDF text layer, Office XML, plain text) and Arabic OCR."""
import io
import logging
import re
import zipfile

from flask import current_app

from .arabic import normalize
from .extensions import db
from .files import IMAGE_EXT, local_path
from .models import DocumentVersion

log = logging.getLogger(__name__)
MAX_TEXT = 300_000


def _pdf_text(path):
    from pypdf import PdfReader
    reader = PdfReader(path)
    parts = []
    for page in reader.pages[:500]:
        try:
            parts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - damaged pages shouldn't stop the rest
            continue
    return "\n".join(parts), len(reader.pages)


def _office_text(path, ext):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if ext == "docx":
            targets = [n for n in names if n.startswith("word/") and n.endswith(".xml")]
        elif ext == "pptx":
            targets = [n for n in names if n.startswith("ppt/slides/slide")]
        else:
            targets = ["xl/sharedStrings.xml"] if "xl/sharedStrings.xml" in names else []
        out = []
        for n in targets:
            xml = z.read(n)[:5_000_000].decode("utf-8", "ignore")
            out.append(re.sub(r"<[^>]+>", " ", xml))
        return " ".join(out)


def _ocr_images(images):
    import pytesseract
    langs = current_app.config["OCR_LANGS"]
    return "\n".join(pytesseract.image_to_string(im, lang=langs) for im in images)


def _ocr_pdf(path):
    from pdf2image import convert_from_path
    pages = convert_from_path(path, dpi=200, first_page=1,
                              last_page=current_app.config["OCR_MAX_PAGES"])
    return _ocr_images(pages)


def _ocr_image(path):
    from PIL import Image
    with Image.open(path) as im:
        frames = []
        try:
            for i in range(min(getattr(im, "n_frames", 1), current_app.config["OCR_MAX_PAGES"])):
                im.seek(i)
                frames.append(im.convert("RGB").copy())
        except EOFError:
            pass
        return _ocr_images(frames)


def extract_version(v: DocumentVersion, allow_ocr=True):
    """Fill v.text / v.text_status. Returns True when the status changed."""
    path = local_path(v.document.company_id, v.stored_name)
    ext = v.ext
    text, status = "", "na"
    try:
        if ext == "pdf":
            text, pages = _pdf_text(path)
            status = "done"
            if len(text.strip()) < 30 * max(1, min(pages, 3)):
                if allow_ocr and current_app.config["OCR_ENABLED"]:
                    text = _ocr_pdf(path)
                    status = "ocr"
                else:
                    status = "pending"
        elif ext in ("docx", "xlsx", "pptx"):
            text, status = _office_text(path, ext), "done"
        elif ext in ("txt", "csv"):
            with open(path, "rb") as f:
                raw = f.read(MAX_TEXT * 2)
            for enc in ("utf-8-sig", "cp1256", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            status = "done"
        elif ext in IMAGE_EXT:
            if allow_ocr and current_app.config["OCR_ENABLED"]:
                text, status = _ocr_image(path), "ocr"
            else:
                status = "pending"
    except Exception as exc:  # noqa: BLE001
        log.warning("extraction failed for version %s: %s", v.id, exc)
        text, status = "", "failed"
    v.text = (text or "")[:MAX_TEXT]
    v.text_status = status
    reindex(v.document)
    return True


def reindex(doc):
    cur = doc.current
    parts = [doc.title, doc.doc_number, doc.party, doc.tags, doc.notes,
             doc.category.name if doc.category else "",
             cur.original_name if cur else "", cur.text if cur else ""]
    parts += [str(v) for v in (doc.extra or {}).values() if v]
    if doc.parent is not None:  # addenda are found by their contract's title and number
        parts += [doc.parent.title, doc.parent.doc_number]
    doc.search_text = normalize(" ".join(p for p in parts if p))


def process_pending(limit=20):
    """Worker step: run extraction/OCR on versions that are still pending."""
    pending = (DocumentVersion.query.filter(DocumentVersion.text_status == "pending")
               .order_by(DocumentVersion.id).limit(limit).all())
    for v in pending:
        extract_version(v, allow_ocr=True)
        if v.text_status == "pending":  # OCR disabled
            v.text_status = "na"
        db.session.commit()
    return len(pending)
