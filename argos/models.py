import json
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from argos.storage import Storage


MODE_SPECIALIST_MODELS = {
    "normal": "qwen3:4b",
    "academy": "gemma3:4b",
    "development": "qwen2.5-coder:7b",
    "research": "deepseek-r1:7b",
    "project": "mistral:7b",
    "planning": "phi4-mini:3.8b",
    "automation": "granite3.3:2b",
    "vision": "qwen2.5vl:3b",
}
GLOBAL_MODEL_SELECTION = "__global__"


class ModelError(Exception):
    pass


class LanguageModel(Protocol):
    def generate(
        self, model: str, messages: list[dict[str, str]]
    ) -> str: ...

    def list_models(self) -> list[str]: ...


class OllamaModel:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(self.base_url + path, data=data, headers=headers)
        try:
            with urlopen(request, timeout=180) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")
            raise ModelError(
                "Ollama a refusé la requête "
                f"({error.code}) : {detail[:500]}"
            ) from error
        except (URLError, TimeoutError, OSError) as error:
            raise ModelError(
                "Ollama est inaccessible. Vérifie qu'il est démarré "
                f"à l'adresse {self.base_url}."
            ) from error
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise ModelError("Ollama a renvoyé une réponse JSON invalide.") from error

    def generate(self, model: str, messages: list[dict[str, str]]) -> str:
        return self._generate(model, messages)

    def generate_with_options(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, int | float],
    ) -> str:
        return self._generate(model, messages, options)

    def _generate(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, int | float] | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if options is not None:
            payload["options"] = options
        response = self._request(
            "/api/chat",
            payload,
        )
        try:
            content = response["message"]["content"]
        except (KeyError, TypeError) as error:
            raise ModelError("La réponse d'Ollama ne contient pas de message.") from error
        return content.strip()

    def generate_multimodal(
        self,
        model: str,
        messages: list[dict[str, str]],
        images: list[str],
    ) -> str:
        multimodal_messages = [dict(item) for item in messages]
        if not multimodal_messages:
            raise ModelError("Le message multimodal est vide.")
        multimodal_messages[-1]["images"] = images
        response = self._request(
            "/api/chat",
            {
                "model": model,
                "messages": multimodal_messages,
                "stream": False,
            },
        )
        try:
            content = response["message"]["content"]
        except (KeyError, TypeError) as error:
            raise ModelError(
                "Ollama n'a pas renvoyé de réponse multimodale."
            ) from error
        if not isinstance(content, str) or not content.strip():
            raise ModelError("Le modèle a renvoyé une réponse vide.")
        return content.strip()

    def list_models(self) -> list[str]:
        response = self._request("/api/tags")
        models = response.get("models", []) if isinstance(response, dict) else []
        return [
            item["name"]
            for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        ]


