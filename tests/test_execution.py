import json
import tempfile
import unittest
from pathlib import Path

from argos.execution import (
    MissionActionError,
    MissionActionPlanner,
    MissionExecutor,
)
from argos.tools import (
    ToolAccessError,
    ToolConflictError,
    ToolNotFoundError,
    ToolRegistry,
    WorkspaceTools,
)


class MissionActionPlannerTests(unittest.TestCase):
    def test_accepts_only_the_fixed_action_shapes(self):
        planner = MissionActionPlanner(
            lambda _: '{"kind":"write_file","path":"notes.txt","content":"safe"}'
        )
        action = planner.propose("Goal", "Step", "Description")
        self.assertEqual(action.kind, "write_file")
        self.assertEqual(action.path, "notes.txt")
        self.assertEqual(action.content, "safe")

        for response in (
            "not JSON",
            '{"kind":"run_command","command":"python anything.py"}',
            '{"kind":"write_file","path":"notes.txt","content":"x","approved":true}',
            '{"kind":"unsupported","reason":"Cette action est hors périmètre."}',
        ):
            with self.subTest(response=response), self.assertRaises(
                MissionActionError
            ):
                MissionActionPlanner(lambda _: response).propose(
                    "Goal", "Step", "Description"
                )

    def test_accepts_delete_install_and_fixed_check_actions(self):
        responses = (
            ('{"kind":"delete_file","path":"notes.txt"}', "delete_file"),
            ('{"kind":"install_requirements"}', "install_requirements"),
            (
                '{"kind":"run_project_check","check":"javascript_syntax"}',
                "run_project_check",
            ),
        )
        for response, expected_kind in responses:
            with self.subTest(expected_kind=expected_kind):
                action = MissionActionPlanner(lambda _: response).propose(
                    "Goal", "Step", "Description"
                )
                self.assertEqual(action.kind, expected_kind)

        with self.assertRaises(MissionActionError):
            MissionActionPlanner(
                lambda _: '{"kind":"run_project_check","check":[]}'
            ).propose("Goal", "Step", "Description")


class MissionExecutorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.workspace = WorkspaceTools(self.root)
        self.registry = ToolRegistry()
        self.workspace.register(self.registry)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _executor(self, response):
        planner = MissionActionPlanner(lambda _: response)
        return MissionExecutor(self.registry, self.workspace, planner)

    def test_file_action_requires_approval_and_can_be_used_only_once(self):
        executor = self._executor(
            json.dumps(
                {"kind": "write_file", "path": "created.txt", "content": "ARGOS"},
                ensure_ascii=False,
            )
        )
        proposal = executor.propose(1, 2, "Goal", "Create file", "Write notes")
        self.assertIn("+ARGOS", proposal["preview"])
        self.assertFalse((self.root / "created.txt").exists())

        denied = executor.resolve(proposal["id"], False)
        self.assertFalse(denied["approved"])
        self.assertFalse((self.root / "created.txt").exists())
        with self.assertRaises(ToolNotFoundError):
            executor.resolve(proposal["id"], True)

        proposal = executor.propose(1, 2, "Goal", "Create file", "Write notes")
        approved = executor.resolve(proposal["id"], True)
        self.assertTrue(approved["result"]["verified"])
        self.assertEqual((self.root / "created.txt").read_text(encoding="utf-8"), "ARGOS")

    def test_write_proposal_is_invalidated_if_the_target_changes(self):
        target = self.root / "notes.txt"
        target.write_text("before", encoding="utf-8")
        executor = self._executor(
            '{"kind":"write_file","path":"notes.txt","content":"after"}'
        )
        proposal = executor.propose(1, 2, "Goal", "Update file", "Edit notes")
        target.write_text("changed after preview", encoding="utf-8")

        with self.assertRaises(ToolConflictError):
            executor.resolve(proposal["id"], True)
        self.assertEqual(
            target.read_text(encoding="utf-8"),
            "changed after preview",
        )

    def test_action_is_invalidated_if_its_mission_step_is_completed(self):
        executor = self._executor(
            '{"kind":"write_file","path":"created.txt","content":"new"}'
        )
        proposal = executor.propose(1, 2, "Goal", "Create file", "Write notes")

        with self.assertRaises(ToolConflictError):
            executor.resolve(proposal["id"], True, lambda *_: False)
        self.assertFalse((self.root / "created.txt").exists())

    def test_write_proposal_cannot_create_an_unapproved_parent_directory(self):
        executor = self._executor(
            '{"kind":"write_file","path":"missing/new.txt","content":"new"}'
        )
        with self.assertRaises(MissionActionError):
            executor.propose(1, 2, "Goal", "Create file", "Write notes")
        self.assertFalse((self.root / "missing").exists())

    def test_test_action_preview_contains_only_the_fixed_command(self):
        (self.root / "tests").mkdir()
        executor = self._executor('{"kind":"run_project_tests"}')
        proposal = executor.propose(1, 2, "Goal", "Run tests", "Verify changes")
        self.assertIn("-m unittest discover -s tests -v", proposal["preview"])
        self.assertNotIn("command", proposal)

    def test_project_test_tool_runs_only_after_approval(self):
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "test_sample.py").write_text(
            "import unittest\n\n"
            "class SampleTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        with self.assertRaises(ToolAccessError):
            self.registry.execute("workspace.run_project_tests")

        result = self.registry.execute(
            "workspace.run_project_tests",
            approved=True,
        )
        self.assertEqual(result["exit_code"], 0)
        self.assertTrue(result["verified"])


if __name__ == "__main__":
    unittest.main()
