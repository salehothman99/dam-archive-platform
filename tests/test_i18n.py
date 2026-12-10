import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))


def test_every_ui_string_has_english():
    from i18n_strings import collect
    from app.translations import EN
    missing = sorted(collect() - set(EN))
    assert not missing, missing
