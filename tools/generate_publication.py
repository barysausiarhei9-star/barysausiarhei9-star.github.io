"""Validate reviewed publication metadata; write only with explicit --write."""

import argparse
import json
import re
import sys
import zlib
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZIP_STORED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ("sitemap.xml", "api/agent-feed/v1.json", "feed.xml", "assets/search-index.json",
           "assets/search-index-en.json")
WORK_ROUTES = {"ru": "/works/", "en": "/en/works/"}
WORK_OUTPUTS = tuple(path.lstrip("/") + "index.html" for path in WORK_ROUTES.values())
NAV_START = b"<!-- site-nav:start -->"
NAV_END = b"<!-- site-nav:end -->"
BEACON_URL = "https://static.cloudflareinsights.com/beacon.min.js"
BEACON_TOKEN = "6c1d21ba580d43d59bf01f1b9c440f4f"
BEACON = ('<!-- Cloudflare Web Analytics -->\n'
          f'<script type="module" src="{BEACON_URL}" '
          f'data-cf-beacon=\'{{"token":"{BEACON_TOKEN}"}}\'></script>\n'
          '<!-- End Cloudflare Web Analytics -->\n').encode("utf-8")
SITE = "https://schrodingercat.org"
SCHEMA_URL = SITE + "/api/agent-feed/v1.schema.json"
VOID = set("area base br col embed hr img input link meta param source track wbr".split())


class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def fields(value, required, optional=()):
    require(isinstance(value, dict), "expected an object")
    require(set(required) <= value.keys() <= set(required) | set(optional),
            "missing or unknown fields: " + repr(list(value)))


def text(value):
    require(isinstance(value, str) and value.strip(), "expected nonempty text")
    require(all(c in "\t\n\r" or ord(c) >= 32 for c in value), "invalid text control character")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key: " + key)
        result[key] = value
    return result


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object,
                      parse_constant=lambda value: require(False, "invalid JSON constant: " + value))


def page_path(value):
    require(isinstance(value, str) and re.fullmatch(r"/(?:[a-z0-9-]+/)*", value),
            "invalid page path: " + repr(value))
    return value


def local_file(root, relative):
    path = root / relative
    require(path.resolve().is_relative_to(root.resolve()), "file escapes repository: " + relative)
    require(path.is_file(), "missing file: " + relative)
    return path


class PageHTML(HTMLParser):
    """Inspect existing HTML evidence, without deriving publication metadata."""

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.tags = []
        self.title = []
        self.body_text = []
        self.scripts = []
        self.script = None
        self.feed(source)
        self.close()
        require(not self.stack, "unclosed HTML tags")

    def handle_starttag(self, tag, attrs):
        require(len(dict(attrs)) == len(attrs), "duplicate HTML attribute")
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if tag == "script":
            self.script = []
            if attrs.get("type") == "application/ld+json":
                self.scripts.append(self.script)
        if tag not in VOID:
            self.stack.append((tag, attrs))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        require(self.stack and self.stack[-1][0] == tag, "unbalanced HTML tag: " + tag)
        self.stack.pop()
        if tag == "script":
            self.script = None

    def handle_data(self, data):
        names = [tag for tag, _ in self.stack]
        if "title" in names:
            self.title.append(data)
        if self.script is not None:
            self.script.append(data)
        excluded = any(tag in {"h1", "script", "style", "nav"} or
                       (tag == "a" and "back" in attrs.get("class", "").split())
                       for tag, attrs in self.stack)
        if "main" in names and not excluded:
            self.body_text.append(data)

    def matching(self, tag):
        return [attrs for name, attrs in self.tags if name == tag]


def validate_html(root, page, source=None):
    html = PageHTML(source if source is not None else
                    local_file(root, page["path"].lstrip("/") + "index.html").read_text(encoding="utf-8"))
    require(len(html.matching("html")) == 1 and
            html.matching("html")[0].get("lang") == page["language"],
            "HTML language mismatch: " + page["path"])
    require(len(html.matching("title")) == 1 and "".join(html.title) == page["title"],
            "HTML title mismatch: " + page["path"])
    require(len(html.matching("main")) == 1, "missing main content: " + page["path"])
    if page["text_availability"] == "heading_only":
        require(html.matching("h1"), "placeholder heading missing: " + page["path"])
    require(not html.matching("base"), "HTML base URL is unsupported")
    for link in html.matching("link"):
        if "canonical" in link.get("rel", "").split():
            require(link.get("href") == SITE + page["path"], "HTML canonical mismatch")
    has_text = bool("".join(html.body_text).strip())
    require(has_text == (page["text_availability"] == "html_text"),
            "main text availability mismatch: " + page["path"])
    return html


def matches_book_encoding(html, resource):
    books = [json.loads("".join(script), object_pairs_hook=unique_object)
             for script in html.scripts]
    for book in books:
        if (not isinstance(book, dict) or book.get("@type") != "Book"
                or book.get("name") != resource["title"]
                or book.get("inLanguage") != resource["language"]):
            continue
        encodings = book.get("encoding")
        if isinstance(encodings, dict):
            encodings = [encodings]
        if isinstance(encodings, list) and any(
                isinstance(encoding, dict)
                and encoding.get("contentUrl") == resource["url"]
                and encoding.get("encodingFormat") == resource["content_type"]
                for encoding in encodings):
            return True
    return False


