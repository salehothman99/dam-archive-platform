"""Company-defined custom document fields: parsing, validation and display."""
from datetime import date, datetime

from .arabic import normalize
from .i18n import gettext as _
from .models import CustomField

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


def company_fields(company_id, active_only=True):
    q = CustomField.query.filter_by(company_id=company_id)
    if active_only:
        q = q.filter_by(active=True)
    return q.order_by(CustomField.sort_order, CustomField.id).all()


def _parse_date(raw):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError


def parse_value(field, raw):
    """Return the canonical stored string for `raw`, or None when empty. Raises ValueError."""
    if isinstance(raw, (datetime, date)):
        raw = raw.strftime("%Y-%m-%d")
    raw = ("" if raw is None else str(raw)).strip()
    if not raw:
        return None
    if field.field_type == "number":
        txt = raw.translate(_DIGITS)
        for sep in (",", "،", "٬", " ", "\u00a0"):
            txt = txt.replace(sep, "")
        try:
            num = float(txt)
        except ValueError:
            raise ValueError(_("قيمة الحقل «{f}» يجب أن تكون رقماً.", f=field.label))
        return str(int(num)) if num == int(num) else str(num)
    if field.field_type == "date":
        try:
            return _parse_date(raw.translate(_DIGITS)).isoformat()
        except ValueError:
            raise ValueError(_("صيغة التاريخ في الحقل «{f}» غير صحيحة.", f=field.label))
    if field.field_type == "select":
        for c in field.choices():
            if normalize(c) == normalize(raw):
                return c
        raise ValueError(_("القيمة «{v}» ليست من خيارات الحقل «{f}».", v=raw[:50], f=field.label))
    return raw[:1000]


def apply_values(doc, values, partial=False, enforce_required=True):
    """values: {field_id: raw}. Fields not in `values` are kept when partial."""
    fields = company_fields(doc.company_id)
    extra = dict(doc.extra or {})
    for f in fields:
        key = str(f.id)
        if not f.applies_to(doc.category_id):
            continue
        if f.id in values:
            v = parse_value(f, values[f.id])
            if v is None:
                if not partial:
                    extra.pop(key, None)
            else:
                extra[key] = v
        if enforce_required and f.required and not partial and not extra.get(key):
            raise ValueError(_("الحقل «{f}» مطلوب.", f=f.label))
    doc.extra = extra or None


def form_values(form):
    out = {}
    for k in form.keys():
        if k.startswith("cf_") and k[3:].isdigit():
            out[int(k[3:])] = form.get(k)
    return out


def display_rows(doc):
    """[(field, value)] for the document page, in field order (inactive fields included if filled)."""
    extra = doc.extra or {}
    if not extra:
        return []
    return [(f, extra[str(f.id)]) for f in company_fields(doc.company_id, active_only=False)
            if extra.get(str(f.id))]


def search_parts(doc):
    return [str(v) for v in (doc.extra or {}).values() if v]
