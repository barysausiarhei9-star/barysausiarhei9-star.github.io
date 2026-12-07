"""Account for the Books catalog release in older publication comparisons."""

from tools import generate_publication as generator


BOOKS_PAIR = {"ru": "/kniga/", "en": "/en/book/"}
BOOKS_PATHS = set(BOOKS_PAIR.values())
BOOKS_URLS = {generator.SITE + path for path in BOOKS_PATHS}
BOOKS_EDITED_PAGES = BOOKS_PATHS | {"/help/", "/en/help/"}


def historical_catalog(catalog, previous):
    """Restore only the book page records, alternate pair and menu labels."""
    catalog["alternate_groups"] = [group for group in catalog["alternate_groups"]
                                   if group != BOOKS_PAIR]
    original_pages = {page["path"]: page for page in previous["pages"] if page["path"] in BOOKS_PATHS}
    catalog["pages"] = [original_pages.get(page["path"], page) for page in catalog["pages"]]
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
        test.assertEqual(historical_menu(current), old(name).replace(b"\r\n", b"\n"), name)


def without_books_records(data, key):
    changed_urls = {generator.SITE + path for path in BOOKS_EDITED_PAGES} if key == "pages" else BOOKS_URLS
    data[key] = [entry for entry in data[key] if entry.get("url", entry.get("id")) not in changed_urls]
    return data


def without_books_xml(tree, name):
    parent = tree.find("channel") if name == "feed.xml" else tree
    for node in list(parent):
        if (node.findtext("link") or node.findtext("{*}loc")) in BOOKS_URLS:
            parent.remove(node)
    return tree