def validate_resource(root, page, resource, html):
    require(resource["id"] == resource["url"], "resource ID must equal URL")
    relative = resource["url"].removeprefix(SITE + "/")
    require(resource["url"].startswith(SITE + "/assets/") and
            re.fullmatch(r"assets/[a-z0-9/-]+\.(pdf|png|epub)", relative), "invalid resource URL")
    file = local_file(root, relative)
    danish_ebook = resource["language"] == "da" and resource["content_type"] in (
        "application/pdf", "application/epub+zip")
    require(resource["language"] == page["language"] or danish_ebook, "resource language mismatch")
    if danish_ebook:
        require(any(urljoin(SITE + page["path"], a.get("href", "")) == resource["url"]
                    and a.get("type") == resource["content_type"] and a.get("hreflang") == "da"
                    for a in html.matching("a")), "missing Danish edition link")
    if resource["content_type"] == "image/png":
        with file.open("rb") as stream:
            require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "invalid PNG signature")
        require(relative.endswith(".png"), "PNG extension mismatch")
        require(any(urljoin(SITE + page["path"], img.get("src", "")) == resource["url"]
                    and img.get("alt") == resource["title"] for img in html.matching("img")),
                "PNG link/alt mismatch")
    elif resource["content_type"] == "application/pdf":
        with file.open("rb") as stream:
            require(stream.read(5) == b"%PDF-", "invalid PDF signature")
        require(relative.endswith(".pdf"), "PDF extension mismatch")
        require(any(urljoin(SITE + page["path"], a.get("href", "")) == resource["url"]
                    and a.get("type") == "application/pdf" for a in html.matching("a")),
                "missing typed PDF link")
        require(matches_book_encoding(html, resource), "PDF Book metadata mismatch")
    elif resource["content_type"] == "application/epub+zip":
        require(relative.endswith(".epub"), "EPUB extension mismatch")
        with file.open("rb") as stream:
            header = stream.read(10)
        require(header[:4] == b"PK\x03\x04" and header[8:10] == b"\x00\x00",
                "EPUB must start with an uncompressed ZIP member")
        try:
            with ZipFile(file) as archive:
                members = archive.infolist()
                require(members and members[0].filename == "mimetype" and
                        members[0].header_offset == 0 and
                        members[0].compress_type == ZIP_STORED,
                        "EPUB mimetype must be first and uncompressed")
                require(len({member.filename for member in members}) == len(members),
                        "duplicate EPUB archive member")
                require(archive.read("mimetype") == b"application/epub+zip",
                        "invalid EPUB mimetype")
                require(archive.testzip() is None, "corrupt EPUB archive member")
                container = ET.fromstring(archive.read("META-INF/container.xml"))
                namespace = "{urn:oasis:names:tc:opendocument:xmlns:container}"
                require(container.tag == namespace + "container", "invalid EPUB container")
                rootfiles = container.findall(namespace + "rootfiles/" + namespace + "rootfile")
                require(rootfiles, "missing EPUB rootfile")
                for rootfile in rootfiles:
                    package_path = rootfile.get("full-path", "")
                    require(rootfile.get("media-type") == "application/oebps-package+xml" and
                            not package_path.startswith("/") and
                            not any(c in package_path for c in "\\:") and
                            all(part not in ("", ".", "..") for part in package_path.split("/")),
                            "invalid EPUB package path/type")
                    package = ET.fromstring(archive.read(package_path))
                    require(package.tag == "{http://www.idpf.org/2007/opf}package",
                            "invalid EPUB OPF package")
        except (BadZipFile, KeyError, ET.ParseError, RuntimeError, zlib.error) as error:
            raise Invalid("invalid EPUB archive/package: " + str(error)) from error
        require(any(urljoin(SITE + page["path"], a.get("href", "")) == resource["url"]
                    and a.get("type") == "application/epub+zip" for a in html.matching("a")),
                "missing typed EPUB link")
        require(matches_book_encoding(html, resource), "EPUB Book metadata mismatch")
    else:
        raise Invalid("unsupported resource content type: " + str(resource["content_type"]))


def validate_works(catalog, html_pages, alternates):
    """Validate optional discovery metadata without changing publication outputs."""
    if "works" not in catalog:
        return
    works = catalog["works"]
    fields(works, ("version", "items", "excluded_content"))
    require(type(works["version"]) is int and works["version"] == 1,
            "unsupported works version")
    require(isinstance(works["items"], list) and works["items"],
            "works items must be a nonempty ordered array")
    require(isinstance(works["excluded_content"], list), "excluded_content must be an array")
    pages = {p["path"]: p for p in catalog["pages"]}
    roles = {}

    def reference(value):
        page_path(value)
        require(value in pages, "unregistered works reference: " + value)
        require(value not in WORK_ROUTES.values(), "discovery page cannot be a work reference")
        return value

    def versions(value):
        return list(alternates[value].values()) if value in alternates else [value]

    def claim(value, role):
        require(value not in roles, "duplicate/conflicting works role: " + value)
        roles[value] = role

    # Claim every principal version first, so parts can never be other roots,
    # their translations, or members of a cycle, regardless of item order.
    for work in works["items"]:
        fields(work, ("path", "type"), ("parts",))
        principal = reference(work["path"])
        require(work["type"] in ("book", "novel", "poem", "article"), "invalid work type")
        if "parts" in work:
            require(work["type"] in ("book", "novel") and
                    isinstance(work["parts"], list) and work["parts"],
                    "parts require a book/novel and a nonempty ordered array")
        for variant in versions(principal):
            page = pages[variant]
            require(page["page_type"] in ("content", "section_index"),
                    "invalid principal page classification: " + variant)
            if work["type"] in ("poem", "article"):
                require(page["page_type"] == "content", "poem/article must be content: " + variant)
            elif page["page_type"] == "section_index":
                require(work.get("parts") or any(r["content_type"] == "application/pdf"
                        for r in page.get("resources", [])),
                        "book/novel index lacks parts or PDF: " + variant)
            claim(variant, "principal")

    for work in works["items"]:
        principal = work["path"]
        parts = work.get("parts", [])
        parent_languages = {pages[p]["language"] for p in versions(principal)}
        for part in parts:
            reference(part)
            require(pages[part]["language"] == pages[principal]["language"],
                    "primary part language differs from principal: " + part)
            for variant in versions(part):
                require(pages[variant]["page_type"] == "content", "part must be content: " + variant)
                require(pages[variant]["language"] in parent_languages,
                        "part language has no parent version: " + variant)
                claim(variant, "part")
        # Match each parent's language to its ordered part versions. Fallback
        # links never establish a translation or a parent/child relationship.
        for parent in versions(principal):
            expected = []
            for part in parts:
                matches = [p for p in versions(part)
                           if pages[p]["language"] == pages[parent]["language"]]
                require(len(matches) == 1, "part has no matching parent-language version: " + part)
                expected.append(SITE + matches[0])
            expected_set = set(expected)
            actual = []
            for link in html_pages[parent].matching("a"):
                target = urljoin(SITE + parent, link.get("href", "")).split("#", 1)[0]
                if target in expected_set and target not in actual:
                    actual.append(target)
            require(actual == expected, "parts links/order disagree with parent: " + parent)

    for excluded in works["excluded_content"]:
        reference(excluded)
        require(pages[excluded]["page_type"] == "content", "excluded page must be content: " + excluded)
        claim(excluded, "excluded")
    missing = [p for p, page in pages.items() if page["page_type"] == "content" and p not in roles]
    require(not missing, "unclassified content pages: " + repr(missing))


