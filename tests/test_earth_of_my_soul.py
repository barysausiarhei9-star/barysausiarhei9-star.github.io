"""Protect the Russian poetry anthology's reader links and EPUB navigation."""
import json
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile

from tools.generate_publication import PageHTML

ROOT = Path(__file__).resolve().parents[1]
ROUTE = "/kniga/zemlya-moey-dushi/"
ASSET = "/assets/books/zemlya-moey-dushi"


class PoetryAnthologyTests(unittest.TestCase):
    def test_book_links_and_discovery(self):
        for route in ("/kniga/", "/en/book/", ROUTE):
            html = PageHTML((ROOT / route.strip("/") / "index.html").read_text(encoding="utf-8"))
            links = html.matching("a")
            pdf = [a for a in links if a.get("href") == ASSET + ".pdf"]
            epub = [a for a in links if a.get("href") == ASSET + ".epub"]
            self.assertEqual(len(pdf), 2)
            self.assertEqual({a.get("download") for a in pdf}, {None, "zemlya-moey-dushi.pdf"})
            self.assertEqual({a["hreflang"] for a in pdf + epub}, {"ru"})
            self.assertTrue(any(a.get("target") == "_blank" for a in pdf))
            self.assertEqual([a.get("download") for a in epub], ["zemlya-moey-dushi.epub"])
            if route != ROUTE:
                self.assertIn(ROUTE, [a.get("href") for a in links])
        entries = json.loads((ROOT / "api/agent-feed/v1.json").read_text(encoding="utf-8"))["entries"]
        book = next(e for e in entries if e["id"] == "https://schrodingercat.org" + ROUTE)
        self.assertEqual([(r["language"], r["content_type"]) for r in book["resources"]],
                         [("ru", "application/pdf"), ("ru", "application/epub+zip")])
        self.assertTrue((ROOT / (ASSET[1:] + ".pdf")).read_bytes().startswith(b"%PDF-"))

    def test_epub_links_all_51_poems_in_order(self):
        with ZipFile(ROOT / (ASSET[1:] + ".epub")) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.infolist()[0].filename, "mimetype")
            self.assertEqual(z.infolist()[0].compress_type, ZIP_STORED)
            nav = ET.fromstring(z.read("EPUB/nav.xhtml"))
            toc = next(e for e in nav.iter() if e.get("id") == "toc")
            links = [e.get("href") for e in toc.iter() if e.get("href", "").startswith("poem-")]
            self.assertEqual(links, [f"poem-{i:02}.xhtml" for i in range(1, 52)])
            for link in links:
                poem = ET.fromstring(z.read("EPUB/" + link))
                self.assertTrue(any(e.get("class") == "stanza" for e in poem.iter()))
