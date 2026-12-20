"""Account for the Books catalog release in older publication comparisons."""

from hashlib import sha256
import subprocess

from tools import generate_publication as generator
from search_visibility_history import (restore_before_author_copy, restore_historical_about_search,
                                       restore_pre_refresh_html, restore_pre_refresh_title)


BOOKS_PAIR = {"ru": "/kniga/", "en": "/en/book/"}
BOOKS_PATHS = set(BOOKS_PAIR.values())
SELECTED_PROSE_PAIR = {language: path + "lunnoyu-dorozhkoy/" for language, path in BOOKS_PAIR.items()}
SELECTED_PROSE_PATHS = set(SELECTED_PROSE_PAIR.values())
POETRY_BOOK_PATH = "/kniga/zemlya-moey-dushi/"
COLLECTION_PATHS = SELECTED_PROSE_PATHS | {POETRY_BOOK_PATH}
BOOKS_URLS = {generator.SITE + path for path in BOOKS_PATHS | COLLECTION_PATHS}
BOOKS_EDITED_PAGES = BOOKS_PATHS | {"/help/", "/en/help/"}

NOVEL_SUPPLEMENT = "/proza/pereborsh/lyudi-i-pingviny/"
NOVEL_ADDITIONS = {NOVEL_SUPPLEMENT, "/proza/pereborsh/flashback/"}
PRE_FLASHBACK = "b86abc7f8fd4d2d1af5de3a116c17300bf84144d"
FLASHBACK_HTML_SHA256 = {'proza/pereborsh/index.html': '99c905c955ce89f1185942f7653353120856258e5827b0cd6474fbf267a6b1d0', 'proza/pereborsh/glava-18/index.html': 'bd8e9bf65d82c765f5c952f131bd7de548c8bc5a7faefe8cf80df2a59377e733'}
PRE_SUPPLEMENT = "63de543831d80f9c5450916b1be1db2be3f9019a"
SUPPLEMENT_HTML_SHA256 = {'index.html': '57d61f0fe046fb87a713a6f1fc7dc86e897c02236a4b85acc241c8f099ec2b60', 'proza/pereborsh/index.html': '786dcce80112f7914d5457f541c950c98f38cdd61cb8280e5c1da2994a0b9985', 'proza/pereborsh/glava-17/index.html': '08172b51f2b549024d2bd7b1ba9097c74dd74433418d9ea9f52a071704b38744', 'proza/pereborsh/glava-18/index.html': '27ab428478e6949f0d4b968bc2490e8f8b539efa1a207d38d937a55375b0a8df'}


def restore_pre_supplement_html(name, current):
    # Reverse only the four exact reviewed pages, leaving unrelated edits detectable.
    if sha256(current).hexdigest() == FLASHBACK_HTML_SHA256.get(name):
        current = subprocess.check_output(
            ["git", "show", PRE_FLASHBACK + ":" + name], cwd=generator.ROOT
        ).replace(b"\r\n", b"\n")
    if sha256(current).hexdigest() == SUPPLEMENT_HTML_SHA256.get(name):
        return subprocess.check_output(
            ["git", "show", PRE_SUPPLEMENT + ":" + name], cwd=generator.ROOT
        ).replace(b"\r\n", b"\n")
    return current



def historical_catalog(catalog, previous):
    """Restore the book records, alternate groups and menu labels for historical comparisons."""
    catalog["alternate_groups"] = [group for group in catalog["alternate_groups"]
                                   if group not in (BOOKS_PAIR, SELECTED_PROSE_PAIR)]
    original_pages = {page["path"]: page for page in previous["pages"] if page["path"] in BOOKS_PATHS}
    catalog["pages"] = [original_pages.get(page["path"], page) for page in catalog["pages"]
                        if page["path"] not in COLLECTION_PATHS | NOVEL_ADDITIONS]
    for page in catalog["pages"]:
        restore_pre_refresh_title(page)
    catalog["works"]["items"] = [work for work in catalog["works"]["items"]
                                 if work["path"] not in COLLECTION_PATHS]
    for work in catalog["works"]["items"]:
        if work["path"] == "/proza/pereborsh/":
            work["parts"] = [part for part in work["parts"] if part not in NOVEL_ADDITIONS]
    original_book = next(item for item in previous["navigation"]["items"] if item["id"] == "book")
    book = next(item for item in catalog["navigation"]["items"] if item["id"] == "book")
    book["labels"] = original_book["labels"]
    return catalog


def historical_menu(source):
    start = source.index(generator.NAV_START)
    end = source.index(generator.NAV_END, start)
    menu = source[start:end]
    menu = menu.replace('<a href="/kniga/">Книги</a>'.encode(), '<a href="/kniga/">Книга</a>'.encode())
    menu = menu.replace(b'<a href="/en/book/">Books</a>', b'<a href="/en/book/">Book</a>')
    return source[:start] + menu + source[end:]


def assert_historical_authored_pages(test, names, old):
    for name in names:
        if "/" + name.removesuffix("index.html") in BOOKS_EDITED_PAGES:
            continue
        current = (generator.ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        current = restore_pre_supplement_html(name, current)
        test.assertEqual(historical_menu(restore_pre_refresh_html(name, restore_before_author_copy(name, current))), old(name).replace(b"\r\n", b"\n"), name)


def without_books_records(data, key):
    changed_urls = ({generator.SITE + path for path in BOOKS_EDITED_PAGES | COLLECTION_PATHS}
                    if key == "pages" else BOOKS_URLS)
    changed_urls = changed_urls | {generator.SITE + p for p in NOVEL_ADDITIONS}
    data[key] = [entry for entry in data[key] if entry.get("url", entry.get("id")) not in changed_urls]
    for entry in data[key]:
        restore_pre_refresh_title(entry, "url" if key == "pages" else "id")
        restore_historical_about_search(entry)
    return data


def without_books_xml(tree, name):
    parent = tree.find("channel") if name == "feed.xml" else tree
    for node in list(parent):
        if (node.findtext("link") or node.findtext("{*}loc")) in BOOKS_URLS | {generator.SITE + p for p in NOVEL_ADDITIONS}:
            parent.remove(node)
    return tree