def validate_navigation(catalog):
    """Validate the optional contract; page migration remains inactive in A3.3.1."""
    if "navigation" not in catalog:
        return
    navigation = catalog["navigation"]
    fields(navigation, ("version", "aria_label", "items"))
    require(type(navigation["version"]) is int and navigation["version"] == 1,
            "unsupported navigation version")
    fields(navigation["aria_label"], ("ru", "en"))
    require(isinstance(navigation["items"], list) and navigation["items"],
            "navigation items must be a nonempty ordered array")
    pages = {p["path"]: p for p in catalog["pages"]}
    ids, targets = set(), {"ru": set(), "en": set()}

    def label(value):
        text(value)
        require(value == value.strip() and len(value.splitlines()) == 1 and
                not any(c in "\r\n\t\x7f" for c in value),
                "navigation labels must be trimmed single-line text")

    def reference(value, language):
        page_path(value)
        require(value in pages and pages[value]["language"] == language,
                "navigation target must be registered in its language: " + value)

    for value in navigation["aria_label"].values():
        label(value)
    for item in navigation["items"]:
        fields(item, ("id", "labels", "targets", "match"), ("active_pages",))
        require(isinstance(item["id"], str) and re.fullmatch(r"[a-z][a-z0-9-]*", item["id"]),
                "invalid navigation item ID")
        require(item["id"] not in ids, "duplicate navigation item ID")
        ids.add(item["id"])
        fields(item["labels"], ("ru", "en"))
        fields(item["targets"], ("ru", "en"))
        require(item["match"] in ("exact", "section"), "invalid navigation match mode")
        for language in ("ru", "en"):
            label(item["labels"][language])
            target = item["targets"][language]
            reference(target, language)
            require(target not in targets[language], "duplicate navigation target: " + target)
            targets[language].add(target)
            require(item["match"] != "section" or target not in ("/", "/en/"),
                    "language home must use exact navigation matching")

    exceptions = {"ru": set(), "en": set()}
    for item in navigation["items"]:
        if "active_pages" not in item:
            continue
        fields(item["active_pages"], ("ru", "en"))
        for language, paths in item["active_pages"].items():
            require(isinstance(paths, list), "navigation active_pages must be arrays")
            for path in paths:
                reference(path, language)
                require(path not in targets[language], "active exception shadows a menu destination")
                require(path not in exceptions[language], "duplicate navigation active-page exception")
                exceptions[language].add(path)


def render_navigation(catalog, path):
    """Pure shared renderer for registered authored and generated page menus."""
    validate_navigation(catalog)
    require("navigation" in catalog, "navigation rendering requires navigation metadata")
    page_path(path)
    pages = {p["path"]: p for p in catalog["pages"]}
    require(path in pages, "unregistered navigation context: " + path)
    language = pages[path]["language"]
    require(language in ("ru", "en"), "unsupported navigation language")
    navigation = catalog["navigation"]
    items = navigation["items"]
    selected = next((item for item in items
                     if path in item.get("active_pages", {}).get(language, [])), None)
    if selected is None:
        selected = next((item for item in items if item["targets"][language] == path), None)
    if selected is None:
        candidates = [item for item in items if item["match"] == "section"
                      and path.startswith(item["targets"][language])]
        selected = max(candidates, key=lambda item: len(item["targets"][language]), default=None)
    lines = ['<nav class="site-nav" aria-label="' + escape(navigation["aria_label"][language]) + '">']
    for item in items:
        target = item["targets"][language]
        current = ''
        if item is selected:
            current = ' aria-current="' + ('page' if target == path else 'location') + '"'
        lines.append(f'  <a href="{escape(target)}"{current}>{escape(item["labels"][language])}</a>')
    lines.append('</nav>')
    return ("\n".join(lines) + "\n").encode("utf-8")


class _NavigationMarkup(PageHTML):
    """Owned markup is one named nav with direct, text-only anchors."""

    def __init__(self, source):
        self.labels = []
        super().__init__(source)

    def handle_starttag(self, tag, attrs):
        require((tag == "nav" and not self.stack) or
                (tag == "a" and self.stack and self.stack[-1][0] == "nav"),
                "owned navigation may contain only one nav and direct anchors")
        if tag == "a":
            self.labels.append("")
        super().handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] == "a":
            self.labels[-1] += data
        else:
            require(not data.strip(), "text outside owned navigation anchors")

    def handle_comment(self, data):
        raise Invalid("comments inside owned navigation markup")

    def handle_decl(self, decl):
        raise Invalid("declarations inside owned navigation markup")

    def unknown_decl(self, data):
        raise Invalid("unknown declarations inside owned navigation markup")

    def handle_pi(self, data):
        raise Invalid("processing instructions inside owned navigation markup")


