"""Verify footer coverage without touching literary text or verification endpoints."""
import re
import unittest
from urllib.parse import urlsplit
from xml.etree import ElementTree

from tools import generate_publication as g


class AuthorNoticeTests(unittest.TestCase):
    def test_sitemap_html_coverage(self):
        tree = ElementTree.parse(g.ROOT / "sitemap.xml")
        for entry in tree.findall(".//{*}loc"):
            route = urlsplit(entry.text).path
            if not route.endswith("/"):
                continue
            with self.subTest(route=route):
                language = "en" if route.startswith("/en/") else "ru"
                data = (g.ROOT / (route.lstrip("/") + "index.html")).read_bytes()
                footers = re.findall(g.SITE_FOOTER_PATTERN, data)
                self.assertEqual(len(footers), 1)
                expected = g.AUTHOR_NOTICE[language].encode()
                self.assertEqual(footers[0].count(expected), 1)
                self.assertNotIn(g.AUTHOR_NOTICE["ru" if language == "en" else "en"].encode(), footers[0])
                self.assertEqual(data.count(expected), 1)
                self.assertEqual(g.with_author_notice(data, language), data)

    def test_footer_preserves_other_markup_and_line_endings(self):
        for newline in (b"\n", b"\r\n"):
            source = newline.join([b'<main>Untouched</main>', b'<footer class="site-footer">',
                                   b'  <div class="wrap">Brand', b'  </div>',
                                   b'</footer>', b'<script></script>'])
            needle = b'    <div>' + g.AUTHOR_NOTICE['en'].encode() + b'</div>' + newline
            expected = source.replace(b'  </div>', needle + b'  </div>')
            self.assertEqual(g.with_author_notice(source, 'en'), expected)
            self.assertEqual(g.with_author_notice(expected, 'en'), expected)
            with self.assertRaises(g.Invalid):
                g.with_author_notice(expected, 'ru')

    def test_author_attribution_on_home_and_about(self):
        for path, phrase in (
                ('index.html', 'Литературный сайт Елены Леонидовны Березиной'),
                ('about/index.html', 'Литературный сайт Елены Леонидовны Березиной.'),
                ('en/index.html', 'The literary website of Elena Berezina'),
                ('en/about/index.html', 'The literary website of Elena Berezina.')):
            main = (g.ROOT / path).read_text(encoding='utf-8').split('<main>', 1)[1].split('</main>', 1)[0]
            self.assertEqual(main.count(phrase), 1, path)
