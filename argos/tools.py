import base64
import binascii
import difflib
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from pypdf import PdfReader
from pypdf.errors import PdfReadError
import pypdfium2 as pdfium


_PDFIUM_LOCK = threading.Lock()


class ToolPermission(str, Enum):
    READ_ONLY = "read_only"
    WRITE = "write"
    EXECUTE = "execute"


class ToolError(Exception):
    status_code = 400


class ToolNotFoundError(ToolError):
    status_code = 404


class ToolAccessError(ToolError):
    status_code = 403


class ToolFileTooLargeError(ToolError):
    status_code = 413


class ToolConflictError(ToolError):
    status_code = 409


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    permission: ToolPermission


class ToolRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, tuple[ToolDefinition, Callable[..., Any]]] = {}

    def register(
        self, definition: ToolDefinition, handler: Callable[..., Any]
    ) -> None:
        if definition.name in self._handlers:
            raise ValueError(f"Outil déjà enregistré : {definition.name}")
        self._handlers[definition.name] = (definition, handler)

    def definitions(self) -> list[dict[str, str]]:
        return [
            {
                **asdict(definition),
                "permission": definition.permission.value,
            }
            for definition, _ in self._handlers.values()
        ]

    def execute(
        self, name: str, *, approved: bool = False, **parameters: Any
    ) -> Any:
        registered = self._handlers.get(name)
        if registered is None:
            raise ToolNotFoundError(f"Outil inconnu : {name}")
        definition, handler = registered
        if (
            definition.permission is not ToolPermission.READ_ONLY
            and not approved
        ):
            raise ToolAccessError(
                f"L'outil « {name} » nécessite une autorisation explicite."
            )
        return handler(**parameters)