def _validate_navigation_markup(source):
    html = _NavigationMarkup(source)
    navs = html.matching("nav")
    require(len(navs) == 1, "owned region must contain exactly one navigation")
    fields(navs[0], ("class", "aria-label"))
    require(navs[0]["class"] == "site-nav", "owned region must contain site-nav")
    text(navs[0]["aria-label"])
    links = html.matching("a")
    require(links and all(s.strip() for s in html.labels), "owned navigation requires named links")
    targets = set()
    for link in links:
        fields(link, ("href",), ("aria-current",))
        page_path(link["href"])
        require(link["href"] not in targets, "duplicate owned navigation link")
        targets.add(link["href"])
        require("aria-current" not in link or link["aria-current"] in ("page", "location"),
                "invalid owned navigation active state")
    require(sum("aria-current" in a for a in links) <= 1, "multiple owned navigation active states")


class _NavigationRegionHTML(PageHTML):
    def __init__(self, source):
        self.boundaries = []
        super().__init__(source)

    def handle_comment(self, data):
        if data not in (" site-nav:start ", " site-nav:end "):
            return
        tags = [tag for tag, _ in self.stack]
        require("header" in tags and not any(t in tags for t in ("nav", "main", "script", "style", "template", "noscript")),
                "owned navigation markers must be in the header outside navigation")
        self.boundaries.append((data, self.stack.copy()))


def replace_navigation_region(source, replacement):
    """Pure byte splice; never discovers regions, serializes a page, or writes files."""
    require(isinstance(source, bytes) and isinstance(replacement, bytes), "navigation replacement requires bytes")
    require(source.count(NAV_START) == 1 and source.count(NAV_END) == 1,
            "expected exactly one owned navigation marker pair")
    begin = source.index(NAV_START) + len(NAV_START)
    end = source.index(NAV_END)
    require(begin <= end, "reversed owned navigation markers")
    document = _NavigationRegionHTML(source.decode("utf-8"))
    require(len(document.boundaries) == 2 and
            [b[0] for b in document.boundaries] == [" site-nav:start ", " site-nav:end "] and
            document.boundaries[0][1] == document.boundaries[1][1],
            "owned navigation markers must be real comments in the same header context")
    require(sum("site-nav" in a.get("class", "").split() for a in document.matching("nav")) == 1,
            "page must contain exactly one primary navigation")
    _validate_navigation_markup(source[begin:end].decode("utf-8"))
    require(replacement.endswith(b"\n") and b"\r" not in replacement,
            "replacement must use canonical LF with a final newline")
    _validate_navigation_markup(replacement.decode("utf-8"))
    return source[:begin] + b"\n" + replacement + source[end:]


class _AnalyticsHTML(PageHTML):
    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script" and ("cloudflareinsights.com" in attributes.get("src", "") or
                                "data-cf-beacon" in attributes):
            parents = [name for name, _ in self.stack]
            require("body" in parents and not {"template", "noscript"}.intersection(parents),
                    "Cloudflare beacon must be active in body")
        super().handle_starttag(tag, attrs)


def with_analytics(source):
    """Preserve page bytes; append the supplied beacon or reject ambiguous tracking."""
    html = _AnalyticsHTML(source.decode("utf-8"))
    scripts = [attrs for attrs in html.matching("script")
               if "cloudflareinsights.com" in attrs.get("src", "") or "data-cf-beacon" in attrs]
    if scripts:
        require(len(scripts) == 1 and scripts[0] == {
            "type": "module", "src": BEACON_URL,
            "data-cf-beacon": json.dumps({"token": BEACON_TOKEN}, separators=(",", ":"))},
            "invalid or duplicate Cloudflare beacon")
        require(source.count(BEACON_URL.encode()) == 1, "ambiguous Cloudflare beacon")
        return source
    require(BEACON_URL.encode() not in source and b"data-cf-beacon" not in source,
            "inactive or malformed Cloudflare beacon")
    require(len(html.matching("body")) == 1 and source.count(b"</body>") == 1,
            "analytics requires one body closing tag")
    newline = b"\r\n" if b"\r\n" in source else b"\n"
    return source.replace(b"</body>", BEACON.replace(b"\n", newline) + b"</body>")


AUTHOR_NOTICE = {
    "ru": "© Елена Березина. Авторские тексты.",
    "en": "© Elena Berezina. Original literary texts.",
}
SITE_FOOTER_PATTERN = rb'<footer class="site-footer">[\s\S]*?</footer>'


def with_author_notice(source, language):
    """Update only the standard static footer, preserving all other page bytes."""
    footers = list(re.finditer(SITE_FOOTER_PATTERN, source))
    if not footers:  # HTML without a site footer (e.g. validation fixtures).
        return source
    require(len(footers) == 1, "expected one site footer")
    footer = footers[0].group()
    notice = f'<div>{AUTHOR_NOTICE[language]}</div>'.encode("utf-8")
    if notice in footer:
        require(footer.count(notice) == 1, "duplicate author notice")
        return source
    require(not any(text.encode("utf-8") in footer for text in AUTHOR_NOTICE.values()),
            "unexpected author notice in site footer")
    pos = footer.rfind(b"</div>")
    require(b'<div class="wrap">' in footer and pos >= 0, "missing site footer wrapper")
    before = footer[:pos]
    indent = re.search(rb'(\r?\n)( +)$', before)
    if indent:
        newline, spaces = indent.groups()
        before = before[:indent.start()] + newline + spaces + b"  " + notice + newline + spaces
    else:
        before += notice
    return source[:footers[0].start()] + before + footer[pos:] + source[footers[0].end():]


def registered_work_routes(catalog):
    """Only the explicitly registered RU/EN pair enables generated HTML."""
    pages = {p["path"]: p for p in catalog["pages"]}
    registered = set(WORK_ROUTES.values()) & pages.keys()
    if not registered:
        return set()
    require(registered == set(WORK_ROUTES.values()), "register both works catalog routes")
    require("works" in catalog, "registered works catalogs require works metadata")
    require(isinstance(catalog["alternate_groups"], list), "alternate_groups must be an array")
    require(WORK_ROUTES in catalog["alternate_groups"], "works catalogs require their explicit RU/EN group")
    for language, path in WORK_ROUTES.items():
        page = pages[path]
        require(page["language"] == language and page["page_type"] == "section_index"
                and page["text_availability"] == "html_text" and page["rss"] is False
                and "resources" not in page, "invalid works catalog registration: " + path)
    return registered