class ModelManager:
    def __init__(self, storage: Storage, provider: LanguageModel, default_model: str):
        self.storage = storage
        self.provider = provider
        self.default_model = default_model

    def available_models(self) -> list[str]:
        return self.provider.list_models()

    def current_model(self) -> str:
        return self.storage.get_setting("model", self.default_model) or self.default_model

    def current_model_for_mode(
        self,
        mode: str,
        available_models: list[str] | None = None,
    ) -> str:
        preferred = self.storage.get_setting(f"mode_model:{mode}")
        if preferred == GLOBAL_MODEL_SELECTION:
            return self.current_model()
        available = (
            self.available_models()
            if available_models is None
            else available_models
        )
        if preferred:
            if preferred in available:
                return preferred
            return self.current_model()
        recommended = MODE_SPECIALIST_MODELS.get(mode)
        if recommended in available:
            return recommended
        return self.current_model()

    def mode_models(
        self,
        available_models: list[str] | None = None,
    ) -> dict[str, str]:
        available = (
            self.available_models()
            if available_models is None
            else available_models
        )
        fallback = self.current_model()
        result: dict[str, str] = {}
        for mode, recommended in MODE_SPECIALIST_MODELS.items():
            preferred = self.storage.get_setting(f"mode_model:{mode}")
            if preferred == GLOBAL_MODEL_SELECTION:
                result[mode] = fallback
            elif preferred:
                result[mode] = preferred if preferred in available else fallback
            else:
                result[mode] = recommended if recommended in available else fallback
        return result

    def mode_model_preferences(
        self,
        available_models: list[str] | None = None,
    ) -> dict[str, str]:
        available = set(
            self.available_models()
            if available_models is None
            else available_models
        )
        result = {}
        for mode in MODE_SPECIALIST_MODELS:
            preferred = self.storage.get_setting(f"mode_model:{mode}")
            if preferred == GLOBAL_MODEL_SELECTION:
                result[mode] = "fallback"
            elif preferred:
                result[mode] = preferred if preferred in available else "fallback"
            else:
                result[mode] = "recommended"
        return result

    def recommended_models(self) -> dict[str, str]:
        return dict(MODE_SPECIALIST_MODELS)

    def select_for_mode(self, mode: str, model_name: str) -> None:
        if model_name not in self.available_models():
            raise ValueError("Ce modèle n'est pas disponible.")
        self.storage.set_setting(f"mode_model:{mode}", model_name)

    def select_global_for_mode(self, mode: str) -> None:
        self.storage.set_setting(
            f"mode_model:{mode}", GLOBAL_MODEL_SELECTION
        )

    def clear_mode_selection(self, mode: str) -> None:
        self.storage.delete_setting(f"mode_model:{mode}")

    def select(self, model_name: str) -> None:
        if model_name not in self.available_models():
            raise ValueError("Ce modèle n'est pas disponible.")
        self.storage.set_setting("model", model_name)

    def reconcile(self) -> list[str]:
        available = self.available_models()
        if available and self.current_model() not in available:
            general_model = MODE_SPECIALIST_MODELS["normal"]
            selected = general_model if general_model in available else available[0]
            self.storage.set_setting("model", selected)
        return available

    def generate(self, messages: list[dict[str, str]]) -> str:
        mode = self.storage.get_setting("mode", "normal")
        return self.generate_for_mode(mode, messages)

    def generate_for_mode(
        self, mode: str, messages: list[dict[str, str]]
    ) -> str:
        return self.provider.generate(self.current_model_for_mode(mode), messages)

    def generate_with_options_for_model(
        self,
        model: str,
        messages: list[dict[str, str]],
        options: dict[str, int | float],
        available_models: list[str] | None = None,
    ) -> str:
        available = (
            self.available_models()
            if available_models is None
            else available_models
        )
        if model not in available:
            raise ValueError("Le modèle de l'expérience n'est pas disponible.")
        handler = getattr(self.provider, "generate_with_options", None)
        if not callable(handler):
            raise ModelError(
                "Le fournisseur configuré ne permet pas de fixer les paramètres "
                "de génération nécessaires à une comparaison reproductible."
            )
        answer = handler(model, messages, options)
        if not isinstance(answer, str) or not answer.strip():
            raise ModelError(
                f"Le modèle {model} n'a pas renvoyé de réponse exploitable."
            )
        return answer.strip()

    def generate_multimodal(
        self,
        messages: list[dict[str, str]],
        images: list[str],
    ) -> str:
        mode = self.storage.get_setting("mode", "normal")
        return self.generate_multimodal_for_mode(mode, messages, images)

    def generate_multimodal_for_mode(
        self,
        mode: str,
        messages: list[dict[str, str]],
        images: list[str],
    ) -> str:
        model = self.current_model_for_mode(mode)
        handler = getattr(self.provider, "generate_multimodal", None)
        if not callable(handler):
            raise ModelError(
                "Le fournisseur configuré ne prend pas en charge les images."
            )
        return handler(model, messages, images)
