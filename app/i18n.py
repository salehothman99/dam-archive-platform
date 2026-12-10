"""Tiny dictionary-based i18n. Arabic source strings are the keys; EN holds translations."""
from flask import current_app, request, session
from flask_login import current_user
from markupsafe import Markup

from .translations import EN

LANGS = ("ar", "en")


def get_lang():
    from flask import has_request_context
    if not has_request_context():
        return "ar"
    lang = session.get("lang")
    if lang not in LANGS:
        if current_user and current_user.is_authenticated:
            lang = current_user.language
        else:
            lang = request.accept_languages.best_match(LANGS) or current_app.config["DEFAULT_LANG"]
    return lang if lang in LANGS else "ar"


def gettext(s, **kw):
    lang = get_lang()
    out = EN.get(s, s) if lang == "en" else s
    if kw:
        out = out.format(**kw)
    return out


ROLE_LABELS = {
    "group_admin": "مدير المجموعة",
    "company_admin": "مدير شركة",
    "editor": "محرر",
    "viewer": "مشاهد",
}
ACCESS_LABELS = {"none": "بدون وصول", "view": "مشاهدة", "edit": "تعديل", "manage": "مدير إدارة"}
RELATION_LABELS = {"addendum": "ملحق", "change_order": "أمر تغيير", "related": "مستند تابع"}

FIELD_TYPE_LABELS = {"text": "نص", "number": "رقم", "date": "تاريخ", "select": "قائمة اختيارات"}

ACTION_LABELS = {
    "login": "تسجيل دخول", "login_failed": "محاولة دخول فاشلة", "lockout": "قفل الحساب",
    "logout": "تسجيل خروج", "password_change": "تغيير كلمة المرور",
    "doc_create": "إضافة مستند", "doc_update": "تعديل مستند", "doc_view": "عرض مستند",
    "doc_download": "تنزيل ملف", "version_add": "إصدار جديد", "version_restore": "استعادة إصدار",
    "doc_delete": "نقل مستند للسلة", "doc_restore": "استعادة مستند", "doc_purge": "حذف نهائي لمستند",
    "folder_create": "إنشاء مجلد", "folder_update": "تعديل مجلد", "folder_delete": "نقل مجلد للسلة",
    "folder_restore": "استعادة مجلد", "folder_purge": "حذف نهائي لمجلد",
    "perm_change": "تعديل صلاحيات", "user_create": "إضافة مستخدم", "user_update": "تعديل مستخدم",
    "user_unlock": "فك قفل مستخدم", "password_reset": "إعادة تعيين كلمة مرور",
    "company_create": "إضافة شركة", "company_update": "تعديل شركة",
    "category_create": "إضافة تصنيف", "category_update": "تعديل تصنيف", "category_delete": "حذف تصنيف",
    "field_create": "إضافة حقل", "field_update": "تعديل حقل", "field_delete": "حذف حقل",
    "doc_link": "ربط مستند تابع", "doc_unlink": "فك ارتباط مستند",
    "import": "استيراد", "export": "تصدير", "backup": "نسخة احتياطية", "settings": "تعديل الإعدادات",
    "alerts_sent": "إرسال تنبيهات",
}


def date_fmt(d):
    return d.strftime("%Y-%m-%d") if d else ""


def human_size(n):
    n = float(n or 0)
    units = ["B", "KB", "MB", "GB", "TB"] if get_lang() == "en" else ["بايت", "ك.ب", "م.ب", "ج.ب", "ت.ب"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    return f"{n:.0f} {units[i]}" if i == 0 else f"{n:.1f} {units[i]}"


def init_app(app):
    @app.context_processor
    def inject():
        lang = get_lang()
        from .security import accessible_companies, current_company
        from .models import Setting
        ctx = {
            "_": gettext, "lang": lang, "dir": "rtl" if lang == "ar" else "ltr",
            "role_label": lambda r: gettext(ROLE_LABELS.get(r, r)),
            "access_label": lambda a: gettext(ACCESS_LABELS.get(a, a)),
            "field_type_label": lambda t: gettext(FIELD_TYPE_LABELS.get(t, t)),
            "relation_label": lambda t: gettext(RELATION_LABELS.get(t or "related", t)),
            "action_label": lambda a: gettext(ACTION_LABELS.get(a, a)),
            "date_fmt": date_fmt, "human_size": human_size,
        }
        try:
            ctx["group_name"] = Setting.get("group_name_en" if lang == "en" else "group_name", "") \
                or Setting.get("group_name", gettext("منصة الأرشيف"))
        except Exception:  # noqa: BLE001 - db not initialised yet
            ctx["group_name"] = gettext("منصة الأرشيف")
        if current_user.is_authenticated:
            ctx["company"] = current_company()
            ctx["companies"] = accessible_companies(current_user)
        return ctx

    app.jinja_env.globals.update(
        _=gettext,
        role_label=lambda r: gettext(ROLE_LABELS.get(r, r)),
        access_label=lambda a: gettext(ACCESS_LABELS.get(a, a)),
        field_type_label=lambda t: gettext(FIELD_TYPE_LABELS.get(t, t)),
        relation_label=lambda t: gettext(RELATION_LABELS.get(t or "related", t)),
        action_label=lambda a: gettext(ACTION_LABELS.get(a, a)),
    )
    app.jinja_env.filters["size"] = human_size
    app.jinja_env.filters["d"] = date_fmt
    app.jinja_env.globals["Markup"] = Markup
