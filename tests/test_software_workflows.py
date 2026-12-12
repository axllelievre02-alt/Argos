import unittest

from argos.software_workflows import (
    SoftwareAction,
    SoftwareActionPlanner,
    SoftwareWorkflowError,
    SoftwareWorkflowService,
    WindowCapture,
    WindowTarget,
    is_loopback_url,
)


class SoftwareActionPlannerTests(unittest.TestCase):
    def test_accepts_only_bounded_single_actions(self):
        examples = (
            ('{"kind":"click","x":10,"y":20}', "click"),
            ('{"kind":"type_text","text":"Hello"}', "type_text"),
            ('{"kind":"press_key","key":"tab"}', "press_key"),
        )
        for response, expected_kind in examples:
            with self.subTest(expected_kind=expected_kind):
                action = SoftwareActionPlanner._parse_action(response, 100, 100)
                self.assertEqual(action.kind, expected_kind)

    def test_rejects_out_of_bounds_and_unsafe_shapes(self):
        examples = (
            '{"kind":"click","x":100,"y":0}',
            '{"kind":"click","x":true,"y":0}',
            '{"kind":"press_key","key":"ctrl+s"}',
            '{"kind":"press_key","key":"delete"}',
            '{"kind":"type_text","text":"run\\ncommand"}',
            '{"kind":"type_text","text":"safe\\u202eunsafe"}',
            '{"kind":"type_text","text":"x","approved":true}',
            '{"kind":"run_command","command":"anything"}',
        )
        for response in examples:
            with self.subTest(response=response), self.assertRaises(
                SoftwareWorkflowError
            ):
                SoftwareActionPlanner._parse_action(response, 100, 100)


class FakeDesktop:
    def __init__(self):
        self.target = WindowTarget(
            app="vscode",
            handle=123,
            process_id=456,
            title="project - Visual Studio Code",
            bounds=(0, 0, 800, 600),
        )
        self.executed = []

    def list_windows(self, app):
        return [self.target] if app == "vscode" else []

    def capture_window(self, app, handle):
        if app != self.target.app or handle != self.target.handle:
            raise SoftwareWorkflowError(
                "La fenêtre sélectionnée est introuvable.",
                404,
            )
        return WindowCapture(
            target=self.target,
            image_base64="encoded-image",
            width=800,
            height=600,
            restored_to_previous=True,
        )

    def execute(self, target, action, capture_width, capture_height):
        if target != self.target:
            raise SoftwareWorkflowError("La fenêtre a changé.", 409)
        self.executed.append((action, capture_width, capture_height))
        return {"executed": True, "verified": False}


class SoftwareWorkflowServiceTests(unittest.TestCase):
    def setUp(self):
        self.desktop = FakeDesktop()

        def generate(messages, images):
            if not messages or not images:
                raise SoftwareWorkflowError("Contexte de génération manquant.")
            return '{"kind":"click","x":12,"y":34}'

        self.planner = SoftwareActionPlanner(generate)
        self.service = SoftwareWorkflowService(self.desktop, self.planner)

    def test_proposal_does_not_execute_until_approved(self):
        proposal = self.service.propose(
            "vscode",
            123,
            "Create a file",
            "Select the explorer",
        )
        self.assertEqual(proposal["action"], {"kind": "click", "x": 12, "y": 34})
        self.assertEqual(proposal["screenshot"], "encoded-image")
        self.assertEqual(self.desktop.executed, [])

        result = self.service.resolve(proposal["id"], True)
        self.assertTrue(result["approved"])
        self.assertEqual(len(self.desktop.executed), 1)

    def test_rejected_proposal_is_consumed_without_execution(self):
        proposal = self.service.propose(
            "vscode",
            123,
            "Create a file",
            "Select the explorer",
        )
        result = self.service.resolve(proposal["id"], False)
        self.assertFalse(result["approved"])
        self.assertEqual(self.desktop.executed, [])
        with self.assertRaises(SoftwareWorkflowError):
            self.service.resolve(proposal["id"], True)

    def test_only_supported_application_windows_are_listed(self):
        self.assertEqual(self.service.list_windows("vscode")[0]["id"], 123)
        self.assertEqual(self.service.list_windows("blender"), [])
        with self.assertRaises(ValueError):
            self.service.list_windows("unknown")

    def test_planner_receives_image_and_step_context(self):
        received = {}

        def generate(messages, images):
            received["messages"] = messages
            received["images"] = images
            return '{"kind":"press_key","key":"tab"}'

        planner = SoftwareActionPlanner(generate)
        action = planner.propose(
            "blender",
            "Open a project",
            "Move focus to the project picker",
            "image-data",
            640,
            480,
        )
        self.assertEqual(action, SoftwareAction("press_key", key="tab"))
        self.assertEqual(received["images"], ["image-data"])
        self.assertIn(
            "Move focus to the project picker",
            received["messages"][1]["content"],
        )

    def test_action_is_invalidated_if_the_selected_window_changes(self):
        proposal = self.service.propose(
            "vscode",
            123,
            "Create a file",
            "Select the explorer",
        )
        self.desktop.target = WindowTarget(
            app="vscode",
            handle=123,
            process_id=456,
            title="different window",
            bounds=(0, 0, 800, 600),
        )

        with self.assertRaises(SoftwareWorkflowError):
            self.service.resolve(proposal["id"], True)
        self.assertEqual(self.desktop.executed, [])

    def test_recorded_action_can_be_proposed_again_without_model_generation(self):
        proposal = self.service.propose_recorded(
            "vscode",
            123,
            "Sélectionner l'explorateur",
            {"kind": "click", "x": 25, "y": 40},
            800,
            600,
            "Préparer un fichier",
            False,
        )
        self.assertEqual(
            proposal["action"],
            {"kind": "click", "x": 25, "y": 40},
        )
        result = self.service.resolve(proposal["id"], True)
        self.assertTrue(result["approved"])
        self.assertEqual(
            self.desktop.executed[0][0],
            SoftwareAction("click", x=25, y=40),
        )

    def test_recorded_action_is_relocalized_with_adaptation(self):
        proposal = self.service.propose_recorded(
            "vscode",
            123,
            "Sélectionner l'explorateur",
            {"kind": "click", "x": 25, "y": 40},
            800,
            600,
            "Préparer un fichier",
            True,
        )
        self.assertEqual(
            proposal["action"],
            {"kind": "click", "x": 12, "y": 34},
        )
        self.assertEqual(
            proposal["stored_action"],
            {"kind": "click", "x": 25, "y": 40},
        )
        self.assertIn("relocalisée", proposal["adaptation"])

    def test_approval_returns_observable_capture_verification(self):
        proposal = self.service.propose(
            "vscode",
            123,
            "Create a file",
            "Select the explorer",
        )
        result = self.service.resolve(proposal["id"], True)
        self.assertIn("verification", result["result"])
        self.assertIn("after_screenshot", result["result"])


class LocalModelAddressTests(unittest.TestCase):
    def test_only_loopback_model_addresses_are_allowed(self):
        for address in (
            "http://127.0.0.1:11434",
            "http://localhost:11434",
            "http://[::1]:11434",
        ):
            with self.subTest(address=address):
                self.assertTrue(is_loopback_url(address))
        for address in (
            "http://192.168.1.10:11434",
            "http://ollama.example:11434",
            "not a url",
            "http://[",
        ):
            with self.subTest(address=address):
                self.assertFalse(is_loopback_url(address))


if __name__ == "__main__":
    unittest.main()
