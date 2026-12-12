import os
from io import BytesIO
from pathlib import Path
import threading
from typing import Any


MAX_AUDIO_BYTES = 20 * 1024 * 1024
MAX_AUDIO_SECONDS = 180
MAX_TRANSCRIPT_CHARACTERS = 10_000
SAMPLE_RATE = 16_000
SUPPORTED_AUDIO_TYPES = frozenset(
    {
        "audio/aac",
        "audio/flac",
        "audio/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/3gpp",
        "audio/3gpp2",
        "audio/wav",
        "audio/webm",
        "audio/x-flac",
        "audio/x-m4a",
        "audio/x-wav",
    }
)


class AudioTranscriptionError(Exception):
    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


class AudioTranscriber:
    def __init__(self, model_directory: Path | None = None) -> None:
        self._model: Any | None = None
        self._model_directory = model_directory
        self._lock = threading.Lock()

    def transcribe(self, audio: bytes, mime_type: str) -> dict[str, Any]:
        if not isinstance(audio, bytes) or not audio:
            raise AudioTranscriptionError("Le fichier audio est vide.")
        if len(audio) > MAX_AUDIO_BYTES:
            raise AudioTranscriptionError(
                f"L'audio dépasse la limite de {MAX_AUDIO_BYTES} octets.",
                413,
            )
        if mime_type not in SUPPORTED_AUDIO_TYPES:
            raise AudioTranscriptionError("Ce format audio n'est pas pris en charge.", 400)

        with self._lock:
            samples = self._decode_audio(audio)
            duration = len(samples) / SAMPLE_RATE
            if duration < 0.1:
                raise AudioTranscriptionError("L'enregistrement audio est trop court.")
            if duration > MAX_AUDIO_SECONDS:
                raise AudioTranscriptionError(
                    f"L'audio est limité à {MAX_AUDIO_SECONDS} secondes."
                )
            model = self._get_model()
            try:
                segments, info = model.transcribe(
                    samples,
                    beam_size=3,
                    language=None,
                    vad_filter=True,
                )
                transcript = " ".join(
                    segment.text.strip()
                    for segment in segments
                    if segment.text.strip()
                ).strip()
            except (RuntimeError, ValueError) as error:
                raise AudioTranscriptionError(
                    "La transcription locale a échoué.", 502
                ) from error

        if not transcript:
            raise AudioTranscriptionError(
                "Aucune parole reconnaissable dans cet enregistrement."
            )
        if len(transcript) > MAX_TRANSCRIPT_CHARACTERS:
            raise AudioTranscriptionError(
                "La transcription dépasse la limite de "
                f"{MAX_TRANSCRIPT_CHARACTERS} caractères."
            )
        return {
            "text": transcript,
            "language": info.language,
            "duration_seconds": round(duration, 1),
        }

    def _decode_audio(self, audio: bytes) -> Any:
        try:
            import av
            from faster_whisper.audio import decode_audio
        except ModuleNotFoundError as error:
            raise AudioTranscriptionError(
                "La reconnaissance audio locale n'est pas installée. "
                "Installe les dépendances d'ARGOS avec "
                "`python -m pip install -r requirements.txt`.",
                503,
            ) from error
        except ImportError as error:
            raise AudioTranscriptionError(
                "Le moteur audio ne peut pas charger ses composants natifs. "
                "Utilise une version stable de Python compatible avec PyAV.",
                503,
            ) from error

        try:
            with av.open(BytesIO(audio)) as container:
                audio_streams = [
                    stream for stream in container.streams if stream.type == "audio"
                ]
                if not audio_streams:
                    raise AudioTranscriptionError(
                        "Le fichier ne contient pas de piste audio."
                    )
                duration = container.duration
                if duration is None:
                    stream = audio_streams[0]
                    duration = (
                        float(stream.duration * stream.time_base) * av.time_base
                        if stream.duration is not None and stream.time_base is not None
                        else None
                    )
                if duration is not None and duration / av.time_base > MAX_AUDIO_SECONDS:
                    raise AudioTranscriptionError(
                        f"L'audio est limité à {MAX_AUDIO_SECONDS} secondes."
                    )
            return decode_audio(BytesIO(audio), sampling_rate=SAMPLE_RATE)
        except AudioTranscriptionError:
            raise
        except TypeError as error:
            raise AudioTranscriptionError(
                "Les versions du moteur audio sont incompatibles. "
                "Réinstalle les dépendances épinglées d'ARGOS.",
                503,
            ) from error
        except (av.error.FFmpegError, OSError, ValueError) as error:
            raise AudioTranscriptionError(
                "Le fichier ne contient pas un flux audio lisible."
            ) from error

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel
            from huggingface_hub.errors import XetDownloadError
        except ModuleNotFoundError as error:
            raise AudioTranscriptionError(
                "La reconnaissance audio locale n'est pas installée. "
                "Installe les dépendances d'ARGOS avec "
                "`python -m pip install -r requirements.txt`.",
                503,
            ) from error
        except ImportError as error:
            raise AudioTranscriptionError(
                "Le moteur audio ne peut pas charger ses composants natifs. "
                "Utilise une version stable de Python compatible avec CTranslate2.",
                503,
            ) from error

        model_directory = self._model_directory
        if model_directory is None:
            local_app_data = os.environ.get("LOCALAPPDATA")
            model_directory = (
                Path(local_app_data) / "Argos" / "models"
                if local_app_data
                else Path.home() / ".cache" / "argos" / "models"
            )
        try:
            model_directory.mkdir(parents=True, exist_ok=True)
            self._model = WhisperModel(
                "base",
                device="cpu",
                compute_type="int8",
                download_root=str(model_directory),
            )
        except (OSError, RuntimeError, ValueError, XetDownloadError) as error:
            raise AudioTranscriptionError(
                "Impossible de charger le modèle audio local Whisper base.",
                503,
            ) from error
        return self._model
