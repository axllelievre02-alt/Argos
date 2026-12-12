from dataclasses import dataclass
import os
import sys
from pathlib import Path


if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8765
    ollama_url: str = "http://127.0.0.1:11434"
    default_model: str = "qwen2.5"
    database_path: Path = PROJECT_ROOT / "data" / "argos.sqlite3"
    workspace_root: Path = PROJECT_ROOT
    models_root: Path = PROJECT_ROOT / "models"
    ollama_models_dir: Path = PROJECT_ROOT / "models" / "ollama"
    whisper_models_dir: Path = PROJECT_ROOT / "models" / "whisper"

    @classmethod
    def from_environment(cls) -> "Config":
        port = int(os.environ.get("ARGOS_PORT", "8765"))
        if not 1 <= port <= 65535:
            raise ValueError("ARGOS_PORT doit être compris entre 1 et 65535.")

        database_path = Path(
            os.environ.get(
                "ARGOS_DATABASE",
                str(PROJECT_ROOT / "data" / "argos.sqlite3"),
            )
        ).expanduser()
        workspace_root = Path(
            os.environ.get("ARGOS_WORKSPACE", str(PROJECT_ROOT))
        ).expanduser()
        if not workspace_root.is_dir():
            raise ValueError(
                f"ARGOS_WORKSPACE doit désigner un dossier existant : {workspace_root}"
            )
        models_root = Path(
            os.environ.get("ARGOS_MODELS", str(PROJECT_ROOT / "models"))
        ).expanduser()
        ollama_models_dir = Path(
            os.environ.get(
                "ARGOS_OLLAMA_MODELS",
                str(models_root / "ollama"),
            )
        ).expanduser()
        whisper_models_dir = Path(
            os.environ.get(
                "ARGOS_WHISPER_MODELS",
                str(models_root / "whisper"),
            )
        ).expanduser()
        models_root.mkdir(parents=True, exist_ok=True)
        ollama_models_dir.mkdir(parents=True, exist_ok=True)
        whisper_models_dir.mkdir(parents=True, exist_ok=True)

        return cls(
            host="127.0.0.1",
            port=port,
            ollama_url=os.environ.get(
                "ARGOS_OLLAMA_URL", "http://127.0.0.1:11434"
            ).rstrip("/"),
            default_model=os.environ.get("ARGOS_MODEL", "qwen2.5"),
            database_path=database_path,
            workspace_root=workspace_root.resolve(),
            models_root=models_root.resolve(),
            ollama_models_dir=ollama_models_dir.resolve(),
            whisper_models_dir=whisper_models_dir.resolve(),
        )
