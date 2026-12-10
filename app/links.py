"""Linking addenda, change orders and related documents to their original document."""
from .i18n import gettext as _
from .models import RELATION_TYPES, Document


def live_children(doc):
    return [c for c in doc.children if c.deleted_at is None]


def resolve_parent_ref(company_id, ref):
    """Find the original document from '#<id>' or its document number."""
    ref = (ref or "").strip()
    if not ref:
        return None
    q = Document.query.filter(Document.company_id == company_id, Document.deleted_at.is_(None))
    if ref.startswith("#") and ref[1:].isdigit():
        found = q.filter(Document.id == int(ref[1:])).all()
    else:
        found = q.filter(Document.doc_number == ref).all()
        top = [d for d in found if d.parent_id is None]
        found = top or found
    if not found:
        raise ValueError(_("لم يُعثر على المستند الأصلي «{r}».", r=ref[:60]))
    if len(found) > 1:
        raise ValueError(_("يوجد أكثر من مستند بالرقم «{r}». استخدم معرّف المستند مثل #{i}.", r=ref[:60], i=found[0].id))
    return found[0]


def link(doc, parent, relation=None):
    """File `doc` under `parent`. Raises ValueError. Caller checks permissions."""
    if parent.company_id != doc.company_id or parent.deleted_at is not None:
        raise ValueError(_("المستند الأصلي غير متاح."))
    if parent.id is not None and parent.id == doc.id:
        raise ValueError(_("لا يمكن ربط المستند بنفسه."))
    if parent.parent_id is not None:
        raise ValueError(_("هذا المستند تابع لمستند آخر. اربط بالمستند الأصلي مباشرة."))
    if doc.id is not None and live_children(doc):
        raise ValueError(_("هذا المستند له مستندات تابعة، فلا يمكن أن يكون تابعاً لغيره."))
    doc.parent = parent
    doc.relation_type = relation if relation in RELATION_TYPES else "related"
    doc.folder_id = parent.folder_id


def unlink(doc):
    doc.parent = None
    doc.parent_id = None
    doc.relation_type = None
