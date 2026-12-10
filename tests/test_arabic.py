from app.arabic import normalize, strip_al, tokens


def test_diacritics_and_hamza_and_taa():
    assert normalize("عَقْدُ الصِّيَانَةِ") == normalize("عقد الصيانة")
    assert normalize("إدارة") == normalize("اداره")
    assert normalize("أمانة") == "امانه"
    assert normalize("مستشفى") == normalize("مستشفي")
    assert normalize("مسؤول") == normalize("مسوول")
    assert normalize("ـــعقـــد") == "عقد"


def test_digits_and_case():
    assert normalize("رقم ١٢٣") == "رقم 123"
    assert normalize("ABC Contract") == "abc contract"


def test_tokens_and_article():
    assert tokens("  العقد   الإيجار ") == ["العقد", "الايجار"]
    assert strip_al("العقد") == "عقد"
    assert strip_al("بالعقد") == "عقد"
    assert strip_al("ال") == "ال"
