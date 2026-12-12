import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from huggingface_hub.errors import XetDownloadError

from argos.audio import (
    MAX_AUDIO_BYTES,
    MAX_AUDIO_SECONDS,
    MAX_TRANSCRIPT_CHARACTERS,
    SAMPLE_RATE,
    AudioTranscriber,
    AudioTranscriptionError,
)


class FakeWhisperModel:
    def __init__(self, segments, language="fr"):
        self.segments = segments
        self.language = language
        self.audio = None
        self.options = None

    def transcribe(self, audio, **options):
        self.audio = audio
        self.options = options
        return self.segments, SimpleNamespace(language=self.language)


class AudioTranscriberTests(unittest.TestCase):
    def test_transcribes_audio_locally_and_returns_detected_language(self):
        model = FakeWhisperModel(
            [SimpleNamespace(text=" Bonjour "), SimpleNamespace(text=" ARGOS.")]
        )
        transcriber = AudioTranscriber()
        with (
            patch.object(transcriber, "_decode_audio", return_value=[0.0] * SAMPLE_RATE),
            patch.object(transcriber, "_get_model", return_value=model),
        ):
            result = transcriber.transcribe(b"audio bytes", "audio/webm")

        self.assertEqual(
            result,
            {"text": "Bonjour ARGOS.", "language": "fr", "duration_seconds": 1.0},
        )
        self.assertEqual(
            model.options,
            {"beam_size": 3, "language": None, "vad_filter": True},
        )
        self.assertEqual(len(model.audio), SAMPLE_RATE)

    def test_rejects_empty_unsupported_oversized_and_too_long_audio_before_model(self):
        transcriber = AudioTranscriber()
        with patch.object(transcriber, "_get_model") as get_model:
            for audio, mime_type, expected_status in [
                (b"", "audio/webm", 422),
                (b"audio", "application/octet-stream", 400),
                (b"x" * (MAX_AUDIO_BYTES + 1), "audio/webm", 413),
            ]:
                with self.subTest(mime_type=mime_type, size=len(audio)):
                    with self.assertRaises(AudioTranscriptionError) as error:
                        transcriber.transcribe(audio, mime_type)
                    self.assertEqual(error.exception.status_code, expected_status)

            with patch.object(
                transcriber,
                "_decode_audio",
                return_value=[0.0] * (SAMPLE_RATE * (MAX_AUDIO_SECONDS + 1)),
            ):
                with self.assertRaisesRegex(AudioTranscriptionError, "180 secondes"):
                    transcriber.transcribe(b"audio", "audio/webm")
            get_model.assert_not_called()

    def test_rejects_silence_and_excessively_long_transcripts(self):
        transcriber = AudioTranscriber()
        with patch.object(transcriber, "_decode_audio", return_value=[0.0] * SAMPLE_RATE):
            with patch.object(
                transcriber,
                "_get_model",
                return_value=FakeWhisperModel([]),
            ):
                with self.assertRaisesRegex(AudioTranscriptionError, "Aucune parole"):
                    transcriber.transcribe(b"audio", "audio/webm")

            long_model = FakeWhisperModel(
                [SimpleNamespace(text="x" * (MAX_TRANSCRIPT_CHARACTERS + 1))]
            )
            with patch.object(transcriber, "_get_model", return_value=long_model):
                with self.assertRaisesRegex(AudioTranscriptionError, "10000 caractères"):
                    transcriber.transcribe(b"audio", "audio/webm")

    def test_reports_model_download_failure_without_hiding_the_cause(self):
        transcriber = AudioTranscriber()
        with patch(
            "faster_whisper.WhisperModel",
            side_effect=XetDownloadError("download failed"),
        ):
            with self.assertRaises(AudioTranscriptionError) as error:
                transcriber._get_model()

        self.assertEqual(error.exception.status_code, 503)

    def test_uses_configured_portable_model_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            model_directory = Path(temp)
            transcriber = AudioTranscriber(model_directory)
            with patch("faster_whisper.WhisperModel") as whisper:
                whisper.return_value = object()
                model = transcriber._get_model()

            self.assertIs(model, whisper.return_value)
            whisper.assert_called_once_with(
                "base",
                device="cpu",
                compute_type="int8",
                download_root=str(model_directory),
            )
