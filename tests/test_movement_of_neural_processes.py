"""Verify the Samlib transcription and the matching English edition."""

from hashlib import sha256
from html import unescape
import re
import unittest

from tools import generate_publication as g


SLUG = "movement-of-neural-processes"
SOURCE = "https://samlib.ru/b/berezina_e_l/physioldoc.shtml"
SOURCE_DIGEST = "5b64490d22a20946c1b3ded08ea2aff64a1fec3f1a484c8b1d50254f4bd71b6e"


class MovementOfNeuralProcessesTests(unittest.TestCase):
    def test_complete_source_and_translation(self):
        editions = {}
        for language, base, bibliography in (
            ("ru", "/articles/", "ЛИТЕРАТУРА"),
            ("en", "/en/articles/", "REFERENCES"),
        ):
            with self.subTest(language=language):
                source = (g.ROOT / (base + SLUG).lstrip("/") / "index.html").read_text(
                    encoding="utf-8"
                )
                body = re.search(r'<div id="article-text">\s*(.*?)\s*</div>', source, re.S)[1]
                prose, references = body.split(f"<h2>{bibliography}</h2>")
                blocks = []
                for section in (prose, references):
                    paragraphs = []
                    for block in section.strip().split("\n\n"):
                        paragraph = re.fullmatch(r'<p style="white-space: pre-wrap;">([^<]+)</p>',
                                                 block.strip())
                        self.assertIsNotNone(paragraph)
                        paragraphs.append(unescape(paragraph[1]))
                    blocks.append(paragraphs)
                paragraphs, references = blocks
                self.assertEqual(len(paragraphs), 16)
                self.assertEqual([int(ref[0]) for ref in references], list(range(1, 8)))
                self.assertRegex(source, rf'<div class="note">[^<]+<a href="{re.escape(SOURCE)}"')
                self.assertIn(f'class="back" href="{base}page-5/"', source)
                if language == "ru":
                    complete = "\n\n".join([*paragraphs, bibliography, *references])
                    self.assertEqual(sha256(complete.encode("utf-8")).hexdigest(), SOURCE_DIGEST)
                    self.assertIn('<p class="book-author">Е.Л.Березина</p>', source)
                else:
                    self.assertIn("English translation of the Russian original", source)
                    for term in ("excitation", "inhibition", "irradiation", "concentration",
                                 "disinhibition", "orienting response", "conditioned reflex",
                                 "positive induction", "negative induction"):
                        self.assertIn(term, prose)
                editions[language] = paragraphs, references

        # Compare citations at the corresponding paragraph and publication years in reference order.
        for original, translation in zip(editions["ru"][0], editions["en"][0], strict=True):
            citations = r"\(\s*\d[^()]*\)"
            self.assertEqual(re.findall(r"\d+", " ".join(re.findall(citations, original))),
                             re.findall(r"\d+", " ".join(re.findall(citations, translation))))
        for original, translation in zip(editions["ru"][1], editions["en"][1], strict=True):
            self.assertEqual(re.findall(r"\b\d{4}\b", original),
                             re.findall(r"\b\d{4}\b", translation))


if __name__ == "__main__":
    unittest.main()
