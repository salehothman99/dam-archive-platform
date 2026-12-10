"""Arabic-aware text normalisation used for indexing and searching.

Both the stored index text and the user's query pass through ``normalize`` so
that matching ignores diacritics (tashkeel), tatweel, hamza forms on alef,
alef maqsura vs. ya, taa marbuta vs. ha, and Arabic-Indic digits.
"""
import re
import unicodedata

_TASHKEEL = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeffؐ-ًؚ-ٰٟۖ-ۭـ]")
_MAP = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ٲ": "ا", "ٳ": "ا",
    "ى": "ي", "ئ": "ي", "ی": "ي",
    "ؤ": "و",
    "ة": "ه",
    "ء": "",
    "ک": "ك",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
})
_SPACES = re.compile(r"\s+")


def normalize(text):
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", str(text))
    text = _TASHKEEL.sub("", text)
    text = text.translate(_MAP).lower()
    return _SPACES.sub(" ", text).strip()


def tokens(query):
    q = normalize(query)
    out = []
    for tok in q.split(" "):
        tok = tok.strip("\"'.,;:()[]{}")
        if tok:
            out.append(tok)
    return out[:10]


def strip_al(tok):
    """Drop a leading definite article so 'العقد' also finds 'عقد'."""
    for p in ("وال", "بال", "فال", "كال", "لل", "ال"):
        if tok.startswith(p) and len(tok) - len(p) >= 2:
            return tok[len(p):]
    return tok
