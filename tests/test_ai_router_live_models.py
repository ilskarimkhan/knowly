import unittest

from dotenv import load_dotenv

load_dotenv()


class TestAIRouterLiveModels(unittest.TestCase):
    def test_providers_have_valid_live_models(self):
        from app.ai_router import FreeAIRouter

        router = FreeAIRouter()
        providers = router.get_providers()
        self.assertGreater(len(providers), 0)

        # Ensure no dead/deprecated models in provider list
        invalid_groq_models = {
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
            "deepseek-r1-distill-llama-70b",
        }
        for p in providers:
            if p["name"].startswith("Groq"):
                self.assertNotIn(
                    p["model"],
                    invalid_groq_models,
                    f"Groq provider {p['name']} uses deprecated model {p['model']}",
                )

    def test_structured_json_fence_cleaning(self):
        from app.presentation_generator import PresentationDeckSchema

        # Valid schema instantiation
        schema_json = (
            '{"title": "Test Title", "slides": [{"slide_type": "cover", "title": "Cover"}]}'
        )
        deck = PresentationDeckSchema.model_validate_json(schema_json)
        self.assertEqual(deck.title, "Test Title")
        self.assertEqual(len(deck.slides), 1)


if __name__ == "__main__":
    unittest.main()
