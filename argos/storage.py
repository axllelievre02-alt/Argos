import sqlite3
import re
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator, Optional

from argos.planning import MAX_SELECTED_EXPERIENCES


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Storage:
    MAX_WORKSPACE_TRASH_ITEMS = 100

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT,
                    model TEXT
                );
                CREATE TABLE IF NOT EXISTS message_feedback (
                    message_id INTEGER PRIMARY KEY REFERENCES messages(id)
                        ON DELETE CASCADE,
                    rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL UNIQUE,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_experiments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    system_prompt TEXT NOT NULL,
                    sampling_options TEXT NOT NULL,
                    baseline_model TEXT NOT NULL,
                    candidate_model TEXT NOT NULL,
                    baseline_response TEXT NOT NULL,
                    candidate_response TEXT NOT NULL,
                    decision TEXT NOT NULL DEFAULT 'pending'
                        CHECK (decision IN (
                            'pending', 'baseline', 'candidate', 'inconclusive'
                        )),
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                );
                CREATE TABLE IF NOT EXISTS model_experiment_cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    experiment_id INTEGER NOT NULL
                        REFERENCES model_experiments(id) ON DELETE CASCADE,
                    case_order INTEGER NOT NULL CHECK (case_order > 0),
                    prompt TEXT NOT NULL,
                    baseline_response TEXT NOT NULL,
                    candidate_response TEXT NOT NULL,
                    rating TEXT CHECK (
                        rating IS NULL OR rating IN ('baseline', 'candidate', 'tie')
                    ),
                    rated_at TEXT,
                    UNIQUE (experiment_id, case_order)
                );
                INSERT OR IGNORE INTO model_experiment_cases
                    (experiment_id, case_order, prompt, baseline_response,
                     candidate_response)
                    SELECT id, 1, prompt, baseline_response, candidate_response
                    FROM model_experiments;
                CREATE TABLE IF NOT EXISTS missions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'planned'
                        CHECK (status IN ('planned', 'in_progress', 'completed')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mission_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    step_order INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending', 'in_progress', 'completed', 'blocked')),
                    result TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    UNIQUE (mission_id, step_order)
                );
                CREATE TABLE IF NOT EXISTS mission_experiences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mission_evaluations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    model TEXT NOT NULL,
                    verdict TEXT NOT NULL CHECK (
                        verdict IN (
                            'supported',
                            'partially_supported',
                            'insufficient_evidence'
                        )
                    ),
                    summary TEXT NOT NULL,
                    evidence TEXT NOT NULL,
                    uncertainties TEXT NOT NULL,
                    next_time TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mission_experience_uses (
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    experience_id INTEGER NOT NULL REFERENCES mission_experiences(id)
                        ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (mission_id, experience_id)
                );
                CREATE TABLE IF NOT EXISTS mission_corrections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    model TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    root_cause TEXT NOT NULL,
                    uncertainties TEXT NOT NULL,
                    next_steps TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS procedures (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    source_mission_id INTEGER REFERENCES missions(id)
                        ON DELETE SET NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS procedure_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    procedure_id INTEGER NOT NULL REFERENCES procedures(id)
                        ON DELETE CASCADE,
                    step_order INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    UNIQUE (procedure_id, step_order)
                );
                CREATE TABLE IF NOT EXISTS mission_procedure_uses (
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    procedure_id INTEGER NOT NULL REFERENCES procedures(id)
                        ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (mission_id, procedure_id)
                );
                CREATE TABLE IF NOT EXISTS procedure_outcomes (
                    mission_id INTEGER NOT NULL REFERENCES missions(id)
                        ON DELETE CASCADE,
                    procedure_id INTEGER NOT NULL REFERENCES procedures(id)
                        ON DELETE CASCADE,
                    outcome TEXT NOT NULL CHECK (
                        outcome IN ('completed', 'blocked')
                    ),
                    recorded_at TEXT NOT NULL,
                    PRIMARY KEY (mission_id, procedure_id)
                );
                CREATE TABLE IF NOT EXISTS software_workflows (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    app TEXT NOT NULL,
                    goal TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS software_workflow_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id INTEGER NOT NULL
                        REFERENCES software_workflows(id) ON DELETE CASCADE,
                    step_order INTEGER NOT NULL,
                    instruction TEXT NOT NULL,
                    action_json TEXT NOT NULL,
                    capture_width INTEGER NOT NULL,
                    capture_height INTEGER NOT NULL,
                    UNIQUE (workflow_id, step_order)
                );
                CREATE TABLE IF NOT EXISTS software_workflow_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workflow_id INTEGER NOT NULL
                        REFERENCES software_workflows(id) ON DELETE CASCADE,
                    step_order INTEGER NOT NULL,
                    outcome TEXT NOT NULL CHECK (
                        outcome IN ('completed', 'blocked')
                    ),
                    note TEXT NOT NULL DEFAULT '',
                    verification TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workspace_trash (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL,
                    content BLOB NOT NULL,
                    sha256 TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    deleted_at TEXT NOT NULL
                );
                """
            )
            experiment_case_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(model_experiment_cases)"
                )
            }
            if "rating" not in experiment_case_columns:
                connection.execute(
                    "ALTER TABLE model_experiment_cases ADD COLUMN rating TEXT "
                    "CHECK (rating IS NULL OR rating IN "
                    "('baseline', 'candidate', 'tie'))"
                )
            if "rated_at" not in experiment_case_columns:
                connection.execute(
                    "ALTER TABLE model_experiment_cases ADD COLUMN rated_at TEXT"
                )
            correction_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(mission_corrections)"
                )
            }
            if "applied_mission_id" not in correction_columns:
                connection.execute(
                    "ALTER TABLE mission_corrections ADD COLUMN "
                    "applied_mission_id INTEGER "
                    "REFERENCES missions(id) ON DELETE SET NULL"
                )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(messages)")
            }
            if "conversation_id" not in columns:
                connection.execute(
                    "ALTER TABLE messages ADD COLUMN conversation_id INTEGER "
                    "REFERENCES conversations(id) ON DELETE CASCADE"
                )
            if "mode" not in columns:
                connection.execute("ALTER TABLE messages ADD COLUMN mode TEXT")
            if "model" not in columns:
                connection.execute("ALTER TABLE messages ADD COLUMN model TEXT")
            timestamp = _timestamp()
            connection.execute(
                "INSERT INTO conversations (title, created_at, updated_at) "
                "SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM conversations)",
                ("Nouvelle conversation", timestamp, timestamp),
            )
            default_id = connection.execute(
                "SELECT id FROM conversations ORDER BY id LIMIT 1"
            ).fetchone()["id"]
            connection.execute(
                "UPDATE messages SET conversation_id = ? "
                "WHERE conversation_id IS NULL",
                (default_id,),
            )

    @staticmethod
    def _validated_experience_ids(experience_ids: Optional[list[int]]) -> list[int]:
        if experience_ids is None:
            return []
        if (
            not isinstance(experience_ids, list)
            or len(experience_ids) > MAX_SELECTED_EXPERIENCES
            or any(
                isinstance(item, bool) or not isinstance(item, int) or item <= 0
                for item in experience_ids
            )
            or len(set(experience_ids)) != len(experience_ids)
        ):
            raise ValueError("La sélection d’expériences est invalide.")
        return experience_ids

    @staticmethod
    def _validated_procedure_ids(procedure_ids: Optional[list[int]]) -> list[int]:
        if procedure_ids is None:
            return []
        if (
            not isinstance(procedure_ids, list)
            or len(procedure_ids) > MAX_SELECTED_EXPERIENCES
            or any(
                isinstance(item, bool) or not isinstance(item, int) or item <= 0
                for item in procedure_ids
            )
            or len(set(procedure_ids)) != len(procedure_ids)
        ):
            raise ValueError("La sélection de procédures est invalide.")
        return procedure_ids

    def list_conversations(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at, "
                "COUNT(m.id) AS message_count "
                "FROM conversations c LEFT JOIN messages m "
                "ON m.conversation_id = c.id "
                "GROUP BY c.id ORDER BY c.updated_at DESC, c.id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_conversation(self, title: str = "Nouvelle conversation") -> int:
        timestamp = _timestamp()
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO conversations (title, created_at, updated_at) "
                "VALUES (?, ?, ?)",
                (title, timestamp, timestamp),
            )
        return int(cursor.lastrowid)

    def rename_conversation(self, conversation_id: int, title: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title, _timestamp(), conversation_id),
            )
        return cursor.rowcount > 0

    def delete_conversation(self, conversation_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            if cursor.rowcount == 0:
                return False
            remaining = connection.execute(
                "SELECT 1 FROM conversations LIMIT 1"
            ).fetchone()
            if remaining is None:
                timestamp = _timestamp()
                connection.execute(
                    "INSERT INTO conversations (title, created_at, updated_at) "
                    "VALUES (?, ?, ?)",
                    ("Nouvelle conversation", timestamp, timestamp),
                )
        return True

    def save_exchange(
        self,
        conversation_id: int,
        user_message: str,
        assistant_message: str,
        mode: str | None = None,
        model: str | None = None,
    ) -> None:
        timestamp = _timestamp()
        with self._connect() as connection:
            conversation = connection.execute(
                "SELECT title FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if conversation is None:
                raise ValueError("Conversation introuvable.")
            connection.executemany(
                "INSERT INTO messages "
                "(role, content, created_at, conversation_id, mode, model) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("user", user_message, timestamp, conversation_id, None, None),
                    (
                        "assistant",
                        assistant_message,
                        timestamp,
                        conversation_id,
                        mode,
                        model,
                    ),
                ],
            )
            title = conversation["title"]
            if title == "Nouvelle conversation":
                title = user_message[:60].strip() or title
            connection.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (title, timestamp, conversation_id),
            )

    def get_history(
        self, conversation_id: Optional[int] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            if conversation_id is None:
                rows = connection.execute(
                    "SELECT id, role, content, created_at, mode, model, "
                    "(SELECT rating FROM message_feedback "
                    "WHERE message_id = messages.id) AS feedback "
                    "FROM messages "
                    "ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, role, content, created_at, mode, model, "
                    "(SELECT rating FROM message_feedback "
                    "WHERE message_id = messages.id) AS feedback "
                    "FROM messages "
                    "WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
                    (conversation_id, limit),
                ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def set_message_feedback(self, message_id: int, rating: int) -> None:
        if (
            isinstance(message_id, bool)
            or not isinstance(message_id, int)
            or message_id <= 0
        ):
            raise ValueError("Identifiant de message invalide.")
        if (
            isinstance(rating, bool)
            or not isinstance(rating, int)
            or rating not in {-1, 1}
        ):
            raise ValueError("L'évaluation doit être positive ou négative.")
        with self._connect() as connection:
            message = connection.execute(
                "SELECT role, mode, model FROM messages WHERE id = ?",
                (message_id,),
            ).fetchone()
            if (
                message is None
                or message["role"] != "assistant"
                or not message["mode"]
                or not message["model"]
            ):
                raise ValueError(
                    "Seules les réponses attribuées à un mode et un modèle "
                    "peuvent être évaluées."
                )
            connection.execute(
                "INSERT INTO message_feedback (message_id, rating, created_at) "
                "VALUES (?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET "
                "rating = excluded.rating, created_at = excluded.created_at",
                (message_id, rating, _timestamp()),
            )

    def model_feedback_stats(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT mode, model, COUNT(*) AS total, "
                "SUM(CASE WHEN rating = 1 THEN 1 ELSE 0 END) AS positive, "
                "SUM(CASE WHEN rating = -1 THEN 1 ELSE 0 END) AS negative "
                "FROM message_feedback "
                "JOIN messages ON messages.id = message_feedback.message_id "
                "WHERE mode IS NOT NULL AND model IS NOT NULL "
                "GROUP BY mode, model ORDER BY mode, model"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_model_experiment(
        self,
        mode: str,
        prompt: str,
        system_prompt: str,
        sampling_options: dict[str, int | float],
        baseline_model: str,
        candidate_model: str,
        baseline_response: str,
        candidate_response: str,
        cases: list[dict[str, str]] | None = None,
    ) -> int:
        experiment_cases = (
            cases
            if cases is not None
            else [
                {
                    "prompt": prompt,
                    "baseline_response": baseline_response,
                    "candidate_response": candidate_response,
                }
            ]
        )
        if not 1 <= len(experiment_cases) <= 5:
            raise ValueError("Une comparaison doit contenir de 1 à 5 cas.")
        if any(
            not isinstance(case, dict)
            or any(
                not isinstance(case.get(key), str) or not case[key].strip()
                for key in ("prompt", "baseline_response", "candidate_response")
            )
            for case in experiment_cases
        ):
            raise ValueError("Les résultats d'un cas de comparaison sont invalides.")
        first_case = experiment_cases[0]
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO model_experiments "
                "(mode, prompt, system_prompt, sampling_options, baseline_model, "
                "candidate_model, baseline_response, candidate_response, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    mode,
                    first_case["prompt"],
                    system_prompt,
                    json.dumps(sampling_options, ensure_ascii=True),
                    baseline_model,
                    candidate_model,
                    first_case["baseline_response"],
                    first_case["candidate_response"],
                    _timestamp(),
                ),
            )
            experiment_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO model_experiment_cases "
                "(experiment_id, case_order, prompt, baseline_response, "
                "candidate_response) VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        experiment_id,
                        case_order,
                        case["prompt"].strip(),
                        case["baseline_response"].strip(),
                        case["candidate_response"].strip(),
                    )
                    for case_order, case in enumerate(experiment_cases, start=1)
                ],
            )
            return experiment_id

    def get_model_experiment(self, experiment_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM model_experiments WHERE id = ?",
                (experiment_id,),
            ).fetchone()
            case_rows = (
                connection.execute(
                    "SELECT case_order, prompt, baseline_response, "
                    "candidate_response, rating, rated_at "
                    "FROM model_experiment_cases "
                    "WHERE experiment_id = ? ORDER BY case_order",
                    (experiment_id,),
                ).fetchall()
                if row is not None
                else []
            )
        if row is None:
            return None
        experiment = dict(row)
        experiment["sampling_options"] = json.loads(
            experiment.pop("sampling_options")
        )
        experiment["cases"] = [dict(case) for case in case_rows]
        return experiment

    def list_model_experiments(self, limit: int = 20) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("La limite d'expériences est invalide.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM model_experiments ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            experiment_ids = [row["id"] for row in rows]
            case_rows = (
                connection.execute(
                    "SELECT experiment_id, case_order, prompt, baseline_response, "
                    "candidate_response, rating, rated_at "
                    "FROM model_experiment_cases "
                    "WHERE experiment_id IN ("
                    + ",".join("?" for _ in experiment_ids)
                    + ") ORDER BY experiment_id, case_order",
                    experiment_ids,
                ).fetchall()
                if experiment_ids
                else []
            )
        cases_by_experiment: dict[int, list[dict[str, Any]]] = {}
        for case in case_rows:
            cases_by_experiment.setdefault(case["experiment_id"], []).append(
                {
                    "case_order": case["case_order"],
                    "prompt": case["prompt"],
                    "baseline_response": case["baseline_response"],
                    "candidate_response": case["candidate_response"],
                    "rating": case["rating"],
                    "rated_at": case["rated_at"],
                }
            )
        experiments = []
        for row in rows:
            experiment = dict(row)
            experiment["sampling_options"] = json.loads(
                experiment.pop("sampling_options")
            )
            experiment["cases"] = cases_by_experiment.get(experiment["id"], [])
            experiments.append(experiment)
        return experiments

    def decide_model_experiment(
        self, experiment_id: int, decision: str
    ) -> bool:
        if (
            isinstance(experiment_id, bool)
            or not isinstance(experiment_id, int)
            or experiment_id <= 0
        ):
            raise ValueError("Identifiant d'expérience invalide.")
        if (
            not isinstance(decision, str)
            or decision not in {"baseline", "candidate", "inconclusive"}
        ):
            raise ValueError("Décision d'expérience invalide.")
        with self._connect() as connection:
            experiment = connection.execute(
                "SELECT mode, candidate_model, decision FROM model_experiments "
                "WHERE id = ?",
                (experiment_id,),
            ).fetchone()
            if experiment is None:
                raise ValueError("Expérience de modèle introuvable.")
            if experiment["decision"] != "pending":
                raise ValueError("Cette expérience a déjà été classée.")
            if decision in {"baseline", "candidate"}:
                unrated = connection.execute(
                    "SELECT COUNT(*) AS count FROM model_experiment_cases "
                    "WHERE experiment_id = ? AND rating IS NULL",
                    (experiment_id,),
                ).fetchone()["count"]
                if unrated:
                    raise ValueError(
                        "Évalue chaque cas de la suite avant de choisir un modèle."
                    )
            if decision == "candidate":
                connection.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (
                        f"mode_model:{experiment['mode']}",
                        experiment["candidate_model"],
                    ),
                )
            connection.execute(
                "UPDATE model_experiments SET decision = ?, decided_at = ? "
                "WHERE id = ? AND decision = 'pending'",
                (decision, _timestamp(), experiment_id),
            )
        return True

    def rate_model_experiment_case(
        self,
        experiment_id: int,
        case_order: int,
        rating: str,
    ) -> None:
        if (
            isinstance(experiment_id, bool)
            or not isinstance(experiment_id, int)
            or experiment_id <= 0
            or isinstance(case_order, bool)
            or not isinstance(case_order, int)
            or case_order <= 0
        ):
            raise ValueError("Identifiant de cas invalide.")
        if not isinstance(rating, str) or rating not in {
            "baseline",
            "candidate",
            "tie",
        }:
            raise ValueError("Évaluation de cas invalide.")
        with self._connect() as connection:
            experiment = connection.execute(
                "SELECT decision FROM model_experiments WHERE id = ?",
                (experiment_id,),
            ).fetchone()
            if experiment is None:
                raise ValueError("Expérience de modèle introuvable.")
            if experiment["decision"] != "pending":
                raise ValueError("Cette expérience a déjà été classée.")
            cursor = connection.execute(
                "UPDATE model_experiment_cases SET rating = ?, rated_at = ? "
                "WHERE experiment_id = ? AND case_order = ?",
                (rating, _timestamp(), experiment_id, case_order),
            )
            if cursor.rowcount != 1:
                raise ValueError("Cas de comparaison introuvable.")

    def get_memories(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, key, value, updated_at FROM memories ORDER BY key"
            ).fetchall()
        return [dict(row) for row in rows]

    def save_memory(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO memories (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = excluded.updated_at",
                (key, value, _timestamp()),
            )

    def delete_memory(self, memory_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM memories WHERE id = ?", (memory_id,)
            )
        return cursor.rowcount > 0

    def search_knowledge(self, query: str = "") -> list[dict[str, Any]]:
        with self._connect() as connection:
            if query:
                terms = list(
                    dict.fromkeys(
                        term
                        for term in re.findall(r"[\wÀ-ÿ]{3,}", query.lower())
                        if term not in {"avec", "dans", "pour", "que", "qui", "sur", "une", "les", "des", "est", "mon", "mais", "quoi", "comment"}
                    )
                )[:12]
                if not terms:
                    return []
                clauses = []
                parameters = []
                for term in terms:
                    pattern = "%" + term + "%"
                    clauses.append("(title LIKE ? OR content LIKE ? OR tags LIKE ?)")
                    parameters.extend([pattern, pattern, pattern])
                rows = connection.execute(
                    "SELECT id, title, content, tags, updated_at FROM knowledge "
                    "WHERE " + " OR ".join(clauses) + " ORDER BY updated_at DESC",
                    parameters,
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, title, content, tags, updated_at FROM knowledge "
                    "ORDER BY updated_at DESC"
                ).fetchall()
        return [dict(row) for row in rows]

    def add_knowledge(self, title: str, content: str, tags: str) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO knowledge (title, content, tags, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (title, content, tags, _timestamp()),
            )
        return int(cursor.lastrowid)

    def delete_knowledge(self, knowledge_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM knowledge WHERE id = ?", (knowledge_id,)
            )
        return cursor.rowcount > 0

    def create_mission(
        self,
        title: str,
        goal: str,
        steps: list[tuple[str, str]],
        experience_ids: Optional[list[int]] = None,
        procedure_ids: Optional[list[int]] = None,
    ) -> int:
        selected_experience_ids = self._validated_experience_ids(experience_ids)
        selected_procedure_ids = self._validated_procedure_ids(procedure_ids)
        if not title.strip() or len(title) > 120:
            raise ValueError("Titre de mission invalide.")
        if not goal.strip() or len(goal) > 1000:
            raise ValueError("Objectif de mission invalide.")
        if not 2 <= len(steps) <= 8:
            raise ValueError("Une mission doit contenir de 2 à 8 étapes.")
        for step_title, description in steps:
            if (
                not step_title.strip()
                or len(step_title) > 120
                or not description.strip()
                or len(description) > 500
            ):
                raise ValueError("Étape de mission invalide.")

        timestamp = _timestamp()
        with self._connect() as connection:
            if selected_experience_ids:
                placeholders = ",".join("?" for _ in selected_experience_ids)
                found_ids = {
                    row["id"]
                    for row in connection.execute(
                        f"SELECT id FROM mission_experiences "
                        f"WHERE id IN ({placeholders})",
                        selected_experience_ids,
                    )
                }
                if found_ids != set(selected_experience_ids):
                    raise ValueError(
                        "Une expérience sélectionnée est introuvable."
                    )
            if selected_procedure_ids:
                placeholders = ",".join("?" for _ in selected_procedure_ids)
                found_ids = {
                    row["id"]
                    for row in connection.execute(
                        f"SELECT id FROM procedures "
                        f"WHERE id IN ({placeholders})",
                        selected_procedure_ids,
                    )
                }
                if found_ids != set(selected_procedure_ids):
                    raise ValueError(
                        "Une procédure sélectionnée est introuvable."
                    )
            cursor = connection.execute(
                "INSERT INTO missions (title, goal, created_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (title.strip(), goal.strip(), timestamp, timestamp),
            )
            mission_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO mission_steps "
                "(mission_id, step_order, title, description, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (mission_id, index, step_title.strip(), description.strip(), timestamp)
                    for index, (step_title, description) in enumerate(steps, start=1)
                ],
            )
            connection.executemany(
                "INSERT INTO mission_experience_uses "
                "(mission_id, experience_id, created_at) VALUES (?, ?, ?)",
                [
                    (mission_id, experience_id, timestamp)
                    for experience_id in selected_experience_ids
                ],
            )
            connection.executemany(
                "INSERT INTO mission_procedure_uses "
                "(mission_id, procedure_id, created_at) VALUES (?, ?, ?)",
                [
                    (mission_id, procedure_id, timestamp)
                    for procedure_id in selected_procedure_ids
                ],
            )
        return mission_id

    def list_missions(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT m.id, m.title, m.goal, m.status, m.created_at, m.updated_at, "
                "s.id AS step_id, s.step_order, s.title AS step_title, "
                "s.description AS step_description, s.status AS step_status, "
                "s.result AS step_result, s.updated_at AS step_updated_at "
                "FROM missions m LEFT JOIN mission_steps s ON s.mission_id = m.id "
                "ORDER BY m.updated_at DESC, m.id DESC, s.step_order"
            ).fetchall()

        missions: dict[int, dict[str, Any]] = {}
        for row in rows:
            mission = missions.get(row["id"])
            if mission is None:
                mission = {
                    "id": row["id"],
                    "title": row["title"],
                    "goal": row["goal"],
                    "status": row["status"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "steps": [],
                }
                missions[row["id"]] = mission
            if row["step_id"] is not None:
                mission["steps"].append(
                    {
                        "id": row["step_id"],
                        "order": row["step_order"],
                        "title": row["step_title"],
                        "description": row["step_description"],
                        "status": row["step_status"],
                        "result": row["step_result"],
                        "updated_at": row["step_updated_at"],
                    }
                )
        for mission in missions.values():
            mission["experiences"] = []
            mission["evaluations"] = []
            mission["corrections"] = []
            mission["used_experiences"] = []
            mission["used_procedures"] = []
        for experience in self.list_mission_experiences():
            mission = missions.get(experience["mission_id"])
            if mission is not None:
                mission["experiences"].append(experience)
        for evaluation in self.list_mission_evaluations():
            mission = missions.get(evaluation["mission_id"])
            if mission is not None:
                mission["evaluations"].append(evaluation)
        for experience in self.list_used_mission_experiences():
            mission = missions.get(experience["mission_id"])
            if mission is not None:
                mission["used_experiences"].append(experience)
        for procedure in self.list_used_mission_procedures():
            mission = missions.get(procedure["mission_id"])
            if mission is not None:
                mission["used_procedures"].append(procedure)
        for correction in self.list_mission_corrections():
            mission = missions.get(correction["mission_id"])
            if mission is not None:
                mission["corrections"].append(correction)
        return list(missions.values())

    def add_mission_experience(self, mission_id: int, content: str) -> int:
        if not isinstance(content, str) or not content.strip() or len(content) > 1000:
            raise ValueError(
                "Le retour d’expérience doit contenir de 1 à 1000 caractères."
            )
        with self._connect() as connection:
            mission = connection.execute(
                "SELECT status FROM missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if mission is None:
                raise ValueError("Mission introuvable.")
            if mission["status"] != "completed":
                raise ValueError(
                    "Termine toutes les étapes avant d’enregistrer un retour d’expérience."
                )
            cursor = connection.execute(
                "INSERT INTO mission_experiences (mission_id, content, created_at) "
                "VALUES (?, ?, ?)",
                (mission_id, content.strip(), _timestamp()),
            )
        return int(cursor.lastrowid)

    def list_mission_experiences(
        self, mission_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            if mission_id is None:
                rows = connection.execute(
                    "SELECT e.id, e.mission_id, e.content, e.created_at, m.title "
                    "AS mission_title, m.goal AS mission_goal "
                    "FROM mission_experiences e "
                    "JOIN missions m ON m.id = e.mission_id "
                    "ORDER BY e.created_at DESC, e.id DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT e.id, e.mission_id, e.content, e.created_at, m.title "
                    "AS mission_title, m.goal AS mission_goal "
                    "FROM mission_experiences e "
                    "JOIN missions m ON m.id = e.mission_id "
                    "WHERE e.mission_id = ? ORDER BY e.created_at DESC, e.id DESC",
                    (mission_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def get_mission_experiences(self, experience_ids: list[int]) -> list[dict[str, Any]]:
        experience_ids = self._validated_experience_ids(experience_ids)
        if not experience_ids:
            return []
        placeholders = ",".join("?" for _ in experience_ids)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT e.id, e.mission_id, e.content, e.created_at, "
                "m.title AS mission_title, m.goal AS mission_goal "
                "FROM mission_experiences e JOIN missions m ON m.id = e.mission_id "
                f"WHERE e.id IN ({placeholders})",
                experience_ids,
            ).fetchall()
        by_id = {row["id"]: dict(row) for row in rows}
        if len(by_id) != len(experience_ids):
            raise ValueError("Une expérience sélectionnée est introuvable.")
        return [by_id[experience_id] for experience_id in experience_ids]

    def list_used_mission_experiences(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT uses.mission_id, e.id AS experience_id, e.content, "
                "source.title AS source_mission_title, e.created_at "
                "FROM mission_experience_uses uses "
                "JOIN mission_experiences e ON e.id = uses.experience_id "
                "JOIN missions source ON source.id = e.mission_id "
                "ORDER BY uses.created_at DESC, uses.experience_id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_used_mission_procedures(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT uses.mission_id, p.id AS procedure_id, p.title, "
                "p.description, p.created_at "
                "FROM mission_procedure_uses uses "
                "JOIN procedures p ON p.id = uses.procedure_id "
                "ORDER BY uses.created_at DESC, uses.procedure_id DESC"
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["steps"] = [
                {
                    "order": step["step_order"],
                    "title": step["title"],
                    "description": step["description"],
                }
                for step in self._get_procedure_steps(item["procedure_id"])
            ]
            result.append(item)
        return result

    def _get_procedure_steps(self, procedure_id: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT step_order, title, description FROM procedure_steps "
                "WHERE procedure_id = ? ORDER BY step_order",
                (procedure_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_mission_experience(self, experience_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM mission_experiences WHERE id = ?", (experience_id,)
            )
        return cursor.rowcount > 0

    def create_procedure(
        self,
        title: str,
        description: str,
        source_mission_id: int,
    ) -> int:
        if not isinstance(title, str) or not title.strip() or len(title) > 120:
            raise ValueError("Titre de procédure invalide.")
        if not isinstance(description, str) or len(description) > 1000:
            raise ValueError("Description de procédure invalide.")
        if isinstance(source_mission_id, bool) or not isinstance(source_mission_id, int):
            raise ValueError("Mission source invalide.")
        timestamp = _timestamp()
        with self._connect() as connection:
            mission = connection.execute(
                "SELECT id, status FROM missions WHERE id = ?",
                (source_mission_id,),
            ).fetchone()
            if mission is None:
                raise ValueError("Mission source introuvable.")
            if mission["status"] != "completed":
                raise ValueError(
                    "Termine toutes les étapes avant d’enregistrer une procédure."
                )
            rows = connection.execute(
                "SELECT step_order, title, description FROM mission_steps "
                "WHERE mission_id = ? ORDER BY step_order",
                (source_mission_id,),
            ).fetchall()
            if not 2 <= len(rows) <= 8:
                raise ValueError(
                    "Une procédure doit provenir d’une mission de 2 à 8 étapes."
                )
            cursor = connection.execute(
                "INSERT INTO procedures "
                "(title, description, source_mission_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    title.strip(),
                    description.strip(),
                    source_mission_id,
                    timestamp,
                    timestamp,
                ),
            )
            procedure_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO procedure_steps "
                "(procedure_id, step_order, title, description) "
                "VALUES (?, ?, ?, ?)",
                [
                    (
                        procedure_id,
                        row["step_order"],
                        row["title"],
                        row["description"],
                    )
                    for row in rows
                ],
            )
        return procedure_id

    def list_procedures(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT p.id, p.title, p.description, p.source_mission_id, "
                "p.created_at, p.updated_at, ps.step_order, ps.title AS step_title, "
                "ps.description AS step_description "
                "FROM procedures p "
                "LEFT JOIN procedure_steps ps ON ps.procedure_id = p.id "
                "ORDER BY p.updated_at DESC, p.id DESC, ps.step_order"
            ).fetchall()
            procedures: dict[int, dict[str, Any]] = {}
            for row in rows:
                procedure = procedures.get(row["id"])
                if procedure is None:
                    procedure = {
                        "id": row["id"],
                        "title": row["title"],
                        "description": row["description"],
                        "source_mission_id": row["source_mission_id"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "steps": [],
                    }
                    procedures[row["id"]] = procedure
                if row["step_order"] is not None:
                    procedure["steps"].append(
                        {
                            "order": row["step_order"],
                            "title": row["step_title"],
                            "description": row["step_description"],
                        }
                    )
            for procedure in procedures.values():
                attempts = connection.execute(
                    "SELECT COUNT(*) AS count FROM mission_procedure_uses "
                    "WHERE procedure_id = ?",
                    (procedure["id"],),
                ).fetchone()["count"]
                completed = connection.execute(
                    "SELECT COUNT(*) AS count FROM procedure_outcomes "
                    "WHERE procedure_id = ? AND outcome = 'completed'",
                    (procedure["id"],),
                ).fetchone()["count"]
                blocked = connection.execute(
                    "SELECT COUNT(*) AS count FROM procedure_outcomes "
                    "WHERE procedure_id = ? AND outcome = 'blocked'",
                    (procedure["id"],),
                ).fetchone()["count"]
                procedure["stats"] = {
                    "attempts": attempts,
                    "completed": completed,
                    "blocked": blocked,
                    "success_rate": (
                        round(completed / attempts * 100, 1)
                        if attempts
                        else None
                    ),
                }
            return list(procedures.values())

    def get_procedures(self, procedure_ids: list[int]) -> list[dict[str, Any]]:
        procedure_ids = self._validated_procedure_ids(procedure_ids)
        if not procedure_ids:
            return []
        placeholders = ",".join("?" for _ in procedure_ids)
        procedures = self.list_procedures()
        by_id = {item["id"]: item for item in procedures}
        if any(item not in by_id for item in procedure_ids):
            raise ValueError("Une procédure sélectionnée est introuvable.")
        return [by_id[procedure_id] for procedure_id in procedure_ids]

    def create_software_workflow(
        self,
        title: str,
        description: str,
        app: str,
        goal: str,
        steps: list[dict[str, Any]],
    ) -> int:
        if not isinstance(title, str) or not title.strip() or len(title) > 120:
            raise ValueError("Titre de workflow logiciel invalide.")
        if not isinstance(description, str) or len(description) > 1000:
            raise ValueError("Description de workflow logiciel invalide.")
        if not isinstance(app, str) or not app.strip():
            raise ValueError("Application du workflow invalide.")
        if not isinstance(goal, str) or len(goal) > 1000:
            raise ValueError("Objectif du workflow invalide.")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
            raise ValueError("Un workflow doit contenir de 1 à 50 étapes.")
        for step in steps:
            if not isinstance(step, dict):
                raise ValueError("Étape de workflow invalide.")
            instruction = step.get("instruction")
            action = step.get("action")
            capture_width = step.get("capture_width")
            capture_height = step.get("capture_height")
            if not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 1000:
                raise ValueError("Instruction de workflow invalide.")
            if not isinstance(action, dict):
                raise ValueError("Action de workflow invalide.")
            if (
                isinstance(capture_width, bool)
                or not isinstance(capture_width, int)
                or not 1 <= capture_width <= 1600
                or isinstance(capture_height, bool)
                or not isinstance(capture_height, int)
                or not 1 <= capture_height <= 1600
            ):
                raise ValueError("Dimensions de capture de workflow invalides.")
        timestamp = _timestamp()
        with self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO software_workflows "
                "(title, description, app, goal, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    title.strip(),
                    description.strip(),
                    app.strip(),
                    goal.strip(),
                    timestamp,
                    timestamp,
                ),
            )
            workflow_id = int(cursor.lastrowid)
            connection.executemany(
                "INSERT INTO software_workflow_steps "
                "(workflow_id, step_order, instruction, action_json, "
                "capture_width, capture_height) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        workflow_id,
                        index,
                        step["instruction"],
                        json.dumps(step["action"], ensure_ascii=False),
                        step["capture_width"],
                        step["capture_height"],
                    )
                    for index, step in enumerate(steps, start=1)
                ],
            )
        return workflow_id

    def list_software_workflows(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT w.id, w.title, w.description, w.app, w.goal, "
                "w.created_at, w.updated_at, s.step_order, s.instruction, "
                "s.action_json, s.capture_width, s.capture_height "
                "FROM software_workflows w "
                "LEFT JOIN software_workflow_steps s "
                "ON s.workflow_id = w.id "
                "ORDER BY w.updated_at DESC, w.id DESC, s.step_order"
            ).fetchall()
        workflows: dict[int, dict[str, Any]] = {}
        for row in rows:
            workflow = workflows.get(row["id"])
            if workflow is None:
                workflow = {
                    "id": row["id"],
                    "title": row["title"],
                    "description": row["description"],
                    "app": row["app"],
                    "goal": row["goal"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "steps": [],
                }
                workflows[row["id"]] = workflow
            if row["step_order"] is not None:
                workflow["steps"].append(
                    {
                        "order": row["step_order"],
                        "instruction": row["instruction"],
                        "action": json.loads(row["action_json"]),
                        "capture_width": row["capture_width"],
                        "capture_height": row["capture_height"],
                    }
                )
        for workflow in workflows.values():
            workflow["outcomes"] = self.list_software_workflow_outcomes(
                workflow["id"]
            )
        return list(workflows.values())

    def get_software_workflow(self, workflow_id: int) -> dict[str, Any] | None:
        if isinstance(workflow_id, bool) or not isinstance(workflow_id, int):
            return None
        for workflow in self.list_software_workflows():
            if workflow["id"] == workflow_id:
                return workflow
        return None

    def record_software_workflow_outcome(
        self,
        workflow_id: int,
        step_order: int,
        outcome: str,
        note: str,
        verification: str,
    ) -> int:
        if isinstance(workflow_id, bool) or not isinstance(workflow_id, int):
            raise ValueError("Identifiant de workflow invalide.")
        if isinstance(step_order, bool) or not isinstance(step_order, int) or step_order < 1:
            raise ValueError("Numéro d'étape invalide.")
        if outcome not in {"completed", "blocked"}:
            raise ValueError("Résultat de workflow invalide.")
        if not isinstance(note, str) or len(note) > 2000:
            raise ValueError("Note de résultat invalide.")
        if not isinstance(verification, str) or len(verification) > 2000:
            raise ValueError("Note de vérification invalide.")
        with self._connect() as connection:
            workflow = connection.execute(
                "SELECT id FROM software_workflows WHERE id = ?",
                (workflow_id,),
            ).fetchone()
            if workflow is None:
                raise ValueError("Workflow logiciel introuvable.")
            step = connection.execute(
                "SELECT id FROM software_workflow_steps "
                "WHERE workflow_id = ? AND step_order = ?",
                (workflow_id, step_order),
            ).fetchone()
            if step is None:
                raise ValueError("Étape de workflow introuvable.")
            cursor = connection.execute(
                "INSERT INTO software_workflow_outcomes "
                "(workflow_id, step_order, outcome, note, verification, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    workflow_id,
                    step_order,
                    outcome,
                    note.strip(),
                    verification.strip(),
                    _timestamp(),
                ),
            )
        return int(cursor.lastrowid)

    def list_software_workflow_outcomes(
        self,
        workflow_id: int,
    ) -> list[dict[str, Any]]:
        if isinstance(workflow_id, bool) or not isinstance(workflow_id, int):
            return []
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, workflow_id, step_order, outcome, note, "
                "verification, created_at "
                "FROM software_workflow_outcomes "
                "WHERE workflow_id = ? "
                "ORDER BY created_at DESC, id DESC",
                (workflow_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_software_workflow(self, workflow_id: int) -> bool:
        if isinstance(workflow_id, bool) or not isinstance(workflow_id, int):
            return False
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM software_workflows WHERE id = ?",
                (workflow_id,),
            )
        return cursor.rowcount > 0

    def delete_procedure(self, procedure_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM procedures WHERE id = ?", (procedure_id,)
            )
        return cursor.rowcount > 0

    def add_mission_evaluation(
        self,
        mission_id: int,
        model: str,
        verdict: str,
        summary: str,
        evidence: str,
        uncertainties: str,
        next_time: str,
    ) -> int:
        if not isinstance(model, str) or not model.strip() or len(model) > 120:
            raise ValueError("Modèle d’évaluation invalide.")
        if not isinstance(verdict, str) or verdict not in {
            "supported", "partially_supported", "insufficient_evidence"
        }:
            raise ValueError("Verdict d’évaluation invalide.")
        fields = (summary, evidence, uncertainties, next_time)
        if any(
            not isinstance(value, str) or not value.strip() or len(value) > 1000
            for value in fields
        ):
            raise ValueError("Contenu d’évaluation invalide.")
        with self._connect() as connection:
            mission = connection.execute(
                "SELECT status FROM missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if mission is None:
                raise ValueError("Mission introuvable.")
            if mission["status"] != "completed":
                raise ValueError(
                    "Termine toutes les étapes avant d’évaluer la mission."
                )
            cursor = connection.execute(
                "INSERT INTO mission_evaluations "
                "(mission_id, model, verdict, summary, evidence, uncertainties, "
                "next_time, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    mission_id,
                    model,
                    verdict,
                    summary.strip(),
                    evidence.strip(),
                    uncertainties.strip(),
                    next_time.strip(),
                    _timestamp(),
                ),
            )
        return int(cursor.lastrowid)

    def list_mission_evaluations(
        self, mission_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        fields = (
            "SELECT id, mission_id, model, verdict, summary, evidence, "
            "uncertainties, next_time, created_at FROM mission_evaluations"
        )
        with self._connect() as connection:
            if mission_id is None:
                rows = connection.execute(
                    fields + " ORDER BY created_at DESC, id DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    fields + " WHERE mission_id = ? "
                    "ORDER BY created_at DESC, id DESC",
                    (mission_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def delete_mission_evaluation(self, evaluation_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM mission_evaluations WHERE id = ?", (evaluation_id,)
            )
        return cursor.rowcount > 0

    def add_mission_correction(
        self,
        mission_id: int,
        model: str,
        summary: str,
        root_cause: str,
        uncertainties: str,
        next_steps: list[dict[str, str]],
    ) -> int:
        if not isinstance(model, str) or not model.strip() or len(model) > 120:
            raise ValueError("Modèle de correction invalide.")
        fields = (summary, root_cause, uncertainties)
        if any(
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 1000
            for value in fields
        ):
            raise ValueError("Diagnostic de correction invalide.")
        if (
            not isinstance(next_steps, list)
            or not 2 <= len(next_steps) <= 8
            or any(
                not isinstance(item, dict)
                or not isinstance(item.get("title"), str)
                or not item["title"].strip()
                or len(item["title"]) > 120
                or not isinstance(item.get("description"), str)
                or not item["description"].strip()
                or len(item["description"]) > 500
                for item in next_steps
            )
        ):
            raise ValueError("Plan de correction invalide.")
        with self._connect() as connection:
            mission = connection.execute(
                "SELECT id FROM missions WHERE id = ?", (mission_id,)
            ).fetchone()
            if mission is None:
                raise ValueError("Mission introuvable.")
            cursor = connection.execute(
                "INSERT INTO mission_corrections "
                "(mission_id, model, summary, root_cause, uncertainties, "
                "next_steps, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    mission_id,
                    model,
                    summary.strip(),
                    root_cause.strip(),
                    uncertainties.strip(),
                    json.dumps(next_steps, ensure_ascii=False),
                    _timestamp(),
                ),
            )
        return int(cursor.lastrowid)

    def list_mission_corrections(
        self, mission_id: Optional[int] = None
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            if mission_id is None:
                rows = connection.execute(
                    "SELECT id, mission_id, model, summary, root_cause, "
                    "uncertainties, next_steps, applied_mission_id, created_at "
                    "FROM mission_corrections "
                    "ORDER BY created_at DESC, id DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, mission_id, model, summary, root_cause, "
                    "uncertainties, next_steps, applied_mission_id, created_at "
                    "FROM mission_corrections WHERE mission_id = ? "
                    "ORDER BY created_at DESC, id DESC",
                    (mission_id,),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["next_steps"] = json.loads(item["next_steps"])
            result.append(item)
        return result

    def delete_mission_correction(self, correction_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM mission_corrections WHERE id = ?", (correction_id,)
            )
        return cursor.rowcount > 0

    def replan_from_correction(self, correction_id: int) -> int:
        corrections = self.list_mission_corrections()
        correction = next(
            (item for item in corrections if item["id"] == correction_id),
            None,
        )
        if correction is None:
            raise ValueError("Proposition de correction introuvable.")
        if correction["applied_mission_id"] is not None:
            raise ValueError("Cette correction a déjà créé une mission.")

        source_missions = [
            item
            for item in self.list_missions()
            if item["id"] == correction["mission_id"]
        ]
        if not source_missions:
            raise ValueError("Mission source introuvable.")
        source = source_missions[0]
        title = f"Correction — {source['title']}"[:120]
        goal = (
            f"Appliquer une correction à la mission « {source['title']} » : "
            f"{correction['summary']}"
        )[:1000]
        steps = [
            (item["title"], item["description"])
            for item in correction["next_steps"]
        ]
        mission_id = self.create_mission(title, goal, steps)
        with self._connect() as connection:
            connection.execute(
                "UPDATE mission_corrections SET applied_mission_id = ? "
                "WHERE id = ?",
                (mission_id, correction_id),
            )
        return mission_id

    def update_mission_step(
        self, mission_id: int, step_id: int, status: str, result: str
    ) -> bool:
        if status not in {"pending", "in_progress", "completed", "blocked"}:
            raise ValueError("Statut d’étape invalide.")
        if not isinstance(result, str) or len(result) > 1000:
            raise ValueError("Le résultat doit contenir au maximum 1000 caractères.")

        timestamp = _timestamp()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE mission_steps SET status = ?, result = ?, updated_at = ? "
                "WHERE id = ? AND mission_id = ?",
                (status, result.strip(), timestamp, step_id, mission_id),
            )
            if cursor.rowcount == 0:
                return False
            statuses = [
                row["status"]
                for row in connection.execute(
                    "SELECT status FROM mission_steps WHERE mission_id = ?",
                    (mission_id,),
                )
            ]
            mission_status = (
                "completed"
                if statuses and all(item == "completed" for item in statuses)
                else "in_progress"
                if any(item != "pending" for item in statuses)
                else "planned"
            )
            connection.execute(
                "UPDATE missions SET status = ?, updated_at = ? WHERE id = ?",
                (mission_status, timestamp, mission_id),
            )
            if mission_status in {"completed", "in_progress"}:
                outcome = (
                    "completed"
                    if mission_status == "completed"
                    else "blocked"
                    if any(
                        row["status"] == "blocked"
                        for row in connection.execute(
                            "SELECT status FROM mission_steps "
                            "WHERE mission_id = ?",
                            (mission_id,),
                        )
                    )
                    else None
                )
                if outcome is not None:
                    connection.executemany(
                        "INSERT INTO procedure_outcomes "
                        "(mission_id, procedure_id, outcome, recorded_at) "
                        "SELECT ?, procedure_id, ?, ? "
                        "FROM mission_procedure_uses WHERE mission_id = ? "
                        "ON CONFLICT(mission_id, procedure_id) "
                        "DO UPDATE SET outcome = excluded.outcome, "
                        "recorded_at = excluded.recorded_at",
                        [(mission_id, outcome, timestamp, mission_id)],
                    )
        return True

    def delete_mission(self, mission_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM missions WHERE id = ?", (mission_id,)
            )
        return cursor.rowcount > 0

    def create_workspace_trash(
        self, path: str, content: bytes, sha256: str
    ) -> int:
        if not path or len(content) > 256 * 1024:
            raise ValueError("La sauvegarde de corbeille est invalide.")
        with self._connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) AS count FROM workspace_trash"
            ).fetchone()["count"]
            if count >= self.MAX_WORKSPACE_TRASH_ITEMS:
                raise ValueError(
                    "La corbeille ARGOS est pleine. Restaure un fichier avant "
                    "d'en supprimer un autre."
                )
            cursor = connection.execute(
                "INSERT INTO workspace_trash "
                "(path, content, sha256, size, deleted_at) VALUES (?, ?, ?, ?, ?)",
                (path, content, sha256, len(content), _timestamp()),
            )
        return int(cursor.lastrowid)

    def list_workspace_trash(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, path, sha256, size, deleted_at FROM workspace_trash "
                "ORDER BY deleted_at DESC, id DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_workspace_trash(self, trash_id: int) -> Optional[dict[str, Any]]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id, path, content, sha256, size, deleted_at "
                "FROM workspace_trash WHERE id = ?",
                (trash_id,),
            ).fetchone()
        return dict(row) if row else None

    def delete_workspace_trash(self, trash_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM workspace_trash WHERE id = ?", (trash_id,)
            )
        return cursor.rowcount > 0

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def delete_setting(self, key: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM settings WHERE key = ?", (key,)
            )
        return cursor.rowcount > 0
