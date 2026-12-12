import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from argos.config import Config
from argos.portable import PortableModels


class PortableModelsTests(unittest.TestCase):
    def test_valid_manifest_reports_relative_model_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ollama").mkdir()
            (root / "whisper").mkdir()
            (root / "portable-models.json").write_text(
                json.dumps(
                    {
                        "format": "argos-portable-models",
                        "version": 1,
                        "ollama_directory": "ollama",
                        "whisper_directory": "whisper",
                        "models": {"normal": "qwen3:4b"},
                    }
                ),
                encoding="utf-8",
            )

            status = PortableModels(root).status()

            self.assertTrue(status["manifest_present"])
            self.assertTrue(status["ollama_directory_present"])
            self.assertTrue(status["whisper_directory_present"])
            self.assertIn("ollama_bytes", status)
            self.assertIn("whisper_bytes", status)
            self.assertEqual(status["models"]["normal"], "qwen3:4b")

    def test_missing_or_invalid_manifest_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            status = PortableModels(root).status()
            self.assertFalse(status["manifest_present"])
            self.assertIsNotNone(status["manifest_error"])

            (root / "portable-models.json").write_text(
                "{invalid",
                encoding="utf-8",
            )
            status = PortableModels(root).status()
            self.assertFalse(status["manifest_present"])
            self.assertIn("illisible", status["manifest_error"])

    def test_config_rebases_portable_model_directories(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            models = root / "models"
            with patch.dict(
                "os.environ",
                {
                    "ARGOS_MODELS": str(models),
                    "ARGOS_OLLAMA_MODELS": str(models / "ollama"),
                    "ARGOS_WHISPER_MODELS": str(models / "whisper"),
                    "ARGOS_DATABASE": str(root / "data" / "argos.sqlite3"),
                    "ARGOS_WORKSPACE": str(root),
                },
                clear=False,
            ):
                config = Config.from_environment()
            self.assertEqual(config.models_root, models.resolve())
            self.assertEqual(
                config.ollama_models_dir,
                (models / "ollama").resolve(),
            )
            self.assertEqual(
                config.whisper_models_dir,
                (models / "whisper").resolve(),
            )


if __name__ == "__main__":
    unittest.main()