def render_work_pages(catalog, alternates):
    """Render only validated metadata; never read listings from generated HTML."""
    if not registered_work_routes(catalog):
        return {}
    pages = {p["path"]: p for p in catalog["pages"]}
    output = {}
    for language, route in WORK_ROUTES.items():
        ru = language == "ru"
        brand = "Кошка Шрёдингера" if ru else "Schrödinger’s Cat"
        heading = "Все произведения" if ru else "All works"
        categories = (("book", "books", "Книги" if ru else "Books"),
                      ("novel", "prose", "Проза" if ru else "Prose"),
                      ("poem", "poetry", "Поэзия" if ru else "Poetry"),
                      ("article", "articles", "Статьи" if ru else "Articles"))
        navigation = (("/", "Главная"), ("/articles/", "Статьи"), ("/kniga/", "Книги"),
                      ("/proza/", "Проза"), ("/poeziya/", "Поэзия"), ("/about/", "О проекте"),
                      ("/search/", "Поиск")) if ru else (
                      ("/en/", "Home"), ("/en/articles/", "Articles"), ("/en/book/", "Books"),
                      ("/en/prose/", "Prose"), ("/en/poetry/", "Poetry"),
                      ("/en/about/", "About"), ("/en/search/", "Search"))
        lines = ['<!DOCTYPE html>', '<!-- Generated by tools/generate_publication.py; do not edit. -->',
                 f'<html lang="{language}">', '<head>', '  <meta charset="UTF-8" />',
                 '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />',
                 f'  <title>{escape(pages[route]["title"])}</title>',
                 f'  <link rel="canonical" href="{SITE + route}" />']
        description = ("Книги, проза, поэзия и статьи: русские оригиналы и доступные переводы. "
                       "Язык указан под названием." if ru else
                       "Books, prose, poetry and articles: Russian originals and English translations where available. "
                       "Untranslated works are marked Russian only.")
        image = SITE + "/assets/images/cat-atom-logo.png"
        image_alt = ("Оригинальный логотип: кошка с атомной орбитой" if ru else
                     "Original logo: a cat with an atomic orbit")
        lines.append(f'  <meta name="description" content="{escape(description)}" />')
        og = {"title": pages[route]["title"], "description": description, "url": SITE + route,
              "type": "website", "site_name": brand, "locale": "ru_RU" if ru else "en_US",
              "image": image, "image:type": "image/png", "image:width": "256",
              "image:height": "256", "image:alt": image_alt}
        twitter = {"card": "summary_large_image", "title": pages[route]["title"],
                   "description": description, "image": image, "image:alt": image_alt}
        for prefix, values, attribute in (("og", og, "property"), ("twitter", twitter, "name")):
            lines.extend(f'  <meta {attribute}="{prefix}:{key}" content="{escape(value)}" />'
                         for key, value in values.items())
        lines.extend(f'  <link rel="alternate" hreflang="{lang}" href="{SITE + path}" />'
                     for lang, path in WORK_ROUTES.items())
        lines.extend(['  <link rel="stylesheet" href="/assets/style.css" />', '</head>',
                      '<body class="reading-page works-catalog">', '  <header class="site-header">',
                      '    <div class="wrap header-row">', f'      <div class="wordmark">{brand}</div>'])
        if "navigation" in catalog:
            lines.append('      ' + NAV_START.decode("ascii"))
            lines.extend('      ' + line for line in render_navigation(catalog, route).decode("utf-8").splitlines())
            lines.append('      ' + NAV_END.decode("ascii"))
        else:
            # Fallback for legacy catalogs without the optional contract.
            lines.append('      <nav class="site-nav" aria-label="' +
                         ('Основная навигация' if ru else 'Main navigation') + '">')
            lines.extend(f'        <a href="{path}">{label}</a>' for path, label in navigation)
            lines.extend([f'        <a href="{route}" aria-current="page">{heading}</a>', '      </nav>'])
        lines.append('      <div class="languages" aria-label="' + ('Язык' if ru else 'Language') + '">')
        for lang, path in WORK_ROUTES.items():
            current = ' aria-current="page"' if lang == language else ''
            lines.append(f'        <a href="{path}" lang="{lang}" hreflang="{lang}"{current}>{lang.upper()}</a>')
        lines.extend(['      </div>', '    </div>', '  </header>', '  <main>',
                      '    <section class="hero-simple">', '      <div class="wrap">',
                      f'        <h1>{heading}</h1>', '        <p class="catalog-intro">' +
                      ('Всего произведений: ' if ru else 'Total works: ') +
                      str(len(catalog["works"]["items"])) + '. ' +
                      ('Русские оригиналы и доступные переводы; язык указан под названием.' if ru else
                       'English translations are linked where available. “Russian only” marks untranslated originals.') + '</p>',
                      '        <nav class="pagination" aria-label="' +
                      ('Разделы каталога' if ru else 'Catalog sections') + '">'])
        lines.extend(f'          <a class="back" href="#{anchor}">{label}</a>'
                     for _, anchor, label in categories)
        lines.extend(['        </nav>', '      </div>', '    </section>',
                      '    <div class="content">', '      <div class="wrap">'])
        for kind, anchor, label in categories:
            lines.extend([f'      <section class="home-section" aria-labelledby="{anchor}">',
                          f'        <h2 class="section-heading" id="{anchor}">{label}</h2>'])
            for work in catalog["works"]["items"]:
                if work["type"] != kind:
                    continue
                variants = alternates.get(work["path"], {pages[work["path"]]["language"]: work["path"]})
                primary = variants.get(language, work["path"])
                page = pages[primary]
                title = re.sub(r" — (?:Кошка Шр[её]дингера|Schrödinger[’']s Cat)$", "", page["title"])
                if kind == "book" and page["page_type"] == "section_index":
                    title = next((r["title"] for r in page.get("resources", [])
                                  if r["content_type"] == "application/pdf"), title)
                lines.extend([f'        <div class="item" data-work-path="{work["path"]}">',
                              f'          <h3><a href="{primary}" lang="{page["language"]}" '
                              f'hreflang="{page["language"]}">{escape(title)}</a></h3>',
                              '          <div class="work-languages">'])
                edition_languages = {resource["language"] for variant in variants.values()
                                     for resource in pages[variant].get("resources", [])}
                if kind == "book" and edition_languages == {"ru", "da"}:
                    label = "Русское и датское издания" if ru else "Russian and Danish editions"
                    lines.extend([f'            <span>{label}</span>', '          </div>', '        </div>'])
                    continue
                label = (("На русском" if page["language"] == "ru" else "На английском") if ru else
                         ("Russian" if page["language"] == "ru" else "English"))
                if not ru and len(variants) == 1:
                    label += " only"
                lines.append(f'            <span>{label}</span>')
                for lang, path in variants.items():
                    if path != primary:
                        label = (("Русская версия" if lang == "ru" else "Английская версия") if ru else
                                 ("Russian version" if lang == "ru" else "English version"))
                        lines.append(f'            <a class="work-language-link" data-translation="{lang}" '
                                     f'href="{path}" hreflang="{lang}">{label}</a>')
                lines.append('          </div>')
                lines.append('        </div>')
            lines.append('      </section>')
        lines.extend(['      </div>', '    </div>', '  </main>', '  <footer class="site-footer">',
                      f'    <div class="wrap">{brand}</div>', '  </footer>', '</body>', '</html>', ''])
        output[route.lstrip("/") + "index.html"] = with_analytics(with_author_notice("\n".join(lines).encode("utf-8"), language))
    return output