class WorkspaceTools:
    MAX_FILE_BYTES = 256 * 1024
    MAX_PDF_BYTES = 10 * 1024 * 1024
    MAX_PDF_PAGES = 100
    MAX_PDF_TEXT_CHARS = 200_000
    MAX_OCR_PAGES = 20
    MAX_OCR_PAGE_SECONDS = 20
    MAX_OCR_TOTAL_SECONDS = 120
    MAX_OCR_IMAGE_DIMENSION = 2048
    MAX_WRITE_BYTES = 64 * 1024
    MAX_REQUIREMENTS_BYTES = 16 * 1024
    MAX_SEARCH_BYTES = 16 * 1024 * 1024
    MAX_FILES = 2000
    MAX_RESULTS = 50
    TEST_TIMEOUT_SECONDS = 120
    INSTALL_TIMEOUT_SECONDS = 300
    MAX_COMMAND_OUTPUT_CHARS = 20000
    MAX_REQUIREMENTS = 50
    MAX_IMAGE_BYTES = 10 * 1024 * 1024
    MAX_CHAT_CONTEXT_CHARS = 8_000
    MAX_CHAT_CONTEXT_FILES = 6
    IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
    IMAGE_MIME_BY_EXTENSION = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }
    REQUIREMENT_PATTERN = re.compile(
        r"^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9.!+_-]*$"
    )
    CREDENTIAL_URL_PATTERN = re.compile(
        r"(https?://)[^\s/@:]+:[^\s/@]+@", re.IGNORECASE
    )
    TEXT_EXTENSIONS = {
        ".bat", ".cfg", ".css", ".csv", ".html", ".ini", ".js", ".json",
        ".md", ".me", ".ps1", ".py", ".sql", ".toml", ".ts", ".tsx",
        ".txt", ".xml", ".yaml", ".yml",
    }
    PDF_EXTENSIONS = {".pdf"}
    READABLE_EXTENSIONS = TEXT_EXTENSIONS | PDF_EXTENSIONS
    IGNORED_NAMES = {
        ".git", ".venv", "__pycache__", "certificates", "certs", "credentials",
        "data", "node_modules", "secret", "secrets", "venv",
    }
    SENSITIVE_NAME_PARTS = ("credential", "password", "private_key", "secret", "token")
    SEARCH_STOP_WORDS = {
        "about", "after", "also", "and", "are", "dans", "des", "does",
        "dont", "du", "elle", "elles", "est", "faire", "fait", "for",
        "from", "have", "how", "into", "its", "les", "leur", "leurs",
        "mais", "mes", "mon", "more", "not", "nous", "our", "pour",
        "quoi", "que", "quel", "quelle", "quelles", "quels", "qui", "quoi",
        "sans", "ses", "son", "sur", "that", "the", "their", "them",
        "there", "these", "this", "those", "with", "what", "when", "where",
        "which", "while", "will", "would", "vous", "your", "dans", "avec",
        "comment", "fichier", "fichiers", "projet", "argos",
    }

    def __init__(self, root: Path):
        try:
            self.root = root.expanduser().resolve()
        except (OSError, RuntimeError) as error:
            raise ValueError("Impossible de résoudre le dossier de travail.") from error
        if not self.root.is_dir():
            raise ValueError(f"Le dossier de travail n'existe pas : {self.root}")

    def register(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolDefinition(
                "workspace.list_files",
                "Liste les fichiers texte et PDF du dossier de travail autorisé.",
                ToolPermission.READ_ONLY,
            ),
            self.list_files,
        )
        registry.register(
            ToolDefinition(
                "workspace.read_file",
                "Lit un fichier texte ou extrait le texte d'un PDF autorisé.",
                ToolPermission.READ_ONLY,
            ),
            self.read_file,
        )
        registry.register(
            ToolDefinition(
                "workspace.ocr_pdf",
                "Extrait explicitement et localement le texte des pages scannées d'un PDF.",
                ToolPermission.READ_ONLY,
            ),
            self.read_pdf_with_ocr,
        )
        registry.register(
            ToolDefinition(
                "workspace.list_images",
                "Liste les images locales prises en charge dans le dossier autorisé.",
                ToolPermission.READ_ONLY,
            ),
            self.list_images,
        )
        registry.register(
            ToolDefinition(
                "workspace.read_image",
                "Lit une image locale prise en charge dans le dossier autorisé.",
                ToolPermission.READ_ONLY,
            ),
            self.read_image,
        )
        registry.register(
            ToolDefinition(
                "workspace.search_files",
                "Recherche un texte dans les fichiers du dossier de travail.",
                ToolPermission.READ_ONLY,
            ),
            self.search_files,
        )
        registry.register(
            ToolDefinition(
                "workspace.write_file",
                "Crée ou remplace un fichier texte dans le dossier autorisé.",
                ToolPermission.WRITE,
            ),
            self.write_file,
        )
        registry.register(
            ToolDefinition(
                "workspace.run_project_tests",
                "Lance uniquement la suite Python du projet dans le dossier autorisé.",
                ToolPermission.EXECUTE,
            ),
            self.run_project_tests,
        )
        registry.register(
            ToolDefinition(
                "workspace.run_project_check",
                "Lance un contrôle fixe autorisé du projet.",
                ToolPermission.EXECUTE,
            ),
            self.run_project_check,
        )
        registry.register(
            ToolDefinition(
                "workspace.install_requirements",
                "Installe les versions épinglées du fichier requirements.txt du projet.",
                ToolPermission.EXECUTE,
            ),
            self.install_requirements,
        )

    def _is_sensitive_name(self, name: str) -> bool:
        lowered = name.lower()
        return (
            lowered in self.IGNORED_NAMES
            or name.startswith(".")
            or any(marker in lowered for marker in self.SENSITIVE_NAME_PARTS)
        )

    def _resolve_in_workspace(self, path: Path) -> Path | None:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError) as error:
            raise ToolAccessError("Le chemin demandé ne peut pas être résolu.") from error
        if resolved != self.root and self.root not in resolved.parents:
            return None
        return resolved

    def _resolve(self, relative_path: str) -> Path:
        if not isinstance(relative_path, str) or len(relative_path) > 1000:
            raise ToolError("Chemin de fichier invalide.")
        if "\0" in relative_path:
            raise ToolError("Chemin de fichier invalide.")

        supplied = Path(relative_path) if relative_path else Path(".")
        if supplied.is_absolute() or supplied.drive:
            raise ToolAccessError("Les chemins absolus ne sont pas autorisés.")
        if ":" in relative_path:
            raise ToolError("Chemin de fichier invalide.")
        if any(
            part == ".." or self._is_sensitive_name(part)
            for part in supplied.parts
        ):
            raise ToolAccessError("Ce chemin est exclu de l'accès V2.")

        resolved = self._resolve_in_workspace(self.root / supplied)
        if resolved is None:
            raise ToolAccessError("Le chemin demandé sort du dossier autorisé.")
        return resolved

    def list_files(self, path: str = "", limit: int = 500) -> list[dict[str, Any]]:
        if not 1 <= limit <= self.MAX_FILES:
            raise ToolError(f"La limite doit être comprise entre 1 et {self.MAX_FILES}.")
        directory = self._resolve(path)
        if not directory.exists():
            raise ToolNotFoundError("Le dossier demandé n'existe pas.")
        if not directory.is_dir():
            raise ToolError("Le chemin demandé n'est pas un dossier.")

        files: list[dict[str, Any]] = []
        visited_directories: set[Path] = set()

        def raise_walk_error(error: OSError) -> None:
            raise ToolError("Impossible de parcourir le dossier demandé.") from error

        for current, directories, filenames in os.walk(
            directory, followlinks=False, onerror=raise_walk_error
        ):
            current_path = Path(current)
            resolved_current = self._resolve_in_workspace(current_path)
            if (
                resolved_current is None
                or resolved_current in visited_directories
            ):
                directories[:] = []
                continue
            visited_directories.add(resolved_current)

            def should_descend(name: str) -> bool:
                candidate = current_path / name
                if self._is_sensitive_name(name) or candidate.is_symlink():
                    return False
                resolved_candidate = self._resolve_in_workspace(candidate)
                return (
                    resolved_candidate is not None
                    and resolved_candidate not in visited_directories
                )

            directories[:] = [
                name for name in directories if should_descend(name)
            ]
            for filename in filenames:
                file_path = current_path / filename
                if (
                    self._is_sensitive_name(filename)
                    or file_path.suffix.lower() not in self.READABLE_EXTENSIONS
                    or file_path.is_symlink()
                    or self._resolve_in_workspace(file_path) is None
                ):
                    continue
                try:
                    size = file_path.stat().st_size
                except OSError as error:
                    raise ToolError(
                        f"Impossible d'inspecter « {file_path.name} »."
                    ) from error
                files.append(
                    {
                        "path": file_path.relative_to(self.root).as_posix(),
                        "size": size,
                    }
                )
                if len(files) >= limit:
                    return sorted(files, key=lambda item: item["path"].casefold())
        return sorted(files, key=lambda item: item["path"].casefold())

    def read_file(self, path: str) -> dict[str, Any]:
        file_path = self._resolve(path)
        if not file_path.exists():
            raise ToolNotFoundError("Le fichier demandé n'existe pas.")
        if not file_path.is_file():
            raise ToolError("Le chemin demandé n'est pas un fichier.")
        suffix = file_path.suffix.lower()
        if suffix not in self.READABLE_EXTENSIONS:
            raise ToolAccessError("Ce type de fichier n'est pas lisible par l'outil V2.")
        if suffix in self.PDF_EXTENSIONS and self._has_symlink_component(path):
            raise ToolAccessError("Les liens symboliques ne sont pas autorisés.")
        max_bytes = (
            self.MAX_PDF_BYTES
            if suffix in self.PDF_EXTENSIONS
            else self.MAX_FILE_BYTES
        )
        try:
            with file_path.open("rb") as stream:
                raw_content = stream.read(max_bytes + 1)
        except OSError as error:
            raise ToolError("Impossible de lire le fichier demandé.") from error
        if len(raw_content) > max_bytes:
            raise ToolFileTooLargeError(
                f"Le fichier dépasse la limite de {max_bytes} octets."
            )
        size = len(raw_content)
        if suffix in self.PDF_EXTENSIONS:
            content = self._extract_pdf_text(raw_content)
        else:
            try:
                content = raw_content.decode("utf-8").replace("\r\n", "\n")
            except UnicodeDecodeError as error:
                raise ToolError("Le fichier n'est pas un texte UTF-8 lisible.") from error
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "size": size,
            "content": content,
        }

    def _has_symlink_component(self, relative_path: str) -> bool:
        current = self.root
        for part in Path(relative_path).parts:
            if part in {"", "."}:
                continue
            current /= part
            if current.is_symlink():
                return True
        return False

    def _extract_pdf_text(self, raw_content: bytes) -> str:
        try:
            reader = PdfReader(BytesIO(raw_content), strict=False)
            if reader.is_encrypted:
                raise ToolAccessError(
                    "Les PDF protégés par mot de passe ne sont pas pris en charge."
                )
            pages = reader.pages
            if len(pages) > self.MAX_PDF_PAGES:
                raise ToolFileTooLargeError(
                    f"Le PDF dépasse la limite de {self.MAX_PDF_PAGES} pages."
                )

            extracted_pages: list[str] = []
            total_chars = 0
            for page_number, page in enumerate(pages, start=1):
                page_text = (page.extract_text() or "").strip()
                if not page_text:
                    continue
                page_content = f"[Page {page_number}]\n{page_text}"
                total_chars += len(page_content) + 2
                if total_chars > self.MAX_PDF_TEXT_CHARS:
                    raise ToolFileTooLargeError(
                        "Le texte extrait du PDF dépasse la limite autorisée."
                    )
                extracted_pages.append(page_content)
        except ToolError:
            raise
        except (PdfReadError, UnicodeDecodeError, ValueError, KeyError) as error:
            raise ToolError(
                "Le PDF est invalide ou son texte ne peut pas être extrait."
            ) from error

        if not extracted_pages:
            raise ToolError(
                "Aucun texte extractible dans ce PDF. "
                "Les pages scannées ne sont pas traitées par OCR."
            )
        return "\n\n".join(extracted_pages)

    def read_pdf_with_ocr(self, path: str) -> dict[str, Any]:
        file_path = self._resolve(path)
        if file_path.suffix.lower() not in self.PDF_EXTENSIONS:
            raise ToolError("L'OCR ne prend en charge que les fichiers PDF.")
        if not file_path.exists():
            raise ToolNotFoundError("Le PDF demandé n'existe pas.")
        if not file_path.is_file():
            raise ToolError("Le chemin demandé n'est pas un fichier.")

        try:
            raw_content = file_path.read_bytes()
        except OSError as error:
            raise ToolError("Impossible de lire le PDF demandé.") from error
        if len(raw_content) > self.MAX_PDF_BYTES:
            raise ToolFileTooLargeError(
                f"Le PDF dépasse la limite de {self.MAX_PDF_BYTES} octets."
            )

        try:
            reader = PdfReader(BytesIO(raw_content), strict=False)
            if reader.is_encrypted:
                raise ToolAccessError(
                    "Les PDF protégés par mot de passe ne sont pas pris en charge."
                )
            pages = reader.pages
            if len(pages) > self.MAX_PDF_PAGES:
                raise ToolFileTooLargeError(
                    f"Le PDF dépasse la limite de {self.MAX_PDF_PAGES} pages."
                )

            extracted_pages: list[str] = []
            total_chars = 0
            ocr_page_count = 0
            executable: str | None = None
            languages: str | None = None
            tessdata_dir: Path | None = None
            ocr_started_at: float | None = None
            with _PDFIUM_LOCK:
                document = pdfium.PdfDocument(raw_content)
                try:
                    for page_number, page in enumerate(pages, start=1):
                        page_text = (page.extract_text() or "").strip()
                        if not page_text:
                            if ocr_started_at is None:
                                ocr_started_at = time.monotonic()
                            ocr_page_count += 1
                            if ocr_page_count > self.MAX_OCR_PAGES:
                                raise ToolFileTooLargeError(
                                    "L'OCR est limité à "
                                    f"{self.MAX_OCR_PAGES} pages scannées par PDF."
                                )
                            if executable is None or languages is None:
                                executable, languages, tessdata_dir = (
                                    self._tesseract_ocr_config()
                                )
                            image = self._render_pdf_page(document, page_number - 1)
                            remaining_seconds = (
                                self.MAX_OCR_TOTAL_SECONDS
                                - (time.monotonic() - ocr_started_at)
                            )
                            if remaining_seconds <= 0:
                                raise ToolError(
                                    "L'OCR du document a dépassé le délai total autorisé."
                                )
                            page_text = self._run_tesseract_ocr(
                                image,
                                executable,
                                languages,
                                tessdata_dir,
                                min(self.MAX_OCR_PAGE_SECONDS, remaining_seconds),
                            )
                        if not page_text:
                            continue
                        page_content = f"[Page {page_number}]\n{page_text}"
                        total_chars += len(page_content) + 2
                        if total_chars > self.MAX_PDF_TEXT_CHARS:
                            raise ToolFileTooLargeError(
                                "Le texte extrait du PDF dépasse la limite autorisée."
                            )
                        extracted_pages.append(page_content)
                finally:
                    document.close()
        except ToolError:
            raise
        except (
            PdfReadError,
            UnicodeDecodeError,
            ValueError,
            KeyError,
            OSError,
            pdfium.PdfiumError,
        ) as error:
            raise ToolError(
                "Le PDF est invalide ou ses pages ne peuvent pas être lues."
            ) from error

        if not extracted_pages:
            raise ToolError(
                "Aucun texte n'a été détecté dans le PDF. Vérifie la qualité "
                "des pages et la présence des données françaises de Tesseract."
            )
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "size": len(raw_content),
            "content": "\n\n".join(extracted_pages),
            "ocr_pages": ocr_page_count,
        }

    def _render_pdf_page(self, document: Any, page_number: int) -> bytes:
        page = document.get_page(page_number)
        try:
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise ToolError("Une page du PDF a des dimensions invalides.")
            scale = min(
                2.0,
                self.MAX_OCR_IMAGE_DIMENSION / max(width, height),
            )
            bitmap = page.render(scale=scale)
            try:
                image = bitmap.to_pil()
                output = BytesIO()
                image.save(output, format="PNG")
                return output.getvalue()
            finally:
                bitmap.close()
        finally:
            page.close()

    @staticmethod
    def _tesseract_ocr_config() -> tuple[str, str, Path | None]:
        configured_executable = os.environ.get("ARGOS_TESSERACT_PATH")
        executable = configured_executable or shutil.which("tesseract")
        if executable is None and os.name == "nt":
            program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
            default_executable = Path(program_files) / "Tesseract-OCR" / "tesseract.exe"
            if default_executable.is_file():
                executable = str(default_executable)
        if executable is None:
            raise ToolError(
                "Tesseract OCR n'est pas installé. Installe Tesseract 5 "
                "et les données linguistiques françaises."
            )
        if configured_executable and not Path(executable).is_file():
            raise ToolError("Le chemin ARGOS_TESSERACT_PATH est invalide.")

        configured_tessdata = os.environ.get("ARGOS_TESSDATA_DIR")
        tessdata_dir: Path | None = None
        if configured_tessdata:
            tessdata_dir = Path(configured_tessdata).expanduser()
            if not tessdata_dir.is_dir():
                raise ToolError("Le dossier ARGOS_TESSDATA_DIR est introuvable.")
        else:
            local_app_data = os.environ.get("LOCALAPPDATA")
            if local_app_data:
                local_tessdata_dir = Path(local_app_data) / "Argos" / "tessdata"
                if (local_tessdata_dir / "fra.traineddata").is_file():
                    tessdata_dir = local_tessdata_dir

        language_command = [executable, "--list-langs"]
        if tessdata_dir is not None:
            language_command.extend(["--tessdata-dir", str(tessdata_dir)])
        try:
            result = subprocess.run(
                language_command,
                capture_output=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ToolError("Impossible de vérifier les langues de Tesseract.") from error
        if result.returncode != 0:
            raise ToolError("Tesseract n'a pas pu lister ses langues disponibles.")
        output = result.stdout.decode("utf-8", errors="replace")
        available = set(output.splitlines()[1:])
        if "fra" not in available:
            raise ToolError(
                "Les données françaises de Tesseract sont absentes. "
                "Installe le fichier fra.traineddata ou configure "
                "ARGOS_TESSDATA_DIR."
            )
        languages = "fra+eng" if "eng" in available else "fra"
        return executable, languages, tessdata_dir

    def _run_tesseract_ocr(
        self,
        image: bytes,
        executable: str,
        languages: str,
        tessdata_dir: Path | None,
        timeout_seconds: float,
    ) -> str:
        command = [
            executable,
            "stdin",
            "stdout",
            "-l",
            languages,
            "--psm",
            "3",
        ]
        if tessdata_dir is not None:
            command.extend(["--tessdata-dir", str(tessdata_dir)])
        command.append("quiet")
        try:
            result = subprocess.run(
                command,
                input=image,
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ToolError(
                "L'OCR d'une page a dépassé le délai autorisé."
            ) from error
        except OSError as error:
            raise ToolError("Impossible de lancer Tesseract OCR.") from error
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise ToolError(
                f"Tesseract OCR a échoué : {detail[:300] or 'erreur inconnue'}."
            )
        return result.stdout.decode("utf-8", errors="replace").strip()

    def list_images(self, path: str = "", limit: int = 500) -> list[dict[str, Any]]:
        if not 1 <= limit <= self.MAX_FILES:
            raise ToolError(f"La limite doit être comprise entre 1 et {self.MAX_FILES}.")
        directory = self._resolve(path)
        if not directory.exists():
            raise ToolNotFoundError("Le dossier demandé n'existe pas.")
        if not directory.is_dir():
            raise ToolError("Le chemin demandé n'est pas un dossier.")

        images = []
        for current, directories, filenames in os.walk(
            directory, followlinks=False
        ):
            current_path = Path(current)
            resolved_current = self._resolve_in_workspace(current_path)
            if resolved_current is None:
                directories[:] = []
                continue
            directories[:] = [
                name for name in directories
                if not self._is_sensitive_name(name)
                and not (current_path / name).is_symlink()
            ]
            for filename in filenames:
                file_path = current_path / filename
                if (
                    self._is_sensitive_name(filename)
                    or file_path.suffix.lower() not in self.IMAGE_EXTENSIONS
                    or file_path.is_symlink()
                    or self._resolve_in_workspace(file_path) is None
                ):
                    continue
                try:
                    size = file_path.stat().st_size
                    if size > self.MAX_IMAGE_BYTES:
                        continue
                    with file_path.open("rb") as stream:
                        header = stream.read(12)
                except OSError as error:
                    raise ToolError(
                        f"Impossible d'inspecter « {file_path.name} »."
                    ) from error
                suffix = file_path.suffix.lower()
                if self._detect_image_mime(header) != self.IMAGE_MIME_BY_EXTENSION[suffix]:
                    continue
                images.append({
                    "path": file_path.relative_to(self.root).as_posix(),
                    "size": size,
                })
                if len(images) >= limit:
                    return sorted(images, key=lambda item: item["path"].casefold())
        return sorted(images, key=lambda item: item["path"].casefold())

    def read_image(self, path: str) -> dict[str, Any]:
        file_path = self._resolve(path)
        if not file_path.exists():
            raise ToolNotFoundError("L'image demandée n'existe pas.")
        if not file_path.is_file():
            raise ToolError("Le chemin demandé n'est pas une image.")
        if file_path.is_symlink():
            raise ToolAccessError("Les liens symboliques ne sont pas autorisés.")
        if file_path.suffix.lower() not in self.IMAGE_EXTENSIONS:
            raise ToolAccessError(
                "Seules les images PNG, JPEG et WebP sont prises en charge."
            )
        try:
            raw = file_path.read_bytes()
        except OSError as error:
            raise ToolError("Impossible de lire l'image demandée.") from error
        if len(raw) > self.MAX_IMAGE_BYTES:
            raise ToolFileTooLargeError(
                f"L'image dépasse la limite de {self.MAX_IMAGE_BYTES} octets."
            )
        suffix = file_path.suffix.lower()
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            **self._image_payload(raw, self.IMAGE_MIME_BY_EXTENSION[suffix]),
        }

    def validate_image_data(self, encoded: str, mime: str) -> dict[str, Any]:
        if not isinstance(encoded, str) or not encoded:
            raise ToolError("Les données de l'image sont invalides.")
        max_encoded_chars = 4 * ((self.MAX_IMAGE_BYTES + 2) // 3)
        if len(encoded) > max_encoded_chars:
            raise ToolFileTooLargeError(
                f"L'image dépasse la limite de {self.MAX_IMAGE_BYTES} octets."
            )
        if (
            not isinstance(mime, str)
            or mime not in self.IMAGE_MIME_BY_EXTENSION.values()
        ):
            raise ToolError("Le type de l'image n'est pas pris en charge.")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ToolError("Les données encodées de l'image sont invalides.") from error
        return self._image_payload(raw, mime)

    def _image_payload(
        self, raw: bytes, expected_mime: str | None = None
    ) -> dict[str, Any]:
        if len(raw) > self.MAX_IMAGE_BYTES:
            raise ToolFileTooLargeError(
                f"L'image dépasse la limite de {self.MAX_IMAGE_BYTES} octets."
            )
        mime = self._detect_image_mime(raw)
        if mime is None:
            raise ToolError("Le contenu n'est pas une image PNG, JPEG ou WebP valide.")
        if expected_mime is not None and mime != expected_mime:
            raise ToolError("Le contenu ne correspond pas au type d'image déclaré.")
        return {
            "size": len(raw),
            "mime": mime,
            "base64": base64.b64encode(raw).decode("ascii"),
        }

    @staticmethod
    def _detect_image_mime(raw: bytes) -> str | None:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if len(raw) >= 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
            return "image/webp"
        return None

    def _writable_path(self, relative_path: str) -> Path:
        if not isinstance(relative_path, str) or not relative_path:
            raise ToolError("Le chemin du fichier est obligatoire.")
        supplied = Path(relative_path)
        if supplied.is_absolute() or supplied.drive:
            raise ToolAccessError("Les chemins absolus ne sont pas autorisés.")
        current = self.root
        for part in supplied.parts:
            current = current / part
            if current.is_symlink():
                raise ToolAccessError("Les liens symboliques ne sont pas modifiables.")

        file_path = self._resolve(relative_path)
        if file_path == self.root or file_path.suffix.lower() not in self.TEXT_EXTENSIONS:
            raise ToolAccessError("Ce type de fichier n'est pas modifiable par l'outil V2.")
        if not file_path.parent.is_dir():
            raise ToolNotFoundError("Le dossier parent du fichier n'existe pas.")
        if file_path.exists() and not file_path.is_file():
            raise ToolError("Le chemin demandé n'est pas un fichier.")
        return file_path

    def available_write_directories(self) -> list[str]:
        directories = {"."}
        for item in self.list_files(limit=self.MAX_FILES):
            parent = Path(item["path"]).parent
            while parent != Path("."):
                directories.add(parent.as_posix())
                parent = parent.parent
        return sorted(directories, key=str.casefold)[:100]

    def available_write_files(self) -> list[str]:
        return [
            item["path"]
            for item in self.list_files(limit=self.MAX_FILES)
            if Path(item["path"]).suffix.lower() in self.TEXT_EXTENSIONS
        ]

    def preview_write(self, path: str, content: str) -> dict[str, Any]:
        if not isinstance(content, str):
            raise ToolError("Le contenu du fichier doit être du texte.")
        try:
            encoded = content.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ToolError("Le contenu ne peut pas être encodé en UTF-8.") from error
        if len(encoded) > self.MAX_WRITE_BYTES:
            raise ToolFileTooLargeError(
                f"Le contenu dépasse la limite de {self.MAX_WRITE_BYTES} octets."
            )

        file_path = self._writable_path(path)
        existing = b""
        expected_hash = None
        if file_path.exists():
            try:
                existing = file_path.read_bytes()
            except OSError as error:
                raise ToolError("Impossible de lire le fichier à modifier.") from error
            if len(existing) > self.MAX_FILE_BYTES:
                raise ToolFileTooLargeError(
                    f"Le fichier dépasse la limite de {self.MAX_FILE_BYTES} octets."
                )
            try:
                old_content = existing.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ToolError("Le fichier existant n'est pas un texte UTF-8.") from error
            expected_hash = hashlib.sha256(existing).hexdigest()
        else:
            old_content = ""

        if existing == encoded and file_path.exists():
            raise ToolError("Le fichier contient déjà le contenu proposé.")
        diff = "".join(
            difflib.unified_diff(
                old_content.splitlines(keepends=True),
                content.splitlines(keepends=True),
                fromfile=f"a/{file_path.relative_to(self.root).as_posix()}",
                tofile=f"b/{file_path.relative_to(self.root).as_posix()}",
            )
        )
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "exists": file_path.exists(),
            "content": content,
            "expected_hash": expected_hash,
            "preview": diff or "(fichier vide)",
        }

    def preview_delete(self, path: str) -> dict[str, Any]:
        file_path = self._writable_path(path)
        if not file_path.exists():
            raise ToolNotFoundError("Le fichier à supprimer n'existe pas.")
        try:
            content = file_path.read_bytes()
        except OSError as error:
            raise ToolError("Impossible de lire le fichier à supprimer.") from error
        if len(content) > self.MAX_FILE_BYTES:
            raise ToolFileTooLargeError(
                f"Le fichier dépasse la limite de {self.MAX_FILE_BYTES} octets."
            )
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ToolError("Le fichier à supprimer n'est pas un texte UTF-8.") from error
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "content": content,
            "text": text,
        }

    def delete_file(self, path: str, expected_hash: str) -> dict[str, Any]:
        preview = self.preview_delete(path)
        if preview["sha256"] != expected_hash:
            raise ToolConflictError(
                "Le fichier a changé depuis l'aperçu. Génère une nouvelle proposition."
            )
        file_path = self._writable_path(path)
        try:
            file_path.unlink()
        except OSError as error:
            raise ToolError("Impossible de supprimer le fichier demandé.") from error
        if file_path.exists():
            raise ToolError("Le fichier est toujours présent après la suppression.")
        return {
            "path": preview["path"],
            "size": preview["size"],
            "content": preview["content"],
            "sha256": preview["sha256"],
            "verified": True,
        }

    def restore_file(self, path: str, content: bytes, expected_hash: str) -> dict[str, Any]:
        file_path = self._writable_path(path)
        if not isinstance(content, bytes) or len(content) > self.MAX_FILE_BYTES:
            raise ToolFileTooLargeError("La sauvegarde à restaurer est invalide.")
        if hashlib.sha256(content).hexdigest() != expected_hash:
            raise ToolConflictError("La sauvegarde de corbeille est invalide.")
        if file_path.exists():
            try:
                current = file_path.read_bytes()
            except OSError as error:
                raise ToolError("Impossible de vérifier le fichier existant.") from error
            if hashlib.sha256(current).hexdigest() == expected_hash:
                return {
                    "path": file_path.relative_to(self.root).as_posix(),
                    "size": len(current),
                    "verified": True,
                    "already_restored": True,
                }
            raise ToolConflictError(
                "Un fichier différent existe déjà à cet emplacement. "
                "Il ne sera pas remplacé."
            )
        verified = self._atomic_write(file_path, content)
        if not verified:
            raise ToolError("Le fichier restauré ne correspond pas à sa sauvegarde.")
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "size": len(content),
            "verified": True,
            "already_restored": False,
        }

    def write_file(
        self, path: str, content: str, expected_hash: str | None
    ) -> dict[str, Any]:
        preview = self.preview_write(path, content)
        if preview["expected_hash"] != expected_hash:
            raise ToolConflictError(
                "Le fichier a changé depuis l'aperçu. Génère une nouvelle proposition."
            )

        file_path = self._writable_path(path)
        encoded = content.encode("utf-8")
        verified = self._atomic_write(file_path, encoded)
        if not verified:
            raise ToolError("Le contenu écrit ne correspond pas à l'aperçu.")
        return {
            "path": file_path.relative_to(self.root).as_posix(),
            "bytes": len(encoded),
            "verified": True,
        }

    def _atomic_write(self, file_path: Path, content: bytes) -> bool:
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=file_path.parent,
                prefix=".argos-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_path = Path(stream.name)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, file_path)
            temporary_path = None
            return file_path.read_bytes() == content
        except OSError as error:
            raise ToolError("Impossible d'écrire le fichier demandé.") from error
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as error:
                    raise ToolError(
                        "Impossible de nettoyer le fichier temporaire."
                    ) from error

    def preview_project_tests(self) -> dict[str, str]:
        return self.preview_project_check("python_tests")

    def preview_project_check(self, check: str) -> dict[str, str]:
        command = self._project_check_command(check)
        return {
            "command": subprocess.list2cmdline(command),
            "warning": self._project_check_warning(check),
            "target": self._project_check_target(check),
        }

    def _project_check_command(self, check: str) -> list[str]:
        if check == "python_tests":
            if not (self.root / "tests").is_dir():
                raise ToolNotFoundError(
                    "Le dossier tests est introuvable dans le projet."
                )
            return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
        if check == "python_compile":
            if not (self.root / "argos").is_dir():
                raise ToolNotFoundError("Le dossier argos est introuvable dans le projet.")
            if not (self.root / "tests").is_dir():
                raise ToolNotFoundError("Le dossier tests est introuvable dans le projet.")
            return [sys.executable, "-m", "compileall", "-q", "argos", "tests"]
        if check == "javascript_syntax":
            node = shutil.which("node")
            if node is None:
                raise ToolNotFoundError("Node.js n'est pas installé.")
            if not (self.root / "web" / "app.js").is_file():
                raise ToolNotFoundError("Le fichier web/app.js est introuvable.")
            return [node, "--check", "web/app.js"]
        raise ToolAccessError("Ce contrôle de projet n'est pas autorisé.")

    @staticmethod
    def _project_check_warning(check: str) -> str:
        if check == "python_tests":
            return (
                "Les tests sont du code exécuté : vérifie-les avant de confirmer."
            )
        if check == "python_compile":
            return "Compile les sources Python et crée les caches __pycache__."
        return "Vérifie uniquement la syntaxe JavaScript de web/app.js."

    @staticmethod
    def _project_check_target(check: str) -> str:
        if check == "python_tests":
            return "tests/"
        if check == "python_compile":
            return "argos/ et tests/"
        return "web/app.js"

    def run_project_tests(self) -> dict[str, Any]:
        return self.run_project_check("python_tests")

    def run_project_check(self, check: str) -> dict[str, Any]:
        self.preview_project_check(check)
        command = self._project_check_command(check)
        result = self._run_fixed_command(command, self.TEST_TIMEOUT_SECONDS)
        result["check"] = check
        return result

    def _run_fixed_command(
        self, command: list[str], timeout: int
    ) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                command,
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                shell=False,
            )
        except subprocess.TimeoutExpired as error:
            raise ToolError(
                f"La commande dépasse le délai de {timeout} secondes."
            ) from error
        except OSError as error:
            raise ToolError("Impossible de lancer le contrôle du projet.") from error
        output = (completed.stdout + completed.stderr).strip()
        if len(output) > self.MAX_COMMAND_OUTPUT_CHARS:
            output = output[-self.MAX_COMMAND_OUTPUT_CHARS :]
        return {
            "exit_code": completed.returncode,
            "verified": completed.returncode == 0,
            "output": output,
        }

    def preview_install_requirements(self) -> dict[str, Any]:
        manifest = self._writable_path("requirements.txt")
        if not manifest.is_file():
            raise ToolNotFoundError("requirements.txt est introuvable dans le projet.")
        try:
            content = manifest.read_bytes()
        except OSError as error:
            raise ToolError("Impossible de lire requirements.txt.") from error
        if len(content) > self.MAX_REQUIREMENTS_BYTES:
            raise ToolFileTooLargeError(
                "requirements.txt dépasse la limite autorisée."
            )
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ToolError("requirements.txt n'est pas un texte UTF-8.") from error

        requirements: list[str] = []
        seen_names: set[str] = set()
        for line in text.splitlines():
            item = line.strip()
            if not item or item.startswith("#"):
                continue
            if not self.REQUIREMENT_PATTERN.fullmatch(item):
                raise ToolAccessError(
                    "Seules les dépendances épinglées sous la forme "
                    "nom==version sont autorisées."
                )
            name = item.split("==", 1)[0].casefold()
            if name in seen_names:
                raise ToolError("requirements.txt contient un doublon.")
            seen_names.add(name)
            requirements.append(item)
            if len(requirements) > self.MAX_REQUIREMENTS:
                raise ToolError("requirements.txt contient trop de dépendances.")
        if not requirements:
            raise ToolError("requirements.txt ne contient aucune dépendance.")

        command = [sys.executable, "-m", "pip", "install"]
        if sys.prefix == sys.base_prefix:
            command.append("--user")
        command.extend(["--disable-pip-version-check", "--no-input", "-r", "requirements.txt"])
        return {
            "requirements": requirements,
            "sha256": hashlib.sha256(content).hexdigest(),
            "command": subprocess.list2cmdline(command),
        }

    def install_requirements(self, expected_hash: str) -> dict[str, Any]:
        preview = self.preview_install_requirements()
        if preview["sha256"] != expected_hash:
            raise ToolConflictError(
                "requirements.txt a changé depuis l'aperçu. Prépare une nouvelle action."
            )
        command = [sys.executable, "-m", "pip", "install"]
        if sys.prefix == sys.base_prefix:
            command.append("--user")
        command.extend(["--disable-pip-version-check", "--no-input", "-r", "requirements.txt"])
        result = self._run_fixed_command(
            command, self.INSTALL_TIMEOUT_SECONDS
        )
        result["output"] = self.CREDENTIAL_URL_PATTERN.sub(
            r"\1[identifiants masqués]@", result["output"]
        )
        result["requirements"] = preview["requirements"]
        result["command"] = preview["command"]
        return result

    def search_files(
        self, query: str, path: str = "", limit: int = 20
    ) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ToolError("La recherche doit contenir entre 1 et 200 caractères.")
        if not 1 <= limit <= self.MAX_RESULTS:
            raise ToolError(f"La limite doit être comprise entre 1 et {self.MAX_RESULTS}.")
        matches: list[dict[str, Any]] = []
        query_folded = query.casefold()
        scanned_bytes = 0
        for item in self.list_files(path, self.MAX_FILES):
            suffix = Path(item["path"]).suffix.lower()
            max_bytes = (
                self.MAX_PDF_BYTES
                if suffix in self.PDF_EXTENSIONS
                else self.MAX_FILE_BYTES
            )
            if item["size"] > max_bytes:
                continue
            scanned_bytes += item["size"]
            if scanned_bytes > self.MAX_SEARCH_BYTES:
                raise ToolError(
                    "La recherche dépasse sa limite de taille. Précise le dossier."
                )
            file_data = self.read_file(item["path"])
            for line_number, line in enumerate(file_data["content"].splitlines(), 1):
                if query_folded in line.casefold():
                    matches.append(
                        {
                            "path": item["path"],
                            "line": line_number,
                            "text": line[:500],
                        }
                    )
                    if len(matches) >= limit:
                        return matches
        return matches

    def find_relevant_file_excerpts(
        self,
        query: str,
        limit: int = MAX_CHAT_CONTEXT_FILES,
        max_chars: int = MAX_CHAT_CONTEXT_CHARS,
    ) -> list[dict[str, Any]]:
        """Return a small, ranked set of read-only workspace excerpts for chat."""
        if not isinstance(query, str) or not query.strip() or len(query) > 12_000:
            raise ToolError("La recherche locale doit contenir de 1 à 12 000 caractères.")
        if not 1 <= limit <= self.MAX_CHAT_CONTEXT_FILES:
            raise ToolError(
                f"Le nombre de fichiers doit être compris entre 1 et {self.MAX_CHAT_CONTEXT_FILES}."
            )
        if not 500 <= max_chars <= self.MAX_CHAT_CONTEXT_CHARS:
            raise ToolError(
                f"Le contexte local est limité à {self.MAX_CHAT_CONTEXT_CHARS} caractères."
            )

        terms = list(dict.fromkeys(
            term
            for term in re.findall(r"[^\W\d_]{3,}", query.casefold(), flags=re.UNICODE)
            if term not in self.SEARCH_STOP_WORDS
        ))[:16]
        if not terms:
            return []

        files = self.list_files(limit=self.MAX_FILES)
        files.sort(
            key=lambda item: (
                -sum(term in item["path"].casefold() for term in terms),
                item["path"].casefold(),
            )
        )
        scanned_bytes = 0
        ranked: list[tuple[int, str, list[dict[str, Any]]]] = []
        for item in files:
            suffix = Path(item["path"]).suffix.lower()
            max_file_bytes = (
                self.MAX_PDF_BYTES
                if suffix in self.PDF_EXTENSIONS
                else self.MAX_FILE_BYTES
            )
            if item["size"] > max_file_bytes:
                continue
            if scanned_bytes + item["size"] > self.MAX_SEARCH_BYTES:
                break
            scanned_bytes += item["size"]
            try:
                file_data = self.read_file(item["path"])
            except ToolError:
                continue

            line_hits: list[tuple[int, int, str]] = []
            all_matches: set[str] = set()
            for line_number, line in enumerate(file_data["content"].splitlines(), 1):
                folded = line.casefold()
                matched_terms = [term for term in terms if term in folded]
                if not matched_terms:
                    continue
                all_matches.update(matched_terms)
                score = len(matched_terms) * 100 + sum(
                    min(folded.count(term), 3) for term in matched_terms
                )
                line_hits.append((score, line_number, line.strip()[:500]))
            if not line_hits:
                continue

            line_hits.sort(key=lambda hit: (-hit[0], hit[1]))
            matches = [
                {"line": line_number, "text": text}
                for _, line_number, text in line_hits[:2]
            ]
            file_score = len(all_matches) * 1_000 + sum(
                score for score, _, _ in line_hits[:2]
            )
            ranked.append((file_score, item["path"], matches))

        ranked.sort(key=lambda item: (-item[0], item[1].casefold()))
        excerpts: list[dict[str, Any]] = []
        remaining_chars = max_chars
        for _, path, matches in ranked:
            selected_matches = []
            for match in matches:
                text = match["text"][: min(500, remaining_chars)]
                if not text:
                    break
                selected_matches.append({"line": match["line"], "text": text})
                remaining_chars -= len(text)
            if selected_matches:
                excerpts.append({"path": path, "matches": selected_matches})
            if len(excerpts) >= limit or remaining_chars <= 0:
                break
        return excerpts
