import ctypes
import os
import subprocess
import sys
import threading
import traceback
import urllib.request
import webbrowser
from pathlib import Path


def show_error(message: str) -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(
            0,
            message,
            "ARGOS",
            0x10,
        )
    else:
        print(message, file=sys.stderr)


def ollama_executable() -> str | None:
    candidates = []
    from shutil import which

    found = which("ollama.exe") or which("ollama")
    if found:
        candidates.append(found)

    env = os.environ
    local_app_data = env.get("LOCALAPPDATA")
    program_files = env.get("ProgramFiles")
    if local_app_data:
        candidates.append(str(Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"))
    if program_files:
        candidates.append(str(Path(program_files) / "Ollama" / "ollama.exe"))

    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def ollama_is_ready(timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:11434/api/tags",
            timeout=timeout,
        ) as response:
            return response.status == 200
    except Exception:
        return False


def wait_for_ollama(timeout_seconds: float = 15.0) -> bool:
    import time

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if ollama_is_ready():
            return True
        time.sleep(0.25)
    return False


def configure_paths(root: Path) -> None:
    models_root = root / "models"
    ollama_models = models_root / "ollama"
    whisper_models = models_root / "whisper"
    data_root = root / "data"

    for directory in (models_root, ollama_models, whisper_models, data_root):
        directory.mkdir(parents=True, exist_ok=True)

    os.environ["ARGOS_MODELS"] = str(models_root)
    os.environ["ARGOS_OLLAMA_MODELS"] = str(ollama_models)
    os.environ["ARGOS_WHISPER_MODELS"] = str(whisper_models)
    os.environ["ARGOS_DATABASE"] = str(data_root / "argos.sqlite3")
    os.environ["ARGOS_WORKSPACE"] = str(root)
    os.environ["OLLAMA_MODELS"] = str(ollama_models)
    os.environ["OLLAMA_HOST"] = "127.0.0.1:11434"


def main() -> int:
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parent

    configure_paths(root)

    log_path = root / "Argos.log"
    def log_error(message: str) -> None:
        try:
            log_path.write_text(message, encoding="utf-8")
        except OSError:
            pass

    ollama_process = None
    ollama = ollama_executable()
    if not ollama_is_ready():
        if not ollama:
            show_error(
                "Ollama n'est pas installé ou est introuvable.\n\n"
                "Installe Ollama depuis https://ollama.com/, puis lance ARGOS à nouveau."
            )
            return 1

        try:
            ollama_process = subprocess.Popen(
                [ollama, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except OSError as error:
            show_error(f"Impossible de démarrer Ollama : {error}")
            return 1

        if not wait_for_ollama():
            show_error("Ollama ne répond pas sur http://127.0.0.1:11434.")
            if ollama_process.poll() is None:
                ollama_process.terminate()
            return 1

    try:
        from argos.config import Config
        from argos.server import create_server

        config = Config.from_environment()
        server = create_server(config)
        address = f"http://127.0.0.1:{config.port}"

        def open_browser() -> None:
            webbrowser.open(address)

        threading.Timer(0.5, open_browser).start()
        print(f"ARGOS est disponible sur {address}")
        server.serve_forever()
        server.server_close()
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as error:
        details = f"{error}\n\n{traceback.format_exc()}"
        log_error(details)
        show_error(f"Impossible de démarrer ARGOS :\n\n{error}\n\nDétails : {log_path}")
        return 1
    finally:
        if ollama_process is not None and ollama_process.poll() is None:
            ollama_process.terminate()
            try:
                ollama_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                ollama_process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
