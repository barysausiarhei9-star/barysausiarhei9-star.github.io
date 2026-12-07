"""Extract searchable HTML text after publication validation; no OCR or PDF parsing."""

import json
import re
from html.parser import HTMLParser


VOID = set("area base br col embed hr img input link meta param source track wbr".split())
BLOCK = set("article section div p h1 h2 h3 h4 h5 h6 li ul ol blockquote pre br hr table tr td".split())
EXCLUDED = set("header footer nav script style template noscript form button figure figcaption h1".split())


class SearchText(HTMLParser):
    def __init__(self, source, article_id=None):
        super().__init__(convert_charrefs=True)
        self.article_id = article_id
        self.stack = []
        self.parts = []
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        excluded = (tag in EXCLUDED or "hidden" in attrs or
                    attrs.get("aria-hidden") == "true" or
                    bool(set(attrs.get("class", "").split()) & {"back", "book-author"}))
        if tag in BLOCK:
            self.parts.append(" ")
        if tag not in VOID:
            self.stack.append((tag, excluded, tag == "article" and attrs.get("id") == self.article_id))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        self.stack.pop()
        if tag in BLOCK:
            self.parts.append(" ")

    def handle_data(self, data):
        if (any(tag == "main" for tag, _, _ in self.stack)
                and not any(excluded for _, excluded, _ in self.stack)
                and (self.article_id is None or any(in_article for _, _, in_article in self.stack))):
            self.parts.append(data)

    @property
    def text(self):
        return re.sub(r"\s+", " ", "".join(self.parts)).strip()


def russian_patchwork_title(catalog, page):
    """Keep the original discovery entry for the Russian Patchwork edition."""
    if (page["path"], page["language"], page["page_type"]) != ("/kniga/", "ru", "section_index"):
        return None
    if not any(work["path"] == page["path"] and work["type"] == "book"
               for work in catalog.get("works", {}).get("items", [])):
        return None
    pdf_url = catalog["site_url"] + "/assets/books/koshka-shredingera.pdf"
    return next((resource["title"] for resource in page.get("resources", [])
                 if resource["url"] == pdf_url and resource["content_type"] == "application/pdf"), None)


def render_search(root, catalog, language="ru"):
    pages, seen = [], set()
    # Stable path order chooses a repeatable canonical result for identical bodies.
    for page in sorted(catalog["pages"], key=lambda p: p["path"]):
        if page["language"] != language:
            continue
        patchwork_title = russian_patchwork_title(catalog, page)
        if page["page_type"] != "content" and patchwork_title is None:
            continue
        title = patchwork_title or page["title"]
        body = ""
        if page["text_availability"] == "html_text":
            source = (root / (page["path"].lstrip("/") + "index.html")).read_text(encoding="utf-8")
            body = SearchText(source, article_id="patchwork" if patchwork_title else None).text
            if patchwork_title:
                body = body.removeprefix(patchwork_title).strip()
        key = (page["language"], (title if patchwork_title else body or title).casefold())
        if key in seen:
            continue
        seen.add(key)
        pages.append({"url": catalog["site_url"] + page["path"], "title": title,
                      "language": page["language"], "text": body})
    return (json.dumps({"version": 1, "pages": pages}, ensure_ascii=False,
                       separators=(",", ":")) + "\n").encode("utf-8")
