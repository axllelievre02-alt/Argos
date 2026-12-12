from typing import Any

from argos.storage import Storage


TONES = {
    "warm": {
        "label": "Chaleureux",
        "instruction": "Adopte un ton chaleureux, naturel et respectueux.",
    },
    "direct": {
        "label": "Direct",
        "instruction": "Va droit au but et privilégie des formulations simples.",
    },
    "formal": {
        "label": "Formel",
        "instruction": "Adopte un ton professionnel et un vocabulaire soigné.",
    },
}

DETAIL_LEVELS = {
    "concise": {
        "label": "Concis",
        "instruction": "Réponds brièvement, sans détails superflus.",
    },
    "balanced": {
        "label": "Équilibré",
        "instruction": "Donne une réponse équilibrée avec les détails utiles.",
    },
    "detailed": {
        "label": "Détaillé",
        "instruction": "Explique en détail et structure les étapes importantes.",
    },
}


class Persona:
    def __init__(self, storage: Storage):
        self.storage = storage

    def current(self) -> dict[str, str]:
        tone = self.storage.get_setting("persona_tone", "warm")
        detail = self.storage.get_setting("persona_detail", "balanced")
        if tone not in TONES:
            tone = "warm"
        if detail not in DETAIL_LEVELS:
            detail = "balanced"
        return {"tone": tone, "detail": detail}

    def set(self, tone: str, detail: str) -> None:
        if tone not in TONES:
            raise ValueError("Ton de personnalité inconnu.")
        if detail not in DETAIL_LEVELS:
            raise ValueError("Niveau de détail inconnu.")
        self.storage.set_setting("persona_tone", tone)
        self.storage.set_setting("persona_detail", detail)

    def instruction(self) -> str:
        preferences = self.current()
        return "\n".join(
            [
                TONES[preferences["tone"]]["instruction"],
                DETAIL_LEVELS[preferences["detail"]]["instruction"],
            ]
        )

    @staticmethod
    def options() -> dict[str, list[dict[str, Any]]]:
        return {
            "tones": [
                {"id": key, "label": value["label"]} for key, value in TONES.items()
            ],
            "details": [
                {"id": key, "label": value["label"]}
                for key, value in DETAIL_LEVELS.items()
            ],
        }