def article_route(language, number):
    return ("/en" if language == "en" else "") + "/articles/" + (
        f"page-{number}/" if number > 1 else "")


def is_article_listing(path):
    return re.fullmatch(r"/(?:en/)?articles/(?:page-[1-9][0-9]*/)?", path) is not None


def article_title(language, number):
    label, brand = (("Статьи", "Кошка Шредингера") if language == "ru" else
                    ("Articles", "Schrödinger’s Cat"))
    middle = (" — " + ("Страница" if language == "ru" else "Page") + f" {number}") if number > 1 else ""
    return label + middle + " — " + brand


def article_pairs(catalog):
    if "works" not in catalog:
        return []
    fields(catalog["works"], ("version", "items", "excluded_content"))
    require(isinstance(catalog["works"]["items"], list), "works items must be an array")
    pages = {p["path"]: p for p in catalog["pages"]}
    require(isinstance(catalog["alternate_groups"], list), "alternate_groups must be an array")
    for group in catalog["alternate_groups"]:
        fields(group, ("ru", "en"))
    groups = {g["ru"]: g for g in catalog["alternate_groups"]}
    require(len(groups) == len(catalog["alternate_groups"]), "overlapping alternate groups")
    pairs = []
    for work in catalog.get("works", {}).get("items", []):
        fields(work, ("path", "type"), ("parts",))
        page_path(work["path"])
        if work["type"] != "article" or not work["path"].startswith("/articles/"):
            continue
        path = work["path"]
        if path not in groups and path in pages and "listing_card" not in pages[path]:
            continue  # Unpaired publications remain outside the bilingual catalog.
        require(path in groups, "article requires an explicit RU/EN pair: " + path)
        pair = {}
        for language in ("ru", "en"):
            target = groups[path][language]
            require(target in pages, "unregistered article: " + target)
            page = pages[target]
            require(page["language"] == language and page["page_type"] == "content",
                    "invalid article language/type: " + target)
            card = page.get("listing_card")
            text(card)
            html = PageHTML(card)
            require(html.matching("div") == [{"class": "item"}] and
                    html.matching("a") == [{"href": target}] and
                    not html.matching("script"), "invalid listing_card: " + target)
            pair[language] = page
        pairs.append(pair)
    return pairs


def article_catalog(catalog):
    """Derive listing registrations, preserving existing output order where possible."""
    paths = [page["path"] for page in catalog["pages"]]
    require(len(set(paths)) == len(paths), "duplicate page path")
    pairs = article_pairs(catalog)
    if not pairs:
        return catalog
    count = (len(pairs) + 9) // 10
    expected = {article_route(lang, n): {
        "path": article_route(lang, n), "title": article_title(lang, n),
        "language": lang, "page_type": "section_index", "text_availability": "html_text", "rss": False}
        for n in range(1, count + 1) for lang in ("ru", "en")}
    pages = []
    for page in catalog["pages"]:
        if is_article_listing(page["path"]):
            if page["path"] not in expected:
                continue
            require(page == expected[page["path"]], "article listing registration mismatch: " + page["path"])
            expected.pop(page["path"])
        pages.append(page)
    pages.extend(expected.values())
    # Retain current alternate-group order; append automatically needed pairs.
    needed = [{lang: article_route(lang, n) for lang in ("ru", "en")} for n in range(1, count + 1)]
    groups = []
    for group in catalog["alternate_groups"]:
        if any(is_article_listing(p) for p in group.values()):
            match = re.fullmatch(r"/articles/(?:page-([2-9]|[1-9][0-9]+)/)?", group["ru"])
            require(match is not None and group["en"] == "/en" + group["ru"],
                    "invalid article listing alternate group")
            if group in needed:
                groups.append(group)
                needed.remove(group)
        else:
            groups.append(group)
    return dict(catalog, pages=pages, alternate_groups=groups + needed)


