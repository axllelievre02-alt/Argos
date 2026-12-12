import json
import unittest

from argos.evaluation import MissionEvaluationError, MissionEvaluator


class MissionEvaluatorTests(unittest.TestCase):
    def test_builds_a_bounded_evaluation_from_mission_evidence(self):
        response = json.dumps(
            {
                "verdict": "partially_supported",
                "summary": "Le résultat est partiellement étayé.",
                "evidence": "Deux étapes contiennent des notes.",
                "uncertainties": "Aucun journal de test n'est joint.",
                "next_time": "Conserver la sortie des tests.",
            },
            ensure_ascii=False,
        )
        calls = []

        def generate(messages):
            calls.append(messages)
            return response

        evaluation = MissionEvaluator(generate).evaluate(
            "Créer un prototype.",
            [{"title": "Tests", "status": "completed", "result": "Tests verts."}],
            ["Les tests ont aidé."],
        )

        self.assertEqual(evaluation.verdict, "partially_supported")
        self.assertIn("non fiables", calls[0][0]["content"])
        evidence = json.loads(calls[0][1]["content"])
        self.assertEqual(evidence["goal"], "Créer un prototype.")
        self.assertEqual(evidence["steps"][0]["result"], "Tests verts.")
        self.assertEqual(evidence["user_experiences"], ["Les tests ont aidé."])

    def test_rejects_malformed_or_unsupported_evaluations(self):
        invalid_responses = (
            "not JSON",
            json.dumps(
                {
                    "verdict": "success",
                    "summary": "Résumé",
                    "evidence": "Preuve",
                    "uncertainties": "Doutes",
                    "next_time": "Suite",
                }
            ),
            json.dumps(
                {
                    "verdict": "supported",
                    "summary": "Résumé",
                    "evidence": "Preuve",
                    "uncertainties": "Doutes",
                }
            ),
        )
        for response in invalid_responses:
            with self.subTest(response=response):
                evaluator = MissionEvaluator(lambda _messages: response)
                with self.assertRaises(MissionEvaluationError):
                    evaluator.evaluate("Goal", [], [])

    def test_accepts_a_json_code_fence(self):
        response = (
            '```json\n{"verdict":"insufficient_evidence",'
            '"summary":"Pas assez d’éléments.",'
            '"evidence":"Aucun résultat n’est noté.",'
            '"uncertainties":"Les étapes seules ne prouvent rien.",'
            '"next_time":"Conserver des résultats concrets."}\n```'
        )
        evaluation = MissionEvaluator(lambda _messages: response).evaluate(
            "Goal", [], []
        )
        self.assertEqual(evaluation.verdict, "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()
