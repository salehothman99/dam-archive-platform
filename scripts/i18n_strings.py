"""List Arabic UI strings that have no English translation yet (used by tests too)."""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")
PAT = re.compile(r"""_\(\s*(["'])(.+?)\1""")


def collect():
    found = set()
    for base, _d, files in os.walk(ROOT):
        for f in files:
            if f.endswith((".html", ".py")):
                txt = open(os.path.join(base, f), encoding="utf-8").read()
                found.update(m.group(2) for m in PAT.finditer(txt) if re.search("[؀-ۿ]", m.group(2)))
    sys.path.insert(0, os.path.join(ROOT, ".."))
    from app.i18n import ACCESS_LABELS, ACTION_LABELS, ROLE_LABELS
    for d in (ACCESS_LABELS, ACTION_LABELS, ROLE_LABELS):
        found.update(d.values())
    return found


if __name__ == "__main__":
    from app.translations import EN
    for s in sorted(collect() - set(EN)):
        print(s)
