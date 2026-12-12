import json
from pathlib import Path
from typing import Any


class PortableModels:
    def __init__(self, models_root: Path):
        self.models_root = models_root
        self.manifest_path = models_root / "portable-models.json"
        self.ollama_directory = models_root / "ollama"
        self.whisper_directory = models_root / "whisper"

    def status(self) -> dict[str, Any]:
        manifest: dict[str, Any] | None = None
        manifest_error = None
        if self.manifest_path.is_file():
            try:
                loaded = json.loads(
                    self.manifest_path.read_text(encoding="utf-8")
                )
                if (
                    isinstance(loaded, dict)
                    and loaded.get("format") == "argos-portable-models"
                    and loaded.get("version") == 1
                    and isinstance(loaded.get("models"), dict)
                ):
                    manifest = loaded
                    relative_ollama = loaded.get("ollama_directory", "ollama")
                    relative_whisper = loaded.get("whisper_directory", "whisper")
                    if (
                        isinstance(relative_ollama, str)
                        and relative_ollama
                        and not Path(relative_ollama).is_absolute()
                    ):
                        self.ollama_directory = self.models_root / relative_ollama
                    if (
                        isinstance(relative_whisper, str)
                        and relative_whisper
                        and not Path(relative_whisper).is_absolute()
                    ):
                        self.whisper_directory = self.models_root / relative_whisper
                else:
                    manifest_error = "Format du manifeste portable invalide."
            except (json.JSONDecodeError, OSError) as error:
                manifest_error = f"Manifest portable illisible : {error}"
        else:
            manifest_error = "Manifest portable introuvable."
        def directory_stats(directory: Path) -> dict[str, int]:
            if not directory.is_dir():
                return {"files": 0, "bytes": 0}
            try:
                files = [
                    item
                    for item in directory.rglob("*")
                    if item.is_file()
                ]
                return {
                    "files": len(files),
                    "bytes": sum(item.stat().st_size for item in files),
                }
            except OSError:
                return {"files": 0, "bytes": 0}

        ollama_stats = directory_stats(self.ollama_directory)
        whisper_stats = directory_stats(self.whisper_directory)
        return {
            "models_root": str(self.models_root),
            "manifest_present": manifest is not None,
            "manifest_error": manifest_error,
            "ollama_directory": str(self.ollama_directory),
            "ollama_directory_present": self.ollama_directory.is_dir(),
            "whisper_directory": str(self.whisper_directory),
            "whisper_directory_present": self.whisper_directory.is_dir(),
            "ollama_files": ollama_stats["files"],
            "ollama_bytes": ollama_stats["bytes"],
            "whisper_files": whisper_stats["files"],
            "whisper_bytes": whisper_stats["bytes"],
            "models": manifest["models"] if manifest else {},
        }
