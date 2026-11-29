"""The user guide's translations (frontend/help/<lang>/) keep up with the English pages: same pages, same
headings, code blocks, tables and links - so a page changed in English and forgotten in a translation fails here."""
import os
import re

import pytest

HELP = os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "help")
LANGS = ["de", "fr", "es", "nl"]
PAGES = sorted(f for f in os.listdir(HELP) if f.endswith(".md"))


def shape(md: str) -> dict:
    code = re.findall(r"```.*?```", md, re.S)
    rest = re.sub(r"```.*?```", "", md, flags=re.S)
    return {"headings": [len(m) for m in re.findall(r"^(#+) ", rest, re.M)],
            "code": code,                                              # (commands stay as they are)
            "table rows": len(re.findall(r"^\s*\|", rest, re.M)),
            "links": sorted(re.findall(r"\]\(([^)]+)\)", rest)),
            "inline code": sorted(re.findall(r"`([^`\n]+)`", rest))}


@pytest.mark.parametrize("lang", LANGS)
def test_same_pages(lang):
    assert sorted(f for f in os.listdir(os.path.join(HELP, lang)) if f.endswith(".md")) == PAGES


@pytest.mark.parametrize("lang,page", [(lang, page) for lang in LANGS for page in PAGES])
def test_same_shape(lang, page):
    en = shape(open(os.path.join(HELP, page)).read())
    tr = shape(open(os.path.join(HELP, lang, page)).read())
    for k in en:
        assert tr[k] == en[k], f"{lang}/{page}: {k} differ from the English page"
