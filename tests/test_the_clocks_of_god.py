"""Verify Article #28 against the supplied Russian original and English translation."""
from hashlib import sha256
from html import unescape
import re
import unittest

from tools import generate_publication as g


SOURCE = "https://elena.berezin.org/Chasi_gospoda_boga.htm"


class ClocksOfGodTests(unittest.TestCase):
    def test_complete_supplied_article_bodies(self):
        editions = (
            ("ru", "", "ЧАСЫ ГОСПОДА БОГА", "Елена Березина", "ДОПОЛНЕНИЕ",
             ("-х + х + (-0,5х) = - 0,5х", "+х - х + ( -0,5х) = - 0,5х"),
             "4180944997c4416b1f710f2f85d9dcbfb9cc14bc36fd53527a400248ba69c6c1"),
            ("en", "/en", "THE CLOCKS OF GOD", "Elena Berezina", "ADDENDUM",
             ("-x + x + (-0.5x) = -0.5x", "+x - x + (-0.5x) = -0.5x"),
             "b2fef545dbffe2cc37e31a50f435b25e7d6de0297c7db1a515446beaa2412b1f"),
        )
        for language, prefix, title, author, addendum, equations, digest in editions:
            with self.subTest(language=language):
                route = prefix + "/articles/the-clocks-of-god/"
                source = (g.ROOT / route.lstrip("/") / "index.html").read_text(encoding="utf-8")
                body = re.search(r'<div id="article-text">\s*(.*?)\s*</div>', source, re.S)[1]
                paragraphs = []
                for block in body.split("\n\n"):
                    paragraph = re.fullmatch(r'<p style="white-space: pre-wrap;">([^<]*)</p>', block.strip())
                    self.assertIsNotNone(paragraph, block)
                    paragraphs.append(unescape(paragraph[1]))
                self.assertEqual(len(paragraphs), 46)
                self.assertEqual(paragraphs[23], "." * 23)
                self.assertIn("- 8 + 7 = -1", paragraphs[19])
                self.assertIn("-7 + 7 + (-1) = -1", paragraphs[20])
                self.assertEqual((paragraphs[26], paragraphs[32]), equations)
                self.assertEqual(paragraphs[38], addendum)
                self.assertEqual(len(paragraphs[39:]), 7)
                # The supplied bodies include case, punctuation, spacing and paragraph order.
                self.assertEqual(sha256("\n\n".join(paragraphs).encode("utf-8")).hexdigest(), digest)
                self.assertIn(f"<h1><strong>{title}</strong></h1>", source)
                self.assertIn(f'<p class="book-author">{author}</p>', source)
                self.assertRegex(source, rf'<div class="note">[^<]+<a href="{re.escape(SOURCE)}">')
                self.assertIn(f'class="back" href="{prefix}/articles/page-5/"', source)


if __name__ == "__main__":
    unittest.main()