def render_article_pages(root, catalog):
    pairs = article_pairs(catalog)
    if not pairs:
        return {}
    count = (len(pairs) + 9) // 10
    output = {}
    for language in ("ru", "en"):
        template = local_file(root, f"publication/templates/articles-{language}.html").read_text(encoding="utf-8")
        label = "Страница" if language == "ru" else "Page"
        for n in range(1, count + 1):
            route = article_route(language, n)
            lines = ['        <nav class="pagination" aria-label="' + (
                "Навигация по страницам статей" if language == "ru" else "Articles pagination") + '">']
            if n > 1:
                lines.append(f'          <a class="back" href="{article_route(language, n-1)}" rel="prev">' +
                             ("← Предыдущая" if language == "ru" else "← Previous") + '</a>')
            for number in range(1, count + 1):
                lines.append(f'          <strong aria-current="page">{label} {number}</strong>' if number == n else
                             f'          <a class="back" href="{article_route(language, number)}" aria-label="{label} {number}">{number}</a>')
            if n < count:
                lines.append(f'          <a class="back" href="{article_route(language, n+1)}" rel="next">' +
                             ("Следующая →" if language == "ru" else "Next →") + '</a>')
            lines.append('        </nav>')
            values = {"title": escape(article_title(language, n)),
                      "ru_route": article_route("ru", n), "en_route": article_route("en", n),
                      "pagination": "\n".join(lines),
                      "cards": "\n\n".join(pair[language]["listing_card"] for pair in pairs[(n-1)*10:n*10])}
            source = re.sub(r"\{\{([a-z_]+)\}\}", lambda m: values[m[1]], template)
            require("{{" not in source, "unresolved article template placeholder")
            data = source.encode("utf-8")
            if "navigation" in catalog:
                data = replace_navigation_region(data, render_navigation(catalog, route))
            elif n > 1:
                data = data.replace(b'aria-current="page">' + ("Статьи" if language == "ru" else "Articles").encode(),
                                    b'aria-current="location">' + ("Статьи" if language == "ru" else "Articles").encode())
            output[route.lstrip("/") + "index.html"] = with_analytics(with_author_notice(data, language))
    return output


def prepare(root):
    # Import on demand so a missing validator cannot silently skip validation.
    from jsonschema import Draft202012Validator
    from referencing import Registry

    catalog = load_json(root / "publication/catalog.json")
    fields(catalog, ("format_version", "site_url", "rss_channel", "alternate_groups", "pages"),
           ("works", "navigation"))
    require(type(catalog["format_version"]) is int and catalog["format_version"] == 1,
            "unsupported catalog format_version")
    require(catalog["site_url"] == SITE, "site_url must match existing Agent Feed contract")
    channel = catalog["rss_channel"]
    fields(channel, ("title", "link", "description", "self_url"))
    for value in channel.values():
        text(value)
    require(channel["link"] == SITE + "/" and channel["self_url"] == SITE + "/feed.xml",
            "RSS channel URLs mismatch")
    pages = catalog["pages"]
    require(isinstance(pages, list) and pages, "pages must be a nonempty ordered array")
    catalog = article_catalog(catalog)
    pages = catalog["pages"]
    entries, paths, ids, html_pages = [], set(), set(), {}
    for page in pages:
        fields(page, ("path", "title", "language", "page_type", "text_availability", "rss"),
               ("resources", "listing_card"))
        path = page_path(page["path"])
        require(path not in paths, "duplicate page path: " + path)
        paths.add(path)
        require(type(page["rss"]) is bool, "rss must be boolean")
        require(not page["rss"] or page["page_type"] == "content", "RSS requires a content page")
        entry = {"id": SITE + path, "canonical_url": SITE + path,
                 "language": page["language"], "content_type": "text/html",
                 "title": page["title"], "page_type": page["page_type"],
                 "text_availability": page["text_availability"]}
        if "resources" in page:
            entry["resources"] = page["resources"]
        entries.append(entry)
    feed = {"$schema": SCHEMA_URL, "version": "1.0.0", "entries": entries}
    html_paths = set()
    for file in root.glob("**/index.html"):
        relative = file.relative_to(root)
        if not any(part.startswith(".") for part in relative.parts):
            html_paths.add("/" if relative.parent == Path(".")
                           else "/" + relative.parent.as_posix() + "/")
    listing_outputs = render_article_pages(root, catalog)
    listing_routes = {"/" + name.removesuffix("index.html") for name in listing_outputs}
    obsolete = sorted(path for path in html_paths - listing_routes if is_article_listing(path)) if listing_routes else []
    require(not obsolete, "obsolete article listing pages (review manually; never deleted): " + repr(obsolete))
    generated_routes = registered_work_routes(catalog) | listing_routes
    require(paths - generated_routes == html_paths - generated_routes,
            "catalog must cover every existing public index.html route")
    schema = load_json(root / "api/agent-feed/v1.schema.json")
    Draft202012Validator.check_schema(schema)
    # Empty registry prohibits network resolution; the existing schema uses local refs only.
    Draft202012Validator(schema, registry=Registry()).validate(feed)
    for page, entry in zip(pages, entries):
        html = None if page["path"] in generated_routes else validate_html(root, page)
        if html is not None:
            html_pages[page["path"]] = html
        for item in [entry] + entry.get("resources", []):
            require(item["id"] not in ids, "duplicate global ID: " + item["id"])
            ids.add(item["id"])
            text(item["title"])
        for resource in entry.get("resources", []):
            validate_resource(root, page, resource, html)
        if page["text_availability"] == "image_only":
            require(any(r["content_type"] == "image/png" for r in page.get("resources", [])),
                    "image_only requires a linked PNG")
    groups = catalog["alternate_groups"]
    require(isinstance(groups, list), "alternate_groups must be an array")
    alternates = {}
    by_path = {p["path"]: p for p in pages}
    for group in groups:
        fields(group, ("ru", "en"))
        for language, path in group.items():
            page_path(path)
            require(path in by_path and by_path[path]["language"] == language,
                    "alternate target missing or language mismatch")
            require(path not in alternates, "overlapping alternate groups")
            alternates[path] = group
    validate_works(catalog, html_pages, alternates)
    validate_navigation(catalog)
    for name, data in (render_work_pages(catalog, alternates) | listing_outputs).items():
        path = "/" + name.removesuffix("index.html")
        html_pages[path] = validate_html(root, by_path[path], data.decode("utf-8"))
    for path, group in alternates.items():
        for lang, target in group.items():
            require(any(a.get("hreflang") == lang and
                        urljoin(SITE + path, a.get("href", "")) == SITE + target
                        for a in html_pages[path].matching("a") + html_pages[path].matching("link")),
                    "alternate not supported by HTML: " + path)
    return catalog, feed, alternates


