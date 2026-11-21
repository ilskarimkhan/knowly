import unittest

from app.reflex_gate import _extract_study_artifact_attrs, clean_research_topic


class TestCleanTopicSanitizer(unittest.TestCase):
    def test_clean_research_topic_physics_presentation(self):
        prompt = "Сделай презентацию на 6 слайдов в минималистичном стиле по квантовой физике"
        clean = clean_research_topic(prompt)
        self.assertEqual(clean, "Квантовая физика")

    def test_clean_research_topic_psychology_talk(self):
        prompt = "Сделай презентацию в очень дизайнерском стиле по выступлению на тему Как фокусироваться"
        clean = clean_research_topic(prompt)
        self.assertEqual(clean, "Как фокусироваться")

    def test_extract_study_artifact_attrs_discipline_mapping(self):
        prompt1 = "Сделай презентацию на 6 слайдов в минималистичном стиле по квантовой физике"
        attrs1 = _extract_study_artifact_attrs(prompt1)
        self.assertEqual(attrs1["topic"], "Квантовая физика")
        self.assertEqual(attrs1["subject"], "Физика")
        self.assertEqual(attrs1["format"], "pptx")

        prompt2 = "Сделай презентацию в очень дизайнерском стиле по выступлению на тему Как фокусироваться"
        attrs2 = _extract_study_artifact_attrs(prompt2)
        self.assertEqual(attrs2["topic"], "Как фокусироваться")
        self.assertEqual(attrs2["subject"], "Психология")
        self.assertEqual(attrs2["format"], "pptx")


if __name__ == "__main__":
    unittest.main()
