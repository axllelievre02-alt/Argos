import json
import unittest

from argos.correction import MissionCorrectionError, MissionCorrector


class MissionCorrectorTests(unittest.TestCase):
    def test_builds_bounded_correction_plan(self):
        calls = []

        def generate(messages):
            calls.append(messages)
            return json.dumps(
                {
                    "summary": "Le contrôle échoue après l’écriture.",
                    "root_cause": "Une dépendance peut manquer.",
                    "uncertainties": "La sortie complète n’est pas disponible.",
                    "next_steps": [
                        {"title": "Lire la sortie", "description": "Conserver l’erreur exacte."},
                        {"title": "Corriger", "description": "Modifier uniquement l’hypothèse liée."},
                    ],
                },
                ensure_ascii=False,
            )

        correction = MissionCorrector(generate).diagnose(
            "Réparer le projet.",
            [{"title": "Tester", "status": "blocked", "result": "Code 1"}],
        )

        self.assertEqual(len(correction.next_steps), 2)
        self.assertIn("prétends pas avoir exécuté", calls[0][0]["content"])
        request = json.loads(calls[0][1]["content"])
        self.assertEqual(request["steps"][0]["status"], "blocked")

    def test_rejects_malformed_or_too_short_corrections(self):
        for response in (
            "Pas du JSON.",
            json.dumps(
                {
                    "summary": "Résumé",
                    "root_cause": "Cause",
                    "uncertainties": "Incertitude",
                    "next_steps": [{"title": "Une seule", "description": "Étape"}],
                }
            ),
        ):
            with self.subTest(response=response), self.assertRaises(
                MissionCorrectionError
            ):
                MissionCorrector(lambda _: response).diagnose("Goal", [])


if __name__ == "__main__":
    unittest.main()
