"""Verify the supplied text and source attribution in both editions."""

from hashlib import sha256
from html import unescape
import re
import unittest

from tools import generate_publication as g


SOURCE = "https://samlib.ru/b/berezina_e_l/cjybytdhjps.shtml"


class SleepAndNeurosesTests(unittest.TestCase):
    def test_verbatim_title_and_five_paragraphs(self):
        editions = (
            ("articles/", "Е. Л. Березина", "Оригинальная публикация на русском языке",
             "5239b8d10b1486518d6f007da5c4221e6ee47fc62f87f78accff20ea8072f8f4"),
            ("en/articles/", "Elena Berezina", "English translation of the Russian original",
             "53ff505fa8c0e03b5977fb9190ef2abef4c527d5ae47f66f0993266dc530a90a"),
        )
        for base, author, attribution, digest in editions:
            with self.subTest(base=base):
                source = (g.ROOT / base / "sleep-and-neuroses/index.html").read_text(
                    encoding="utf-8"
                )
                title = re.search(r"<h1><strong>([^<]+)</strong></h1>", source)[1]
                body = re.search(r'<div id="article-text">\s*(.*?)\s*</div>', source, re.S)[1]
                paragraphs = []
                for block in body.split("\n\n"):
                    paragraph = re.fullmatch(r'<p style="white-space: pre-wrap;">([^<]+)</p>',
                                             block.strip())
                    self.assertIsNotNone(paragraph)
                    paragraphs.append(unescape(paragraph[1]))
                self.assertEqual(len(paragraphs), 5)
                supplied_text = "\n\n".join([unescape(title), *paragraphs])
                self.assertEqual(sha256(supplied_text.encode("utf-8")).hexdigest(), digest)
                self.assertIn(f'<p class="book-author">{author}</p>', source)
                self.assertIn(f'<div class="note">{attribution} · <a href="{SOURCE}"', source)
                self.assertIn(f'class="back" href="/{base}page-5/"', source)
