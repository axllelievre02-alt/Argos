import re
import unicodedata
from typing import Any

from argos.storage import Storage


_TOKEN_PATTERN = re.compile(r"[^\W_]{3,}", re.UNICODE)
_STOP_WORDS = {
    "alors", "avec", "avoir", "comment", "dans", "depuis", "des", "donc",
    "elle", "elles", "est", "etre", "faire", "fait", "ici", "ils", "mais",
    "mon", "notre", "nous", "pour", "quelle", "quelles", "quel", "quels",
    "que", "qui", "quoi", "sont", "sur", "tes", "ton", "tous", "tout",
    "une", "vos", "votre", "vous", "what", "when", "where", "which", "who",
    "why", "with", "from", "have", "that", "this", "the", "and",
}


def _tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    without_accents = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )
    return {
        token
        for token in _TOKEN_PATTERN.findall(without_accents)
        if token not in _STOP_WORDS
    }


class KnowledgeEngine:
    def __init__(self, storage: Storage):
        self.storage = storage

    def search(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        return self._rank(query, self.storage.search_knowledge(), limit)

    def has_relevant_answer(self, query: str) -> bool:
        """Return whether the local knowledge base substantially covers a query."""
        query_terms = _tokens(query)
        if not query_terms:
            return False
        required_matches = 1 if len(query_terms) == 1 else 2
        for entry in self.search(query, limit=5):
            entry_terms = (
                _tokens(entry["title"])
                | _tokens(entry["tags"])
                | _tokens(entry["content"])
            )
            if len(query_terms & entry_terms) >= required_matches:
                return True
        return False

    def search_mission_experiences(
        self, query: str, limit: int = 5
    ) -> list[dict[str, Any]]:
        entries = [
            {
                **entry,
                "title": f"{entry['mission_title']} {entry['mission_goal']}",
                "tags": "",
                "updated_at": entry["created_at"],
            }
            for entry in self.storage.list_mission_experiences()
        ]
        ranked = self._rank(query, entries, limit)
        return [
            {
                "id": entry["id"],
                "mission_id": entry["mission_id"],
                "mission_title": entry["mission_title"],
                "content": entry["content"],
                "created_at": entry["created_at"],
            }
            for entry in ranked
        ]

    @staticmethod
    def _rank(
        query: str, entries: list[dict[str, Any]], limit: int
    ) -> list[dict[str, Any]]:
        query_terms = _tokens(query)
        if not query_terms or limit <= 0:
            return []

        ranked: list[tuple[int, int, str, dict[str, Any]]] = []
        for entry in entries:
            title_terms = _tokens(entry["title"])
            tag_terms = _tokens(entry["tags"])
            content_terms = _tokens(entry["content"])
            score = 0
            matched_terms = 0
            for term in query_terms:
                if term in title_terms:
                    score += 8
                    matched_terms += 1
                elif term in tag_terms:
                    score += 5
                    matched_terms += 1
                elif term in content_terms:
                    score += 2
                    matched_terms += 1
            if matched_terms:
                ranked.append((score, matched_terms, entry["updated_at"], entry))

        ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [entry for _, _, _, entry in ranked[:limit]]
