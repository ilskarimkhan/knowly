import unittest

from app.lexical_terms import score, terms


class LexicalTerms(unittest.TestCase):
    def test_punctuation_unicode_and_cyrillic_inflection(self):
        self.assertGreater(score(terms("гипотенузасы?"), "квадрат гипотенузы"), 0)
        self.assertGreater(score(terms("ШЕЛКОВЫЙ ПУТЬ!"), "Шёлковый путь"), 0)
        self.assertGreater(score(terms("force, mass"), "Force and mass."), 0)

    def test_no_substring_for_short_word_and_stopwords(self):
        self.assertEqual(score(terms("cat"), "education"), 0)
        self.assertEqual(terms("как и the және"), [])
        self.assertEqual(score(terms("және"), "және мәдени байланыс"), 0)

    def test_no_claim_of_semantic_translation(self):
        self.assertEqual(score(terms("acceleration"), "ускорение"), 0)
        self.assertLessEqual(len(terms(" ".join("word" + str(i) for i in range(100)))), 40)
