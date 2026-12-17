"""Undo only the reviewed author/discovery refresh in older publication comparisons."""

from hashlib import sha256
import subprocess
from tools import generate_publication as generator

PRE_REFRESH = 'fcb83ca733ee079baddf853fd4d519563cf83714'
TITLE_CHANGES = {
    '/': ('Кошка Шрёдингера | Елена Березина', 'Кошка Шрёдингера'),
    '/kniga/': ('Книги Елены Березиной | Кошка Шрёдингера', 'Книги — Кошка Шрёдингера'),
    '/poeziya/': ('Стихи Елены Березиной | Кошка Шрёдингера', 'Поэзия — Кошка Шредингера'),
    '/en/': ('Schrödinger’s Cat | Elena Berezina', 'Schrödinger’s Cat'),
    '/en/book/': ('Books by Elena Berezina | Schrödinger’s Cat', 'Books — Schrödinger’s Cat'),
    '/en/poetry/': ('Poetry by Elena Berezina | Schrödinger’s Cat', 'Poetry — Schrödinger’s Cat'),
    '/kniga/lunnoyu-dorozhkoy/': ('«Лунною дорожкой» — Елена Березина', '«Лунною дорожкой» — Кошка Шрёдингера'),
    '/en/book/lunnoyu-dorozhkoy/': ('Lunnoyu dorozhkoy — Elena Berezina', 'Lunnoyu dorozhkoy — Schrödinger’s Cat'),
}
REFRESHED_HTML_SHA256 = {
    'en/book/index.html': 'fa4fe980bf7030fca87203a35ff2e91a32ba12faa6d0610f7675ba0d0b6425f9',
    'en/book/lunnoyu-dorozhkoy/index.html': 'f44e1d944665e5d02c69f719d1443f02066ce283d0d6290a217935970d2bc030',
    'en/index.html': '3e455a98af005a3ecfec241f57016a7e9a6d05afe33114634216b4e641a3d152',
    'en/poetry/index.html': '844f33f7f708899afb1225fabf7b33305fec2a6d7a0d9c5b063aae51d75d3c18',
    'index.html': 'badcc7fe2f68797cf8cf22565b578a3bfe19aec442ebf734e27dbc6ef36c781b',
    'kniga/index.html': '572b1455ff6d4dc5abd70e115817b1c77ac3224dd6a6153dcb388b70623c328d',
    'kniga/lunnoyu-dorozhkoy/index.html': '33274b4e115f3e2fe2f32ab5518c28173c0723d2fb71cffe44bbb16a4928735f',
    'poeziya/index.html': '923051ae5e2926072c1405b875f4cbaedd754b91e9cba82444a08ef8251311bf',
    'proza/pereborsh/index.html': '9daa4cdb51a505ede7f28bafb519fd176ffcaea124f34eda2114b9581bf8a2e8',
}

def restore_pre_refresh_title(page, url_key="path"):
    path = page[url_key].removeprefix(generator.SITE)
    exact_change = TITLE_CHANGES.get(path)
    if exact_change is not None and page.get("title") == exact_change[0]:
        page["title"] = exact_change[1]


def restore_pre_refresh_html(filename, current):
    # A drop-in change to the page after the SEO pass must still fail
    # historical equality. Restore only these exact reviewed bytes.
    expected = REFRESHED_HTML_SHA256.get(filename)
    if expected is not None and sha256(current).hexdigest() == expected:
        return subprocess.check_output(
            ["git", "show", PRE_REFRESH + ":" + filename], cwd=generator.ROOT
        ).replace(b"\r\n", b"\n")
    return current


AUTHOR_COPY_CHANGES = {
    "index.html": ("<p class=\"book-author\">Елена Березина</p>",
                   "<p class=\"book-author\">Литературный сайт Елены Леонидовны Березиной</p>"),
    "en/index.html": ("<p class=\"book-author\">Elena Berezina</p>",
                      "<p class=\"book-author\">The literary website of Elena Berezina</p>"),
    "about/index.html": ('<div class="signature">Кошка Шрёдингера</div>',
                         '<div class="signature">Кошка Шрёдингера</div>\n        <p>Литературный сайт Елены Леонидовны Березиной.</p>'),
    "en/about/index.html": ('<div class="signature">Schrödinger’s Cat</div>',
                            '<div class="signature">Schrödinger’s Cat</div>\n        <p>The literary website of Elena Berezina.</p>'),
}


def restore_before_author_copy(filename, source):
    """Undo exactly the approved footer and four attribution edits."""
    import re
    language = "en" if filename.startswith("en/") else "ru"
    preexisting = filename in REFRESHED_HTML_SHA256
    footer = re.search(generator.SITE_FOOTER_PATTERN, source)
    if footer and not preexisting:
        notice = f'<div>{generator.AUTHOR_NOTICE[language]}</div>'.encode("utf-8")
        old_footer = re.sub(rb'(?m)^ +'+re.escape(notice)+rb'\r?\n', b'', footer.group(), count=1)
        if old_footer == footer.group():
            old_footer = old_footer.replace(notice+b"</div>", b"</div>", 1)
        candidate = source[:footer.start()] + old_footer + source[footer.end():]
        if generator.with_author_notice(candidate, language) == source:
            source = candidate
    if filename in AUTHOR_COPY_CHANGES:
        old, new = AUTHOR_COPY_CHANGES[filename]
        source = source.replace(new.encode("utf-8"), old.encode("utf-8"), 1)
    return source


def restore_historical_about_search(record):
    endings = {generator.SITE + "/about/": " Литературный сайт Елены Леонидовны Березиной.",
               generator.SITE + "/en/about/": " The literary website of Elena Berezina."}
    suffix = endings.get(record.get("url"))
    if suffix and "text" in record:
        record["text"] = record["text"].removesuffix(suffix)
