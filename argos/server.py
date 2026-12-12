import json
import logging
import re
import sys
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from argos.audio import (
    MAX_AUDIO_BYTES,
    SUPPORTED_AUDIO_TYPES,
    AudioTranscriber,
    AudioTranscriptionError,
)
from argos.brain import Brain
from argos.config import Config
from argos.correction import MissionCorrectionError
from argos.evaluation import MissionEvaluationError
from argos.execution import MissionActionError, MissionExecutor
from argos.modes import MODES
from argos.models import ModelError, OllamaModel
from argos.planning import (
    MAX_MISSION_GOAL_LENGTH,
    MAX_SELECTED_EXPERIENCES,
    MissionPlanningError,
)
from argos.persona import Persona
from argos.portable import PortableModels
from argos.software_workflows import (
    SoftwareActionPlanner,
    SoftwareWorkflowError,
    SoftwareWorkflowService,
    WindowsDesktopAdapter,
    is_loopback_url,
)
from argos.storage import Storage
from argos.tools import (
    ToolConflictError,
    ToolDefinition,
    ToolError,
    ToolPermission,
    ToolRegistry,
    WorkspaceTools,
)
from argos.web_research import MAX_QUERY_LENGTH, WebResearch, WebResearchError


LOGGER = logging.getLogger("argos")
if getattr(sys, "frozen", False):
    _bundled_web = getattr(sys, "_MEIPASS", None)
    WEB_ROOT = Path(_bundled_web) / "web" if _bundled_web else Path(sys.executable).resolve().parent / "web"
else:
    WEB_ROOT = Path(__file__).resolve().parent.parent / "web"
MAX_BODY_SIZE = 1_000_000
MAX_CHAT_BODY_SIZE = 14 * 1024 * 1024
_SAFE_KEY = re.compile(r"^[A-Za-z0-9_-]{1,60}$")


def _parse_interface_command(message: str) -> str | None:
    normalized = re.sub(r"[^a-z0-9]+", " ", message.lower(), flags=re.UNICODE)
    normalized = " ".join(normalized.split())
    if normalized in {
        "passe sur l interface 1",
        "passer sur l interface 1",
        "ouvre l interface 1",
        "affiche l interface 1",
        "mode interface 1",
    }:
        return "1"
    if normalized in {
        "passe sur l interface 2",
        "passer sur l interface 2",
        "ouvre l interface 2",
        "affiche l interface 2",
        "mode interface 2",
        "reviens a l interface 2",
    }:
        return "2"
    return None


def _is_information_request(message: str) -> bool:
    """Recognise questions for which an automatic Web lookup is useful."""
    if "?" in message:
        return True
    normalized = unicodedata.normalize("NFKD", message.casefold())
    normalized = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )
    words = set(re.findall(r"[a-z0-9]+", normalized))
    information_words = {
        "actualite", "aujourd", "cherche", "chercher",
        "compare", "comparer", "combien", "definition", "definis", "definir",
        "explique", "expliquer", "info", "information", "liste", "listez",
        "prix", "pourquoi", "quand", "quel", "quelle", "quelles", "quels",
        "qui", "quoi", "recherche", "trouve", "trouver", "where", "what",
        "when", "which", "who", "why", "how",
    }
    return bool(words & information_words)