def xml_bytes(element):
    ET.indent(element, space="  ")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n' +
            ET.tostring(element, encoding="unicode") + "\n").encode("utf-8")


def _render_outputs(root, catalog, feed, alternates):
    if __package__:
        from .search_index import render_search, russian_patchwork_title
    else:
        from search_index import render_search, russian_patchwork_title
    sitemap = ET.Element("urlset", {"xmlns": "http://www.sitemaps.org/schemas/sitemap/0.9",
                                    "xmlns:xhtml": "http://www.w3.org/1999/xhtml"})
    rss = ET.Element("rss", {"xmlns:atom": "http://www.w3.org/2005/Atom",
                             "xmlns:dc": "http://purl.org/dc/elements/1.1/", "version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    for key in ("title", "link", "description"):
        ET.SubElement(channel, key).text = catalog["rss_channel"][key]
    ET.SubElement(channel, "atom:link", {"href": catalog["rss_channel"]["self_url"],
                                       "rel": "self", "type": "application/rss+xml"})
    for page, entry in zip(catalog["pages"], feed["entries"]):
        url = ET.SubElement(sitemap, "url")
        ET.SubElement(url, "loc").text = entry["canonical_url"]
        group = alternates.get(page["path"], {})
        for lang in ("ru", "en"):
            if lang in group:
                ET.SubElement(url, "xhtml:link", {"rel": "alternate", "hreflang": lang,
                                                 "href": SITE + group[lang]})
        patchwork_title = russian_patchwork_title(catalog, page)
        if page["rss"] or patchwork_title is not None:
            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = patchwork_title or page["title"]
            ET.SubElement(item, "link").text = entry["canonical_url"]
            ET.SubElement(item, "guid", {"isPermaLink": "true"}).text = entry["id"]
            ET.SubElement(item, "dc:language").text = page["language"]
    outputs = dict(zip(OUTPUTS[:3], (xml_bytes(sitemap),
                   (json.dumps(feed, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                   xml_bytes(rss))))
    # Detect serialization errors before touching any output.
    ET.fromstring(outputs["sitemap.xml"])
    ET.fromstring(outputs["feed.xml"])
    outputs["assets/search-index.json"] = render_search(root, catalog)
    outputs["assets/search-index-en.json"] = render_search(root, catalog, "en")
    outputs.update(render_work_pages(catalog, alternates))
    outputs.update(render_article_pages(root, catalog))
    return outputs


def render(root=ROOT):
    """Return derived outputs, including listings; authored navigation is planned by run."""
    return _render_outputs(root, *prepare(root))


def authored_navigation_plan(root, catalog):
    """Plan registered authored navigation and analytics, preserving other bytes."""
    generated = registered_work_routes(catalog) | ({p["path"] for p in catalog["pages"]
        if is_article_listing(p["path"])} if article_pairs(catalog) else set())
    plan = {}
    for page in catalog["pages"]:
        if page["path"] in generated:
            continue
        name = page["path"].lstrip("/") + "index.html"
        source = local_file(root, name).read_bytes()
        try:
            expected = source
            if "navigation" in catalog:
                expected = replace_navigation_region(source, render_navigation(catalog, page["path"]))
            expected = with_analytics(with_author_notice(expected, page["language"]))
        except (Invalid, UnicodeError) as error:
            raise Invalid(name + ": " + str(error)) from error
        plan[name] = (source, expected)
    return plan


def run(root=ROOT, write=False):
    catalog, feed, alternates = prepare(root)
    outputs = _render_outputs(root, catalog, feed, alternates)
    authored = authored_navigation_plan(root, catalog)
    require(not outputs.keys() & authored.keys(), "overlapping generated and authored outputs")
    outputs.update({name: expected for name, (_, expected) in authored.items()})
    targets = {name: local_file(root, name) for name in OUTPUTS}
    for name in outputs.keys() - targets.keys():
        require(name in WORK_OUTPUTS or name in authored or
                is_article_listing("/" + name.removesuffix("index.html")),
                "unauthorized publication output")
        target = local_file(root, name) if name in authored else root / name
        require(target.resolve() == root.resolve() / name, "generated output alias: " + name)
        require(not target.exists() or target.is_file(), "generated output is not a file: " + name)
        require(all(not p.exists() or p.is_dir() for p in target.parents),
                "generated output parent is not a directory: " + name)
        targets[name] = target
    # All targets and ownership have passed before any write. Refuse to overwrite
    # an authored file changed since its byte-preserving projection was planned.
    for name, (source, _) in authored.items():
        require(targets[name].read_bytes() == source, "authored HTML changed during validation: " + name)
    different = [name for name, data in outputs.items()
                 if not targets[name].is_file() or targets[name].read_bytes() != data]
    if write:
        for name in different:
            if name not in authored:
                targets[name].parent.mkdir(parents=True, exist_ok=True)
            targets[name].write_bytes(outputs[name])
        print("PASS: validated; wrote " + str(len(different)) + " publication/navigation/analytics files")
        return 0
    if different:
        print("FAIL: publication outputs differ: " + ", ".join(different), file=sys.stderr)
        return 1
    print(f"PASS: catalog, HTML, resources and schema valid; {len(outputs) - len(authored)} generated outputs "
          f"and {len(authored)} authored navigation/analytics pages match (read-only)")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="read-only validation (default)")
    mode.add_argument("--write", action="store_true", help="validate everything, then regenerate outputs")
    args = parser.parse_args()
    try:
        return run(write=args.write)
    except (ValueError, OSError, ImportError, ET.ParseError) as error:
        print("FAIL: " + str(error), file=sys.stderr)
        return 1
    except Exception as error:
        # Includes jsonschema validation/ref-resolution failures; never proceed to writes.
        print("FAIL: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
