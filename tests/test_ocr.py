"""Text finding tests. The recognition test runs the real macOS engine on a drawn image."""

import unittest

from PIL import Image, ImageDraw, ImageFont

from gemini_live_cu import ocr
from gemini_live_cu.ocr import TextLine


def lines(*texts):
    return [TextLine(text, 0.1, 0.1 * i, 0.2, 0.05) for i, text in enumerate(texts)]


class FindTests(unittest.TestCase):
    def found(self, query, *texts):
        return [match.text for match in ocr.find(query, lines(*texts))]

    def test_whole_line_beats_mentions(self):
        self.assertEqual(
            self.found("aneeket deo", "Click on Aneeket Deo's chat", "Aneeket Deo"), ["Aneeket Deo"]
        )

    def test_part_of_line_is_clicked_at_that_part(self):
        (match,) = ocr.find("Help", lines("File Edit View Help"))
        self.assertGreater(match.x, 0.25)
        self.assertLess(match.x, 0.3)

    def test_misheard_or_misread_names(self):
        self.assertEqual(self.found("Aniket Deo", "Mom", "Aneeket Deo"), ["Aneeket Deo"])
        self.assertEqual(self.found("Design Team", "Deslgn Team ~"), ["Deslgn Team ~"])

    def test_unrelated_or_partial_words_do_not_match(self):
        self.assertEqual(self.found("Zebra", "Mom", "Rohan"), [])
        self.assertEqual(self.found("end", "Send", "Weekend plans"), [])
        self.assertEqual(self.found("  ", "Mom"), [])


class RecognitionTests(unittest.TestCase):
    def test_finds_every_chat_accurately(self):
        image = Image.new("RGB", (1920, 1080), "#111b21")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 16)
        names = ["Mom", "Aneeket Deo", "Events & Jobs & Promotions", "Aniket Sharma", "Rohan"]
        for i, name in enumerate(names):
            draw.text((330, 200 + 72 * i), name, font=font, fill="#e9edef")
        found = ocr.read_lines(image)
        for i, name in enumerate(names):
            with self.subTest(name=name):
                (match,) = ocr.find(name, found)
                self.assertAlmostEqual(match.x * 1920, 330 + draw.textlength(name, font) / 2, delta=8)
                self.assertAlmostEqual(match.y * 1080, 209 + 72 * i, delta=8)


if __name__ == "__main__":
    unittest.main()
