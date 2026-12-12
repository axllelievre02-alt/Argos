import re
from typing import Any, Optional

from argos.storage import Storage

_PROFILE_PATTERNS = (
    (
        "preferred_name",
        re.compile(
            r"\b(?:appelle[- ]moi|mon prénom est|mon nom est)\s+"
            r"([A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ'\-]{0,49})\b",
            re.IGNORECASE,
        ),
    ),
    (
        "current_project",
        re.compile(
            r"\bmon projet actuel est\s+"
            r"([A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9 '\-]{0,59})",
            re.IGNORECASE,
        ),
    ),
    (
        "favorite_game",
        re.compile(
            r"\bmon jeu (?:préféré|favori)\s+(?:est|c'est)\s+"
            r"([^.!?;,\r\n]{1,80})",
            re.IGNORECASE,
        ),
    ),
    (
        "favorite_engine",
        re.compile(
            r"\bmon moteur(?: de jeu)? (?:préféré|favori)\s+(?:est|c'est)\s+"
            r"([^.!?;,\r\n]{1,80})",
            re.IGNORECASE,
        ),
    ),
    (
        "preferred_language",
        re.compile(
            r"\b(?:ma langue(?: préférée)?\s+(?:est|c'est)|"
            r"je préfère parler en)\s+([^.!?;,\r\n]{1,40})",
            re.IGNORECASE,
        ),
    ),
)


def extract_explicit_profile_memories(message: str) -> list[tuple[str, str]]:
    """Extract clear profile statements without inferring personal facts."""
    extracted: list[tuple[str, str]] = []
    for key, pattern in _PROFILE_PATTERNS:
        match = pattern.search(message)
        if match:
            value = match.group(1).strip(" .,!?:;")
            if value:
                extracted.append((key, value))
    return extracted


def extract_explicit_profile_memory(message: str) -> Optional[tuple[str, str]]:
    """Return the first extracted fact for callers that expect one memory."""
    memories = extract_explicit_profile_memories(message)
    return memories[0] if memories else None


class MemoryExtractor:
    def extract(self, message: str) -> list[tuple[str, str]]:
        return extract_explicit_profile_memories(message)


class ProfileMemory:
    def __init__(self, storage: Storage, extractor: Optional[MemoryExtractor] = None):
        self.storage = storage
        self.extractor = extractor or MemoryExtractor()

    def all(self) -> list[dict[str, Any]]:
        return self.storage.get_memories()

    def remember(self, key: str, value: str) -> None:
        self.storage.save_memory(key, value)

    def forget(self, memory_id: int) -> bool:
        return self.storage.delete_memory(memory_id)

    def extract_and_remember(self, message: str) -> list[str]:
        memories = self.extractor.extract(message)
        for key, value in memories:
            self.remember(key, value)
        return [key for key, _ in memories]


class ConversationMemory:
    def __init__(self, storage: Storage):
        self.storage = storage

    def history(
        self, conversation_id: int, limit: int = 100
    ) -> list[dict[str, Any]]:
        return self.storage.get_history(conversation_id, limit)

    def save_exchange(
        self,
        conversation_id: int,
        user_message: str,
        assistant_message: str,
        mode: str | None = None,
        model: str | None = None,
    ) -> None:
        self.storage.save_exchange(
            conversation_id,
            user_message,
            assistant_message,
            mode,
            model,
        )
