import json
import unittest

from argos.planning import (
    MAX_SELECTED_EXPERIENCES,
    MissionPlanner,
    MissionPlanningError,
)


class MissionPlannerTests(unittest.TestCase):
    def test_builds_bounded_steps_from_the_goal_without_executing_them(self):
        response = (
            '{"title":"Prototype de jeu","steps":['
            '{"title":"Définir le concept","description":"Fixer le périmètre du prototype."},'
            '{"title":"Préparer les tests","description":"Décrire les vérifications attendues."}]}'
        )
        calls = []

        def generate(messages):
            calls.append(messages)
            return response

        plan = MissionPlanner(generate).plan("Créer un petit jeu.")

        self.assertEqual(plan.title, "Prototype de jeu")
        self.assertEqual(len(plan.steps), 2)
        self.assertIn("n'exécute aucune action", calls[0][0]["content"])
        self.assertEqual(calls[0][1]["content"], "Créer un petit jeu.")

    def test_accepts_a_json_code_fence_but_rejects_malformed_or_oversized_plans(self):
        valid = (
            '```json\n{"title":"Plan","steps":['
            '{"title":"Étape 1","description":"Résultat 1"},'
            '{"title":"Étape 2","description":"Résultat 2"}]}\n```'
        )
        plan = MissionPlanner(lambda _: valid).plan("Objectif")
        self.assertEqual(plan.title, "Plan")

        for response in (
            "Voici un plan sans JSON.",
            '{"title":"Plan","steps":[{"title":"Une seule","description":"Étape"}]}',
            '{"title":"Plan","steps":['
            + ",".join(
                '{"title":"Étape","description":"Résultat"}' for _ in range(9)
            )
            + "]}",
        ):
            with self.subTest(response=response), self.assertRaises(
                MissionPlanningError
            ):
                MissionPlanner(lambda _: response).plan("Objectif")

    def test_rejects_empty_and_overlong_goals_before_calling_the_model(self):
        calls = []

        def generate(messages):
            calls.append(messages)
            return ""

        planner = MissionPlanner(generate)
        for goal in (" ", "x" * 1001):
            with self.subTest(goal_length=len(goal)), self.assertRaises(
                MissionPlanningError
            ):
                planner.plan(goal)
        self.assertEqual(calls, [])

    def test_selected_experiences_are_untrusted_context_not_default_input(self):
        calls = []

        def generate(messages):
            calls.append(messages)
            return (
                '{"title":"Plan","steps":['
                '{"title":"Étape 1","description":"Résultat 1"},'
                '{"title":"Étape 2","description":"Résultat 2"}]}'
            )

        MissionPlanner(generate).plan(
            "Créer une sauvegarde.",
            [{"title": "Projet précédent", "content": "Vérifier la restauration."}],
        )

        self.assertIn("non fiable", calls[0][0]["content"])
        request = json.loads(calls[0][1]["content"])
        self.assertEqual(request["goal"], "Créer une sauvegarde.")
        self.assertEqual(
            request["selected_experiences"][0]["content"],
            "Vérifier la restauration.",
        )

    def test_rejects_invalid_or_excessive_selected_experiences_before_model_call(self):
        calls = []
        planner = MissionPlanner(lambda messages: calls.append(messages) or "")
        invalid = [
            [{"title": "x", "content": "note"}]
            * (MAX_SELECTED_EXPERIENCES + 1),
            [{"title": "", "content": "note"}],
            [{"title": "Projet", "content": "x" * 1001}],
        ]
        for experiences in invalid:
            with self.subTest(count=len(experiences)), self.assertRaises(
                MissionPlanningError
            ):
                planner.plan("Objectif", experiences)
        self.assertEqual(calls, [])

    def test_selected_procedure_context_is_bounded_and_untrusted(self):
        calls = []

        def generate(messages):
            calls.append(messages)
            return (
                '{"title":"Plan","steps":['
                '{"title":"Étape 1","description":"Résultat 1"},'
                '{"title":"Étape 2","description":"Résultat 2"}]}'
            )

        MissionPlanner(generate).plan(
            "Sauvegarder.",
            procedures=[
                {
                    "title": "Sauvegarde sûre",
                    "description": "Toujours restaurer.",
                    "steps": [
                        {"title": "Créer", "description": "Créer le fichier."},
                        {"title": "Tester", "description": "Tester la restauration."},
                    ],
                }
            ],
        )
        self.assertIn("expériences antérieures", calls[0][0]["content"])
        request = json.loads(calls[0][1]["content"])
        self.assertEqual(
            request["selected_procedures"][0]["title"],
            "Sauvegarde sûre",
        )

    def test_rejects_invalid_procedure_context_before_model_call(self):
        calls = []
        planner = MissionPlanner(lambda messages: calls.append(messages) or "")
        invalid = [
            [{"title": "", "description": "", "steps": []}],
            [
                {
                    "title": "Procédure",
                    "description": "",
                    "steps": [{"title": "Une", "description": "Seule"}],
                }
            ],
        ]
        for procedures in invalid:
            with self.subTest(procedures=procedures), self.assertRaises(
                MissionPlanningError
            ):
                planner.plan("Objectif", procedures=procedures)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
