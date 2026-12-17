"""Operator-supplied Article #15 text must remain exact in both languages."""
from html import unescape
import re
import unittest
import json
import subprocess
import books_history
from tools import generate_publication as g

PARAGRAPHS = {'ru': ['\u2003  1. Создатель системы "ВСЕ СУЩЕЕ" не может находиться ВНЕ системы, так как если он не входит в систему , определяемую как "Все Существующее", то он просто-напросто НЕ СУЩЕCТВУЕТ.', '\u2003  2. Он не может и входить в систему "ВСЕ СУЩЕЕ" как ее часть, наряду со своим творением, потому что часть всегда проще целого, а создатель не может быть проще созданной им системы.', '\u2003  3. Остается единственный выход: отождествить Творца с Творением:\n\u2003  СОЗДАТЕЛЬ ЕСТЬ ВСЕ СУЩЕЕ.'], 'en': ['1. The creator of the system "ALL THAT EXISTS" cannot be OUTSIDE the system, because if he is not included in the system defined as "All That Exists", then he simply DOES NOT EXIST.', '2. Nor can he be part of the system "ALL THAT EXISTS", alongside his creation, because a part is always simpler than the whole, and the creator cannot be simpler than the system he has created.', '3. Only one way out remains: to identify the Creator with Creation:\nTHE CREATOR IS ALL THAT EXISTS.']}

class CageForGodTests(unittest.TestCase):
    def test_existing_records_bodies_and_discovery_entries_are_preserved(self):
        baseline = '32e52e555cb374351e58d3e0de96b9fd1117db46'
        def old(name):
            return subprocess.check_output(['git', 'show', baseline + ':' + name], cwd=g.ROOT)
        def is_new(path):
            # Articles #15 through #27 and page 5 postdate this baseline.
            return path.endswith(('/articles/a-cage-for-god/', '/articles/the-albino-bull/', '/articles/time-zones-of-the-universe/', '/articles/undoubtedly/', '/articles/the-creators-lot/', '/articles/epatazhka/', '/articles/in-another-dimension/', '/articles/the-path-of-progress/', '/articles/negative-time/', '/articles/no-problems/', '/articles/idee-fixe-on-the-multiverse/', '/articles/on-all-kinds-of-mysteries/', '/articles/the-music-of-time/', '/articles/the-clocks-of-god/', '/articles/movement-of-neural-processes/', '/articles/sleep-and-neuroses/', '/articles/page-5/', '/poeziya/den-v-tishi/'))
        catalog = g.load_json(g.ROOT / 'publication/catalog.json')
        previous = json.loads(old('publication/catalog.json'))
        catalog['pages'] = [p for p in catalog['pages'] if not is_new(p['path'])]
        catalog['alternate_groups'] = [p for p in catalog['alternate_groups'] if not is_new(p['ru'])]
        catalog['works']['items'] = [p for p in catalog['works']['items'] if not is_new(p['path'])]
        self.assertEqual(books_history.historical_catalog(catalog, previous), previous)
        authored = [p['path'].lstrip('/') + 'index.html' for p in previous['pages']
                    if not g.is_article_listing(p['path']) and p['path'] not in ('/works/', '/en/works/', '/poeziya/obmanutye/', '/poeziya/page-3/')]
        # The English homepage changed with the earlier English edition.
        book_release = '2ab2a13304a9143a34859be1c17a5facbb31de9a'
        def authored_baseline(name):
            if name == 'en/index.html':
                return subprocess.check_output(['git', 'show', book_release + ':' + name], cwd=g.ROOT)
            return old(name)

        books_history.assert_historical_authored_pages(self, authored, authored_baseline)
        for name, key in [('api/agent-feed/v1.json', 'entries'), ('assets/search-index.json', 'pages'), ('assets/search-index-en.json', 'pages')]:
            current = json.loads((g.ROOT / name).read_bytes())
            current[key] = [p for p in current[key] if not is_new(p.get('url', p.get('id', ''))) ]
            self.assertEqual(books_history.without_books_records(current, key),
                             books_history.without_books_records(json.loads(old(name)), key), name)
        # Validate today's listings, then reconstruct the historical listing bytes.
        for name, expected in g.render_article_pages(g.ROOT, g.article_catalog(
                g.load_json(g.ROOT / "publication/catalog.json"))).items():
            self.assertEqual((g.ROOT / name).read_bytes(), expected, name)
        for name, expected in g.render_article_pages(g.ROOT, g.article_catalog(catalog)).items():
            self.assertEqual(expected, g.with_author_notice(
                old(name), "en" if name.startswith("en/") else "ru"), name)

    def test_exact_text_and_source_label(self):
        for lang, prefix in (("ru", ""), ("en", "en/")):
            route = "/" + prefix + "articles/a-cage-for-god/"
            source = (g.ROOT / route.lstrip("/") / "index.html").read_text(encoding="utf-8")
            body = re.search(r'<div id="article-text">(.*?)</div>', source, re.S)[1]
            paragraphs = [unescape(p) for p in re.findall(r'<p style="white-space: pre-wrap;">(.*?)</p>', body, re.S)]
            self.assertEqual(paragraphs, PARAGRAPHS[lang])
            self.assertEqual([p.lstrip().split(".")[0] for p in paragraphs], ["1", "2", "3"])
            self.assertEqual(len(paragraphs[-1].splitlines()), 2)
            self.assertIn('href="https://samlib.ru/b/berezina_e_l/rktnrflkz.shtml">Samlib</a>', source)
            label = "Оригинал на русском: " if lang == "ru" else "Russian original: "
            self.assertIn('<div class="note">' + label + '<a href="https://samlib.ru/b/berezina_e_l/rktnrflkz.shtml">Samlib</a>.</div>', source)
            self.assertIn('class="back" href="/' + prefix + 'articles/page-4/"', source)
            page = g.PageHTML(source)
            metadata = {a.get("name", a.get("property")): a.get("content") for a in page.matching("meta")}
            self.assertTrue(metadata["description"])
            for key in ("og:description", "twitter:description"):
                self.assertEqual(metadata[key], metadata["description"])
            self.assertEqual(source.count(g.BEACON_URL), 1)
            for language, start in (("ru", ""), ("en", "en/")):
                self.assertTrue(any(a.get("hreflang") == language and a.get("href") == "/" + start + "articles/a-cage-for-god/" for a in page.matching("a")))

if __name__ == "__main__":
    unittest.main()