def make_handler(
    config: Config,
    storage: Storage,
    brain: Brain,
    web_research: WebResearch | None = None,
    audio_transcriber: AudioTranscriber | None = None,
):
    tools = ToolRegistry()
    workspace_tools = WorkspaceTools(config.workspace_root)
    workspace_tools.register(tools)

    def delete_file_with_backup(path: str, expected_hash: str) -> dict[str, Any]:
        preview = workspace_tools.preview_delete(path)
        if preview["sha256"] != expected_hash:
            raise ToolConflictError(
                "Le fichier a changé depuis l'aperçu. Génère une nouvelle proposition."
            )
        trash_id = storage.create_workspace_trash(
            preview["path"],
            preview["content"],
            preview["sha256"],
        )
        try:
            deleted = workspace_tools.delete_file(path, expected_hash)
        except ToolError:
            storage.delete_workspace_trash(trash_id)
            raise
        return {
            "path": deleted["path"],
            "size": deleted["size"],
            "verified": deleted["verified"],
            "trash_id": trash_id,
        }

    tools.register(
        ToolDefinition(
            "workspace.delete_file",
            "Supprime un seul fichier texte après sauvegarde dans la corbeille ARGOS.",
            ToolPermission.WRITE,
        ),
        delete_file_with_backup,
    )
    mission_executor = MissionExecutor(
        tools,
        workspace_tools,
        brain.mission_action_planner,
    )
    software_workflow_service = None
    if sys.platform == "win32":
        def generate_software_action(
            messages: list[dict[str, str]],
            images: list[str],
        ) -> str:
            if not is_loopback_url(config.ollama_url):
                raise SoftwareWorkflowError(
                    "Les captures d'écran des logiciels ne sont envoyées qu'à "
                    "Ollama local. Configure une adresse de boucle locale pour "
                    "utiliser cette fonction.",
                    403,
                )
            return brain.model_manager.generate_multimodal_for_mode(
                "vision",
                messages,
                images,
            )

        software_workflow_service = SoftwareWorkflowService(
            WindowsDesktopAdapter(),
            SoftwareActionPlanner(generate_software_action),
        )
    web_research_service = (
        web_research if web_research is not None else WebResearch()
    )
    audio_transcription_service = (
        audio_transcriber
        if audio_transcriber is not None
        else AudioTranscriber(config.whisper_models_dir)
    )
    portable_models = PortableModels(config.models_root)

    class ArgosHandler(BaseHTTPRequestHandler):
        server_version = "ARGOS/0.1"

        def log_message(self, format_string: str, *args: Any) -> None:
            LOGGER.info("%s - %s", self.address_string(), format_string % args)

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _valid_origin(self) -> bool:
            host = self.headers.get("Host", "")
            allowed_hosts = {
                f"127.0.0.1:{config.port}",
                f"localhost:{config.port}",
                f"[::1]:{config.port}",
            }
            if host.lower() not in allowed_hosts:
                return False
            origin = self.headers.get("Origin")
            if not origin:
                return True
            return urlparse(origin).netloc.lower() == host.lower()

        def _body(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise ValueError("En-tête Content-Length invalide.") from error
            max_size = (
                MAX_CHAT_BODY_SIZE
                if urlparse(self.path).path == "/api/chat"
                else MAX_BODY_SIZE
            )
            if length < 0 or length > max_size:
                raise ValueError("Requête trop volumineuse.")
            if length == 0:
                raise ValueError("Le corps JSON est obligatoire.")
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as error:
                raise ValueError("Corps JSON invalide.") from error
            if not isinstance(data, dict):
                raise ValueError("Le corps JSON doit être un objet.")
            return data

        def _audio_body(self) -> tuple[bytes, str]:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise ValueError("En-tête Content-Length invalide.") from error
            if length <= 0:
                raise ValueError("Le fichier audio est vide.")
            if length > MAX_AUDIO_BYTES:
                raise AudioTranscriptionError(
                    f"L'audio dépasse la limite de {MAX_AUDIO_BYTES} octets.",
                    413,
                )
            mime_type = (
                self.headers.get("Content-Type", "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            if mime_type not in SUPPORTED_AUDIO_TYPES:
                raise ValueError("Ce format audio n'est pas pris en charge.")
            audio = self.rfile.read(length)
            if len(audio) != length:
                raise ValueError("Le transfert du fichier audio est incomplet.")
            return audio, mime_type

        def _text(self, data: dict[str, Any], key: str, limit: int) -> str:
            value = data.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError(f"Champ « {key} » invalide (maximum {limit} caractères).")
            return value.strip()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path.startswith("/api/") and not self._valid_origin():
                self._json(403, {"error": "Origine locale non autorisée."})
                return

            if parsed.path == "/api/tools":
                self._json(
                    200,
                    {
                        "workspace": str(config.workspace_root),
                        "tools": tools.definitions(),
                    },
                )
                return
            if parsed.path in {
                "/api/tools/files",
                "/api/tools/read",
                "/api/tools/ocr",
                "/api/tools/search",
            }:
                query = parse_qs(parsed.query)
                relative_path = query.get("path", [""])[0]
                try:
                    if parsed.path == "/api/tools/files":
                        limit = int(query.get("limit", ["500"])[0])
                        result = tools.execute(
                            "workspace.list_files",
                            path=relative_path,
                            limit=limit,
                        )
                        self._json(
                            200,
                            {"workspace": str(config.workspace_root), "files": result},
                        )
                    elif parsed.path == "/api/tools/read":
                        file_path = query.get("file", [""])[0]
                        result = tools.execute(
                            "workspace.read_file", path=file_path
                        )
                        self._json(200, result)
                    elif parsed.path == "/api/tools/ocr":
                        file_path = query.get("file", [""])[0]
                        result = tools.execute(
                            "workspace.ocr_pdf", path=file_path
                        )
                        self._json(200, result)
                    else:
                        search_query = query.get("q", [""])[0]
                        limit = int(query.get("limit", ["20"])[0])
                        result = tools.execute(
                            "workspace.search_files",
                            query=search_query,
                            path=relative_path,
                            limit=limit,
                        )
                        self._json(200, {"matches": result})
                except ValueError as error:
                    self._json(400, {"error": str(error)})
                except ToolError as error:
                    self._json(error.status_code, {"error": str(error)})
                return

            if parsed.path == "/api/status":
                recommended_models = brain.recommended_models()
                try:
                    models = brain.available_models()
                    fallback_model = brain.current_model()
                    connected = True
                    model_error = (
                        None
                        if models
                        else "Aucun modèle n'est téléchargé dans Ollama."
                    )
                    selected_model_for_mode = brain.current_model_for_mode(
                        available_models=models
                    )
                    mode_models = brain.mode_models(models)
                    mode_model_preferences = brain.mode_model_preferences(models)
                except ModelError as error:
                    models = []
                    connected = False
                    model_error = str(error)
                    fallback_model = brain.current_model()
                    selected_model_for_mode = fallback_model
                    mode_models = {
                        mode: fallback_model for mode in recommended_models
                    }
                    mode_model_preferences = {
                        mode: "fallback" for mode in recommended_models
                    }
                self._json(
                    200,
                    {
                        "name": "ARGOS",
                        "version": "0.1.0",
                        "ollama_connected": connected,
                        "model_error": model_error,
                        "models": models,
                        "selected_model": fallback_model,
                        "selected_model_for_mode": selected_model_for_mode,
                        "fallback_model": fallback_model,
                        "mode_models": mode_models,
                        "recommended_models": recommended_models,
                        "mode_model_preferences": mode_model_preferences,
                        "feedback_stats": storage.model_feedback_stats(),
                        "mode": brain.current_mode(),
                        "modes": [
                            {"id": key, "label": value["label"]}
                            for key, value in MODES.items()
                        ],
                    },
                )
                return
            if parsed.path == "/api/trash":
                self._json(200, {"items": storage.list_workspace_trash()})
                return
            if parsed.path == "/api/tools/images":
                query = parse_qs(parsed.query)
                relative_path = query.get("path", [""])[0]
                limit = int(query.get("limit", ["500"])[0])
                try:
                    images = workspace_tools.list_images(relative_path, limit)
                    self._json(
                        200,
                        {
                            "workspace": str(config.workspace_root),
                            "images": images,
                        },
                    )
                except (ValueError, ToolError) as error:
                    status = (
                        error.status_code
                        if isinstance(error, ToolError)
                        else 400
                    )
                    self._json(status, {"error": str(error)})
                return
            if parsed.path == "/api/persona":
                self._json(
                    200,
                    {
                        "persona": brain.persona.current(),
                        "options": Persona.options(),
                    },
                )
                return
            if parsed.path == "/api/history":
                query = parse_qs(parsed.query)
                try:
                    conversation_id = int(query["conversation_id"][0])
                except (KeyError, ValueError, IndexError):
                    self._json(400, {"error": "Identifiant de conversation invalide."})
                    return
                self._json(
                    200,
                    {
                        "messages": storage.get_history(conversation_id),
                        "conversations": storage.list_conversations(),
                    },
                )
                return
            if parsed.path == "/api/conversations":
                self._json(200, {"conversations": storage.list_conversations()})
                return
            if parsed.path == "/api/missions":
                self._json(200, {"missions": storage.list_missions()})
                return
            if parsed.path == "/api/procedures":
                self._json(200, {"procedures": storage.list_procedures()})
                return
            if parsed.path == "/api/interface":
                interface = storage.get_setting("active_interface", "2")
                self._json(
                    200,
                    {"interface": "1" if interface == "1" else "2"},
                )
                return
            if parsed.path == "/api/portable-models":
                self._json(200, {"portable": portable_models.status()})
                return
            if parsed.path == "/api/software/workflows":
                self._json(
                    200,
                    {"workflows": storage.list_software_workflows()},
                )
                return
            if parsed.path == "/api/software/windows":
                if software_workflow_service is None:
                    self._json(
                        501,
                        {
                            "error": (
                                "Le pilotage des logiciels est uniquement "
                                "disponible sous Windows."
                            )
                        },
                    )
                    return
                app = parse_qs(parsed.query).get("app", [""])[0]
                try:
                    windows = software_workflow_service.list_windows(app)
                except ValueError as error:
                    self._json(400, {"error": str(error)})
                except SoftwareWorkflowError as error:
                    self._json(error.status_code, {"error": str(error)})
                else:
                    self._json(200, {"windows": windows})
                return
            if parsed.path == "/api/model-experiments":
                self._json(
                    200,
                    {"experiments": storage.list_model_experiments()},
                )
                return
            if parsed.path == "/api/experiences/search":
                query = parse_qs(parsed.query).get("q", [""])[0][:1000]
                self._json(
                    200,
                    {
                        "experiences": brain.knowledge_engine.search_mission_experiences(
                            query, limit=MAX_SELECTED_EXPERIENCES
                        )
                    },
                )
                return
            if parsed.path == "/api/memories":
                self._json(200, {"memories": storage.get_memories()})
                return
            if parsed.path == "/api/knowledge":
                query = parse_qs(parsed.query).get("q", [""])[0][:200]
                entries = (
                    brain.knowledge_engine.search(query, limit=100)
                    if query
                    else storage.search_knowledge()
                )
                self._json(200, {"entries": entries})
                return
            self._serve_static(parsed.path)

        def do_POST(self) -> None:
            if not self._valid_origin():
                self._json(403, {"error": "Origine locale non autorisée."})
                return
            try:
                if self.path == "/api/audio/transcribe":
                    audio, mime_type = self._audio_body()
                    self._json(
                        200,
                        audio_transcription_service.transcribe(audio, mime_type),
                    )
                    return
                data = self._body()
                if self.path == "/api/interface":
                    interface = data.get("interface")
                    if interface not in {"1", "2"}:
                        raise ValueError("Interface invalide.")
                    storage.set_setting("active_interface", interface)
                    self._json(200, {"interface": interface})
                    return
                if self.path == "/api/software/propose":
                    if software_workflow_service is None:
                        raise SoftwareWorkflowError(
                            "Le pilotage des logiciels est uniquement disponible "
                            "sous Windows.",
                            501,
                        )
                    app = self._text(data, "app", 40)
                    window_handle = data.get("window_id")
                    if (
                        isinstance(window_handle, bool)
                        or not isinstance(window_handle, int)
                        or window_handle <= 0
                    ):
                        raise ValueError("Identifiant de fenêtre invalide.")
                    proposal = software_workflow_service.propose(
                        app,
                        window_handle,
                        self._text(data, "goal", 1000),
                        self._text(data, "instruction", 1000),
                    )
                    self._json(201, proposal)
                    return
                if self.path == "/api/software/workflows":
                    title = self._text(data, "title", 120)
                    description = data.get("description", "")
                    app = self._text(data, "app", 40)
                    goal = data.get("goal", "")
                    steps = data.get("steps")
                    if not isinstance(description, str) or len(description) > 1000:
                        raise ValueError("Description de workflow invalide.")
                    if not isinstance(goal, str) or len(goal) > 1000:
                        raise ValueError("Objectif de workflow invalide.")
                    if app not in {"vscode", "blender", "unreal_engine", "godot"}:
                        raise ValueError("Application de workflow inconnue.")
                    workflow_id = storage.create_software_workflow(
                        title,
                        description,
                        app,
                        goal,
                        steps,
                    )
                    self._json(
                        201,
                        {
                            "workflow": storage.get_software_workflow(workflow_id),
                            "workflows": storage.list_software_workflows(),
                        },
                    )
                    return
                software_outcome_parts = urlparse(self.path).path.strip("/").split("/")
                if (
                    len(software_outcome_parts) == 5
                    and software_outcome_parts[:3]
                    == ["api", "software", "workflows"]
                    and software_outcome_parts[4] == "outcome"
                ):
                    workflow_id = int(software_outcome_parts[3])
                    step_order = data.get("step_order")
                    outcome = data.get("outcome")
                    note = data.get("note", "")
                    verification = data.get("verification", "")
                    if not isinstance(note, str) or len(note) > 2000:
                        raise ValueError("Note de résultat invalide.")
                    if not isinstance(verification, str) or len(verification) > 2000:
                        raise ValueError("Note de vérification invalide.")
                    outcome_id = storage.record_software_workflow_outcome(
                        workflow_id,
                        step_order,
                        outcome,
                        note,
                        verification,
                    )
                    self._json(
                        201,
                        {
                            "outcome_id": outcome_id,
                            "workflows": storage.list_software_workflows(),
                        },
                    )
                    return
                software_replay_parts = urlparse(self.path).path.strip("/").split("/")
                if (
                    len(software_replay_parts) == 5
                    and software_replay_parts[:3] == ["api", "software", "workflows"]
                    and software_replay_parts[4] == "propose"
                ):
                    if software_workflow_service is None:
                        raise SoftwareWorkflowError(
                            "Le pilotage des logiciels est uniquement disponible "
                            "sous Windows.",
                            501,
                        )
                    workflow_id = int(software_replay_parts[3])
                    workflow = storage.get_software_workflow(workflow_id)
                    if workflow is None:
                        raise SoftwareWorkflowError(
                            "Workflow logiciel introuvable.",
                            404,
                        )
                    step_order = data.get("step_order")
                    window_handle = data.get("window_id")
                    if (
                        isinstance(step_order, bool)
                        or not isinstance(step_order, int)
                        or step_order < 1
                    ):
                        raise ValueError("Numéro d'étape invalide.")
                    if (
                        isinstance(window_handle, bool)
                        or not isinstance(window_handle, int)
                        or window_handle <= 0
                    ):
                        raise ValueError("Identifiant de fenêtre invalide.")
                    step = next(
                        (
                            item
                            for item in workflow["steps"]
                            if item["order"] == step_order
                        ),
                        None,
                    )
                    if step is None:
                        raise SoftwareWorkflowError(
                            "Cette étape n'existe pas dans le workflow.",
                            404,
                        )
                    proposal = software_workflow_service.propose_recorded(
                        workflow["app"],
                        window_handle,
                        step["instruction"],
                        step["action"],
                        step["capture_width"],
                        step["capture_height"],
                        workflow["goal"],
                        True,
                    )
                    proposal["workflow_id"] = workflow_id
                    proposal["step_order"] = step_order
                    proposal["step_count"] = len(workflow["steps"])
                    self._json(201, proposal)
                    return
                software_action_parts = urlparse(self.path).path.strip("/").split("/")
                if (
                    len(software_action_parts) == 3
                    and software_action_parts[:2] == ["api", "software-actions"]
                ):
                    if software_workflow_service is None:
                        raise SoftwareWorkflowError(
                            "Le pilotage des logiciels est uniquement disponible "
                            "sous Windows.",
                            501,
                        )
                    approved = data.get("approved")
                    if not isinstance(approved, bool):
                        raise ValueError("Le choix d'approbation doit être booléen.")
                    result = software_workflow_service.resolve(
                        software_action_parts[2],
                        approved,
                    )
                    self._json(200, result)
                    return
                case_rating_parts = self.path.strip("/").split("/")
                if (
                    len(case_rating_parts) == 6
                    and case_rating_parts[:2] == ["api", "model-experiments"]
                    and case_rating_parts[3] == "cases"
                    and case_rating_parts[5] == "rating"
                ):
                    try:
                        experiment_id = int(case_rating_parts[2])
                        case_order = int(case_rating_parts[4])
                    except ValueError as error:
                        raise ValueError("Identifiant de cas invalide.") from error
                    rating = self._text(data, "rating", 20)
                    experiment = brain.rate_model_experiment_case(
                        experiment_id,
                        case_order,
                        rating,
                    )
                    self._json(200, {"experiment": experiment})
                    return
                if self.path == "/api/model-experiments":
                    mode = self._text(data, "mode", 40)
                    candidate_model = self._text(data, "candidate_model", 120)
                    if "prompts" not in data:
                        prompts = [self._text(data, "prompt", 4000)]
                    else:
                        prompts = data["prompts"]
                        if not isinstance(prompts, list):
                            raise ValueError(
                                "Le champ « prompts » doit être une liste."
                            )
                    experiment = brain.compare_model_suite(
                        mode,
                        prompts,
                        candidate_model,
                    )
                    self._json(201, {"experiment": experiment})
                    return
                experiment_parts = self.path.strip("/").split("/")
                if (
                    len(experiment_parts) == 4
                    and experiment_parts[:2] == ["api", "model-experiments"]
                    and experiment_parts[3] == "decision"
                ):
                    try:
                        experiment_id = int(experiment_parts[2])
                    except ValueError as error:
                        raise ValueError("Identifiant d'expérience invalide.") from error
                    if experiment_id <= 0:
                        raise ValueError("Identifiant d'expérience invalide.")
                    decision = self._text(data, "decision", 20)
                    experiment = brain.decide_model_experiment(
                        experiment_id,
                        decision,
                    )
                    self._json(200, {"experiment": experiment})
                    return
                if self.path == "/api/conversations":
                    title = data.get("title", "Nouvelle conversation")
                    if not isinstance(title, str) or len(title.strip()) > 60:
                        raise ValueError("Titre de conversation invalide.")
                    conversation_id = storage.create_conversation(
                        title.strip() or "Nouvelle conversation"
                    )
                    self._json(
                        201,
                        {
                            "id": conversation_id,
                            "conversations": storage.list_conversations(),
                        },
                    )
                    return
                if self.path == "/api/missions":
                    goal = self._text(data, "goal", MAX_MISSION_GOAL_LENGTH)
                    experience_ids = data.get("experience_ids", [])
                    procedure_ids = data.get("procedure_ids", [])
                    if not isinstance(experience_ids, list):
                        raise ValueError(
                            "Le champ « experience_ids » doit être une liste."
                        )
                    if not isinstance(procedure_ids, list):
                        raise ValueError(
                            "Le champ « procedure_ids » doit être une liste."
                        )
                    selected_experiences = storage.get_mission_experiences(
                        experience_ids
                    )
                    selected_procedures = storage.get_procedures(procedure_ids)
                    plan = brain.plan_mission(
                        goal,
                        [
                            {
                                "title": item["mission_title"],
                                "content": item["content"],
                            }
                            for item in selected_experiences
                        ],
                        [
                            {
                                "title": item["title"],
                                "description": item["description"],
                                "steps": item["steps"],
                            }
                            for item in selected_procedures
                        ],
                    )
                    mission_id = storage.create_mission(
                        plan.title,
                        goal,
                        [(step.title, step.description) for step in plan.steps],
                        experience_ids=experience_ids,
                        procedure_ids=procedure_ids,
                    )
                    self._json(
                        201,
                        {
                            "id": mission_id,
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                correction_path = self.path.strip("/").split("/")
                if (
                    len(correction_path) == 4
                    and correction_path[:2] == ["api", "missions"]
                    and correction_path[3] == "correction"
                ):
                    mission_id = int(correction_path[2])
                    mission = next(
                        (
                            item
                            for item in storage.list_missions()
                            if item["id"] == mission_id
                        ),
                        None,
                    )
                    if mission is None:
                        self._json(404, {"error": "Mission introuvable."})
                        return
                    if not any(
                        step["status"] in {"blocked", "in_progress"}
                        or (
                            step["status"] == "completed"
                            and "erreur" in step["result"].lower()
                        )
                        for step in mission["steps"]
                    ):
                        raise ValueError(
                            "Une correction ne peut être proposée que pour une étape "
                            "bloquée, en cours ou dont le résultat signale une erreur."
                        )
                    correction = brain.propose_correction(
                        mission["goal"],
                        [
                            {
                                "title": step["title"],
                                "status": step["status"],
                                "result": step["result"],
                            }
                            for step in mission["steps"]
                        ],
                    )
                    correction_id = storage.add_mission_correction(
                        mission_id,
                        brain.current_model(),
                        correction.summary,
                        correction.root_cause,
                        correction.uncertainties,
                        correction.next_steps,
                    )
                    self._json(
                        201,
                        {
                            "id": correction_id,
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                correction_replan_path = self.path.strip("/").split("/")
                if (
                    len(correction_replan_path) == 4
                    and correction_replan_path[:2] == ["api", "corrections"]
                    and correction_replan_path[3] == "replan"
                ):
                    correction_id = int(correction_replan_path[2])
                    mission_id = storage.replan_from_correction(correction_id)
                    self._json(
                        201,
                        {
                            "applied_mission_id": mission_id,
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                procedure_create_path = self.path.strip("/").split("/")
                if (
                    len(procedure_create_path) == 4
                    and procedure_create_path[:2] == ["api", "missions"]
                    and procedure_create_path[3] == "procedures"
                ):
                    mission_id = int(procedure_create_path[2])
                    title = self._text(data, "title", 120)
                    description = data.get("description", "")
                    if not isinstance(description, str) or len(description) > 1000:
                        raise ValueError(
                            "La description doit contenir au maximum 1000 caractères."
                        )
                    procedure_id = storage.create_procedure(
                        title,
                        description,
                        mission_id,
                    )
                    self._json(
                        201,
                        {
                            "id": procedure_id,
                            "procedures": storage.list_procedures(),
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                evaluation_path = self.path.strip("/").split("/")
                if (
                    len(evaluation_path) == 4
                    and evaluation_path[:2] == ["api", "missions"]
                    and evaluation_path[3] == "evaluations"
                ):
                    mission_id = int(evaluation_path[2])
                    mission = next(
                        (
                            item
                            for item in storage.list_missions()
                            if item["id"] == mission_id
                        ),
                        None,
                    )
                    if mission is None:
                        self._json(404, {"error": "Mission introuvable."})
                        return
                    if mission["status"] != "completed":
                        raise ValueError(
                            "Termine toutes les étapes avant d’évaluer la mission."
                        )
                    model = brain.current_model()
                    evaluation = brain.evaluate_mission(
                        mission["goal"],
                        [
                            {
                                "title": step["title"],
                                "status": step["status"],
                                "result": step["result"],
                            }
                            for step in mission["steps"]
                        ],
                        [
                            item["content"]
                            for item in mission["experiences"]
                        ],
                    )
                    evaluation_id = storage.add_mission_evaluation(
                        mission_id,
                        model,
                        evaluation.verdict,
                        evaluation.summary,
                        evaluation.evidence,
                        evaluation.uncertainties,
                        evaluation.next_time,
                    )
                    self._json(
                        201,
                        {
                            "id": evaluation_id,
                            "evaluations": storage.list_mission_evaluations(
                                mission_id
                            ),
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                experience_path = self.path.strip("/").split("/")
                if (
                    len(experience_path) == 4
                    and experience_path[:2] == ["api", "missions"]
                    and experience_path[3] == "experiences"
                ):
                    mission_id = int(experience_path[2])
                    content = self._text(data, "content", 1000)
                    experience_id = storage.add_mission_experience(
                        mission_id, content
                    )
                    self._json(
                        201,
                        {
                            "id": experience_id,
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                restore_path = self.path.strip("/").split("/")
                if (
                    len(restore_path) == 4
                    and restore_path[:2] == ["api", "trash"]
                    and restore_path[3] == "restore"
                ):
                    trash_id = int(restore_path[2])
                    entry = storage.get_workspace_trash(trash_id)
                    if entry is None:
                        self._json(404, {"error": "Sauvegarde introuvable."})
                        return
                    restored = workspace_tools.restore_file(
                        entry["path"],
                        entry["content"],
                        entry["sha256"],
                    )
                    storage.delete_workspace_trash(trash_id)
                    self._json(
                        200,
                        {
                            "restored": True,
                            **restored,
                            "items": storage.list_workspace_trash(),
                        },
                    )
                    return
                action_path = self.path.strip("/").split("/")
                if (
                    len(action_path) == 6
                    and action_path[:2] == ["api", "missions"]
                    and action_path[3] == "steps"
                    and action_path[5] == "action"
                ):
                    mission_id = int(action_path[2])
                    step_id = int(action_path[4])
                    mission = next(
                        (
                            item
                            for item in storage.list_missions()
                            if item["id"] == mission_id
                        ),
                        None,
                    )
                    step = (
                        next(
                            (
                                item
                                for item in mission["steps"]
                                if item["id"] == step_id
                            ),
                            None,
                        )
                        if mission is not None
                        else None
                    )
                    if step is None or mission is None:
                        self._json(404, {"error": "Étape de mission introuvable."})
                        return
                    if step["status"] == "completed":
                        raise ValueError(
                            "Cette étape est déjà terminée; crée une nouvelle étape "
                            "avant de proposer une autre action."
                        )
                    proposal = mission_executor.propose(
                        mission_id,
                        step_id,
                        mission["goal"],
                        step["title"],
                        step["description"],
                    )
                    self._json(201, proposal)
                    return
                approval_path = self.path.strip("/").split("/")
                if (
                    len(approval_path) == 4
                    and approval_path[:2] == ["api", "actions"]
                    and approval_path[3] == "approve"
                ):
                    approved = data.get("approved")
                    if not isinstance(approved, bool):
                        raise ValueError(
                            "Le champ « approved » doit être booléen."
                        )

                    def is_step_actionable(
                        target_mission_id: int, target_step_id: int
                    ) -> bool:
                        target_mission = next(
                            (
                                item
                                for item in storage.list_missions()
                                if item["id"] == target_mission_id
                            ),
                            None,
                        )
                        return target_mission is not None and any(
                            item["id"] == target_step_id
                            and item["status"] != "completed"
                            for item in target_mission["steps"]
                        )

                    decision = mission_executor.resolve(
                        approval_path[2], approved, is_step_actionable
                    )
                    if approved:
                        result = decision["result"]
                        action_kind = decision["action"]["kind"]
                        if action_kind == "write_file":
                            note = (
                                f"Fichier {result['path']} écrit; "
                                "contenu relu et vérifié."
                            )
                        elif action_kind == "delete_file":
                            note = (
                                f"Fichier {result['path']} supprimé et sauvegardé "
                                f"dans la corbeille ARGOS (référence {result['trash_id']})."
                            )
                        elif action_kind == "install_requirements":
                            note = (
                                f"{'Installation réussie' if result['verified'] else 'Échec de l’installation'} "
                                f"(code {result['exit_code']}); "
                                f"dépendances : {', '.join(result['requirements'])}. "
                                f"{result['output'][-500:]}"
                            )
                        else:
                            note = (
                                f"Contrôle {result.get('check', 'python_tests')} "
                                f"terminé (code "
                                f"{result['exit_code']}). "
                                f"{result['output'][-700:]}"
                            )
                        decision["step_updated"] = storage.update_mission_step(
                            decision["mission_id"],
                            decision["step_id"],
                            "in_progress",
                            note[:1000],
                        )
                        decision["missions"] = storage.list_missions()
                    self._json(200, decision)
                    return
                mission_step_path = self.path.strip("/").split("/")
                if (
                    len(mission_step_path) == 5
                    and mission_step_path[:2] == ["api", "missions"]
                    and mission_step_path[3] == "steps"
                ):
                    mission_id = int(mission_step_path[2])
                    step_id = int(mission_step_path[4])
                    status = self._text(data, "status", 20)
                    result = data.get("result", "")
                    if not isinstance(result, str) or len(result) > 1000:
                        raise ValueError(
                            "Le résultat doit contenir au maximum 1000 caractères."
                        )
                    if not storage.update_mission_step(
                        mission_id, step_id, status, result
                    ):
                        self._json(404, {"error": "Étape de mission introuvable."})
                        return
                    self._json(200, {"missions": storage.list_missions()})
                    return
                conversation_path = self.path.strip("/").split("/")
                if (
                    len(conversation_path) == 3
                    and conversation_path[:2] == ["api", "conversations"]
                ):
                    conversation_id = int(conversation_path[2])
                    title = self._text(data, "title", 60)
                    if not storage.rename_conversation(conversation_id, title):
                        self._json(404, {"error": "Conversation introuvable."})
                        return
                    self._json(
                        200, {"conversations": storage.list_conversations()}
                    )
                    return
                if self.path == "/api/chat":
                    message = self._text(data, "message", 12000)
                    web_search_preference = data.get("web_search", "auto")
                    workspace_search = data.get("workspace_search", False)
                    if not isinstance(workspace_search, bool):
                        raise ValueError(
                            "Le champ « workspace_search » doit être vrai ou faux."
                        )
                    image_path = data.get("image_path")
                    image_base64 = data.get("image_base64")
                    image_mime = data.get("image_mime")
                    if image_base64 is not None:
                        if image_path is not None:
                            raise ValueError(
                                "Choisis une image locale ou une capture, pas les deux."
                            )
                        if not isinstance(image_base64, str):
                            raise ValueError("Données de capture invalides.")
                        if not isinstance(image_mime, str):
                            raise ValueError("Type de capture invalide.")
                        image = workspace_tools.validate_image_data(
                            image_base64, image_mime
                        )
                    else:
                        if image_mime is not None:
                            raise ValueError(
                                "Le type d'image ne peut pas être fourni sans image."
                            )
                        if image_path is not None and (
                            not isinstance(image_path, str)
                            or len(image_path) > 1000
                            or not image_path.strip()
                        ):
                            raise ValueError("Chemin d’image invalide.")
                        image = (
                            workspace_tools.read_image(image_path.strip())
                            if isinstance(image_path, str) and image_path.strip()
                            else None
                        )
                    if not (
                        isinstance(web_search_preference, bool)
                        or web_search_preference == "auto"
                    ):
                        raise ValueError(
                            "Le champ « web_search » doit être true, false ou « auto »."
                        )
                    conversation_id = data.get("conversation_id")
                    if (
                        isinstance(conversation_id, bool)
                        or not isinstance(conversation_id, int)
                        or not any(
                            item["id"] == conversation_id
                            for item in storage.list_conversations()
                        )
                    ):
                        raise ValueError("Conversation active invalide.")
                    interface_command = _parse_interface_command(message)
                    if interface_command is not None:
                        storage.set_setting("active_interface", interface_command)
                        interface_answer = (
                            "Interface 1 activée. Le menu détaillé est maintenant affiché."
                            if interface_command == "1"
                            else "Interface 2 activée. Je reste disponible dans la vue circulaire."
                        )
                        storage.save_exchange(
                            conversation_id,
                            message,
                            interface_answer,
                        )
                        self._json(
                            200,
                            {
                                "answer": interface_answer,
                                "messages": storage.get_history(conversation_id),
                                "remembered": [],
                                "mode_changed": False,
                                "interface_changed": interface_command,
                                "interface": interface_command,
                            },
                        )
                        return
                    mode_command = brain.parse_mode_chat_command(message)
                    is_mode_switch = (
                        mode_command is not None
                        and mode_command.action in {"switch", "restore"}
                    )
                    if workspace_search and is_mode_switch:
                        raise ValueError(
                            "La recherche dans les fichiers du projet ne peut pas "
                            "accompagner une commande de changement de mode."
                        )
                    if is_mode_switch and (image or web_search_preference is True):
                        raise ValueError(
                            "Les commandes de changement de mode n'acceptent "
                            "ni image ni recherche Web."
                        )
                    search_query = (
                        mode_command.question
                        if mode_command and mode_command.action == "consult"
                        else message
                    )
                    workspace_sources = (
                        workspace_tools.find_relevant_file_excerpts(search_query)
                        if workspace_search
                        else None
                    )
                    force_web_search = web_search_preference is True
                    auto_web_search = web_search_preference == "auto"
                    local_knowledge_found = brain.knowledge_engine.has_relevant_answer(
                        search_query
                    )
                    should_search_web = (
                        not is_mode_switch
                        and (
                            force_web_search
                            or (
                                auto_web_search
                                and not workspace_search
                                and image is None
                                and _is_information_request(search_query)
                                and not local_knowledge_found
                                and len(search_query) <= MAX_QUERY_LENGTH
                            )
                        )
                    )
                    if force_web_search and len(search_query) > MAX_QUERY_LENGTH:
                        raise ValueError(
                            "La requête Web est limitée à "
                            f"{MAX_QUERY_LENGTH} caractères. Raccourcis le message "
                            "ou désactive la recherche Web."
                        )
                    web_sources = (
                        None
                        if not should_search_web
                        else web_research_service.search(search_query)
                    )
                    remembered = brain.profile_memory.extract_and_remember(message)
                    mode_changed = False
                    if is_mode_switch:
                        assert mode_command is not None
                        if mode_command.action == "switch":
                            previous_mode = brain.current_mode()
                            selected_mode, selected_model = (
                                brain.activate_temporary_mode(mode_command.mode)
                            )
                            if selected_mode == previous_mode:
                                answer = (
                                    f"Le mode {MODES[selected_mode]['label']} est "
                                    f"déjà actif avec {selected_model}."
                                )
                            else:
                                answer = (
                                    f"Mode temporaire {MODES[selected_mode]['label']} "
                                    f"activé avec {selected_model}. Pour revenir à "
                                    f"{MODES[previous_mode]['label']}, dis « quitte le mode »."
                                )
                                mode_changed = True
                        else:
                            restored = brain.restore_previous_mode()
                            if restored is None:
                                answer = "Aucun mode temporaire n'est actif."
                            else:
                                restored_mode, restored_model = restored
                                answer = (
                                    f"Retour au mode {MODES[restored_mode]['label']} "
                                    f"avec le modèle {restored_model}."
                                )
                                mode_changed = True
                        storage.save_exchange(conversation_id, message, answer)
                        history = storage.get_history(conversation_id)
                    elif mode_command and mode_command.action == "consult":
                        if workspace_sources is None:
                            answer, history = brain.consult_mode(
                                conversation_id,
                                message,
                                mode_command.mode,
                                mode_command.question,
                                web_sources,
                                image["base64"] if image else None,
                            )
                        else:
                            answer, history = brain.consult_mode(
                                conversation_id,
                                message,
                                mode_command.mode,
                                mode_command.question,
                                web_sources,
                                image["base64"] if image else None,
                                workspace_sources=workspace_sources,
                            )
                    else:
                        if workspace_sources is None:
                            answer, history = brain.respond(
                                conversation_id,
                                message,
                                web_sources,
                                image["base64"] if image else None,
                            )
                        else:
                            answer, history = brain.respond(
                                conversation_id,
                                message,
                                web_sources,
                                image["base64"] if image else None,
                                workspace_sources=workspace_sources,
                            )
                    self._json(
                        200,
                        {
                            "answer": answer,
                            "messages": history,
                            "remembered": remembered,
                            "mode_changed": mode_changed,
                        },
                    )
                    return
                if self.path == "/api/memories":
                    key = self._text(data, "key", 60)
                    value = self._text(data, "value", 1000)
                    if not _SAFE_KEY.fullmatch(key):
                        raise ValueError(
                            "La clé doit utiliser uniquement lettres, chiffres, _ ou -."
                        )
                    storage.save_memory(key, value)
                    self._json(201, {"memories": storage.get_memories()})
                    return
                if self.path == "/api/feedback":
                    message_id = data.get("message_id")
                    rating = data.get("rating")
                    storage.set_message_feedback(message_id, rating)
                    self._json(200, {"message_id": message_id, "rating": rating})
                    return
                if self.path == "/api/knowledge":
                    title = self._text(data, "title", 160)
                    content = self._text(data, "content", 8000)
                    tags = data.get("tags", "")
                    if not isinstance(tags, str) or len(tags) > 300:
                        raise ValueError("Champ « tags » invalide.")
                    entry_id = storage.add_knowledge(title, content, tags.strip())
                    self._json(201, {"id": entry_id})
                    return
                if self.path == "/api/mode":
                    mode = self._text(data, "mode", 40)
                    brain.set_mode(mode)
                    self._json(200, {"mode": brain.current_mode()})
                    return
                if self.path == "/api/persona":
                    tone = self._text(data, "tone", 20)
                    detail = self._text(data, "detail", 20)
                    brain.persona.set(tone, detail)
                    self._json(200, {"persona": brain.persona.current()})
                    return
                if self.path == "/api/model":
                    selected = self._text(data, "model", 120)
                    mode = data.get("mode")
                    if mode is None:
                        brain.set_model(selected)
                        brain_response = {
                            "model": brain.current_model(),
                            "mode": brain.current_mode(),
                            "mode_models": brain.mode_models(),
                        }
                    else:
                        if not isinstance(mode, str):
                            raise ValueError("Mode invalide.")
                        if selected.lower() == "recommended":
                            brain.clear_mode_model(mode)
                            brain_response = {
                                "model": brain.current_model_for_mode(mode),
                                "mode": mode,
                                "mode_models": brain.mode_models(),
                            }
                        elif selected.lower() in {"", "fallback", "auto"}:
                            brain.use_global_model_for_mode(mode)
                            brain_response = {
                                "model": brain.current_model_for_mode(mode),
                                "mode": mode,
                                "mode_models": brain.mode_models(),
                            }
                        else:
                            brain.set_mode_model(mode, selected)
                            brain_response = {
                                "model": brain.current_model_for_mode(mode),
                                "mode": mode,
                                "mode_models": brain.mode_models(),
                            }
                    self._json(200, brain_response)
                    return
                self._json(404, {"error": "Route introuvable."})
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except ModelError as error:
                self._json(503, {"error": str(error)})
            except WebResearchError as error:
                self._json(502, {"error": str(error)})
            except MissionPlanningError as error:
                self._json(502, {"error": str(error)})
            except MissionEvaluationError as error:
                self._json(502, {"error": str(error)})
            except MissionCorrectionError as error:
                self._json(502, {"error": str(error)})
            except MissionActionError as error:
                self._json(502, {"error": str(error)})
            except ToolError as error:
                self._json(error.status_code, {"error": str(error)})
            except AudioTranscriptionError as error:
                self._json(error.status_code, {"error": str(error)})
            except SoftwareWorkflowError as error:
                self._json(error.status_code, {"error": str(error)})

        def do_DELETE(self) -> None:
            if not self._valid_origin():
                self._json(403, {"error": "Origine locale non autorisée."})
                return
            parts = self.path.strip("/").split("/")
            try:
                if len(parts) == 3 and parts[:2] == ["api", "conversations"]:
                    conversation_id = int(parts[2])
                    deleted = storage.delete_conversation(conversation_id)
                    self._json(
                        200 if deleted else 404,
                        {
                            "deleted": deleted,
                            "conversations": storage.list_conversations(),
                        },
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "missions"]:
                    mission_id = int(parts[2])
                    deleted = storage.delete_mission(mission_id)
                    self._json(
                        200 if deleted else 404,
                        {"deleted": deleted, "missions": storage.list_missions()},
                    )
                    return
                if (
                    len(parts) == 4
                    and parts[:3] == ["api", "software", "workflows"]
                ):
                    workflow_id = int(parts[3])
                    deleted = storage.delete_software_workflow(workflow_id)
                    self._json(
                        200 if deleted else 404,
                        {
                            "deleted": deleted,
                            "workflows": storage.list_software_workflows(),
                        },
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "experiences"]:
                    experience_id = int(parts[2])
                    deleted = storage.delete_mission_experience(experience_id)
                    self._json(
                        200 if deleted else 404,
                        {"deleted": deleted, "missions": storage.list_missions()},
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "evaluations"]:
                    evaluation_id = int(parts[2])
                    deleted = storage.delete_mission_evaluation(evaluation_id)
                    self._json(
                        200 if deleted else 404,
                        {"deleted": deleted, "missions": storage.list_missions()},
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "corrections"]:
                    correction_id = int(parts[2])
                    deleted = storage.delete_mission_correction(correction_id)
                    self._json(
                        200 if deleted else 404,
                        {"deleted": deleted, "missions": storage.list_missions()},
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "procedures"]:
                    procedure_id = int(parts[2])
                    deleted = storage.delete_procedure(procedure_id)
                    self._json(
                        200 if deleted else 404,
                        {
                            "deleted": deleted,
                            "procedures": storage.list_procedures(),
                            "missions": storage.list_missions(),
                        },
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "memories"]:
                    memory_id = int(parts[2])
                    deleted = storage.delete_memory(memory_id)
                    self._json(
                        200 if deleted else 404,
                        {"deleted": deleted, "memories": storage.get_memories()},
                    )
                    return
                if len(parts) == 3 and parts[:2] == ["api", "knowledge"]:
                    entry_id = int(parts[2])
                    deleted = storage.delete_knowledge(entry_id)
                    self._json(200 if deleted else 404, {"deleted": deleted})
                    return
            except ValueError:
                self._json(400, {"error": "Identifiant invalide."})
                return
            self._json(404, {"error": "Route introuvable."})

        def _serve_static(self, path: str) -> None:
            files = {
                "/": ("index.html", "text/html; charset=utf-8"),
                "/styles.css": ("styles.css", "text/css; charset=utf-8"),
                "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            }
            item = files.get(path)
            if not item:
                self._json(404, {"error": "Page introuvable."})
                return
            filename, content_type = item
            content = (WEB_ROOT / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; style-src 'self'; script-src 'self'")
            self.end_headers()
            self.wfile.write(content)

    return ArgosHandler


def create_server(config: Config) -> ThreadingHTTPServer:
    storage = Storage(config.database_path)
    model = OllamaModel(config.ollama_url)
    brain = Brain(storage, model, config.default_model)
    handler = make_handler(config, storage, brain)
    return ThreadingHTTPServer((config.host, config.port), handler)
