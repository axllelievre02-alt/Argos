import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from argos.models import (
    MODE_SPECIALIST_MODELS,
    ModelError,
    ModelManager,
    OllamaModel,
)
from argos.modes import MODES
from argos.storage import Storage


class OllamaMultimodalTests(unittest.TestCase):
    def setUp(self):
        self.model = OllamaModel("http://127.0.0.1:11434")
        self.messages = [{"role": "user", "content": "Décris cette image."}]

    def test_multimodal_request_sends_images_without_mutating_messages(self):
        response = {"message": {"content": "  Une scène de montagne.  "}}
        with patch.object(self.model, "_request", return_value=response) as request:
            answer = self.model.generate_multimodal(
                "qwen2.5vl:3b",
                self.messages,
                ["encoded-image"],
            )

        self.assertEqual(answer, "Une scène de montagne.")
        self.assertEqual(
            request.call_args.args,
            (
                "/api/chat",
                {
                    "model": "qwen2.5vl:3b",
                    "messages": [
                        {
                            "role": "user",
                            "content": "Décris cette image.",
                            "images": ["encoded-image"],
                        }
                    ],
                    "stream": False,
                },
            ),
        )
        self.assertEqual(
            self.messages,
            [{"role": "user", "content": "Décris cette image."}],
        )

    def test_generation_options_are_sent_to_ollama_chat(self):
        response = {"message": {"content": " Réponse testée "}}
        options = {"temperature": 0.0, "seed": 42, "num_predict": 1024}
        with patch.object(self.model, "_request", return_value=response) as request:
            answer = self.model.generate_with_options(
                "qwen3:4b",
                self.messages,
                options,
            )

        self.assertEqual(answer, "Réponse testée")
        self.assertEqual(
            request.call_args.args,
            (
                "/api/chat",
                {
                    "model": "qwen3:4b",
                    "messages": self.messages,
                    "stream": False,
                    "options": options,
                },
            ),
        )

    def test_multimodal_request_rejects_empty_or_non_text_responses(self):
        for content in ("", "  ", None, 123):
            with self.subTest(content=content):
                with patch.object(
                    self.model,
                    "_request",
                    return_value={"message": {"content": content}},
                ):
                    with self.assertRaisesRegex(ModelError, "réponse vide"):
                        self.model.generate_multimodal(
                            "qwen2.5vl:3b",
                            self.messages,
                            ["encoded-image"],
                        )


class FakeModelProvider:
    def __init__(self, models):
        self.models = models

    def list_models(self):
        return list(self.models)


class ModelRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.temp_dir.name) / "argos.sqlite3")
        self.provider = FakeModelProvider(
            ["qwen3:4b", "gemma3:4b", "qwen2.5vl:3b"]
        )
        self.manager = ModelManager(self.storage, self.provider, "qwen3:4b")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_every_mode_has_a_domain_specialist(self):
        self.assertEqual(set(MODES), set(MODE_SPECIALIST_MODELS))

    def test_uses_installed_mode_specialist_and_falls_back_when_missing(self):
        self.assertEqual(
            self.manager.current_model_for_mode("academy"),
            "gemma3:4b",
        )
        self.assertEqual(
            self.manager.current_model_for_mode("development"),
            "qwen3:4b",
        )
        self.assertEqual(
            self.manager.mode_models()["vision"],
            "qwen2.5vl:3b",
        )
        self.assertEqual(
            self.manager.mode_model_preferences()["development"],
            "recommended",
        )

    def test_explicit_mode_override_global_fallback_and_recommendation(self):
        self.manager.select_for_mode("academy", "qwen3:4b")
        self.assertEqual(
            self.manager.current_model_for_mode("academy"),
            "qwen3:4b",
        )

        self.manager.select_global_for_mode("academy")
        self.assertEqual(
            self.manager.current_model_for_mode("academy"),
            "qwen3:4b",
        )
        self.assertEqual(
            self.manager.mode_model_preferences()["academy"],
            "fallback",
        )

        self.manager.clear_mode_selection("academy")
        self.assertEqual(
            self.manager.current_model_for_mode("academy"),
            "gemma3:4b",
        )

    def test_reconcile_prefers_general_model_over_first_specialist(self):
        provider = FakeModelProvider(["granite3.3:2b", "qwen3:4b"])
        manager = ModelManager(self.storage, provider, "missing-model")

        manager.reconcile()

        self.assertEqual(manager.current_model(), "qwen3:4b")

    def test_comparison_requires_provider_with_generation_options(self):
        with self.assertRaisesRegex(ModelError, "comparaison reproductible"):
            self.manager.generate_with_options_for_model(
                "qwen3:4b",
                [{"role": "user", "content": "Prompt"}],
                {"temperature": 0.0, "seed": 42, "num_predict": 1024},
            )


if __name__ == "__main__":
    unittest.main()
