"""Isolated live-hook checks for profile and project instruction files."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from test_plugin import plugin


OLD = "Always restart the worker after deployment."
NEW = "Never restart the worker after deployment."


class LiveBootstrapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "profile"
        self.work = Path(temp.name) / "project"
        self.agents = self.work / "AGENTS.md"
        self.memory = self.home / "memories" / "MEMORY.md"
        self.memory.parent.mkdir(parents=True)
        (self.work / ".git").mkdir(parents=True)

    def engine(self, **kwargs):
        engine = plugin.Engine(str(self.home), workspace=str(self.work), **kwargs)
        engine.before_llm(session_id="s", user_message="Remember the worker deployment guidance.")
        self.addCleanup(engine.close)
        return engine

    def add(self, engine, *rules, target="memory"):
        operations = [{"action": "add", "content": text} for text in rules]
        return engine.before_tool("memory", {"target": target, "operations": operations}, session_id="s")

    def test_memory_add_points_to_opposite_project_instruction_even_after_read(self):
        self.agents.write_text(f"# Release\n- {OLD}", encoding="utf8")
        engine = self.engine()
        engine.after_tool("read_file", {"path": str(self.agents)}, status="ok", session_id="s")
        result = self.add(engine, "the", "Prefer peaches in summer.", NEW)
        self.assertIn("opposite instructions", result["message"])
        self.assertIn("AGENTS.md", result["message"])
        self.assertNotIn(OLD, result["message"])
        self.assertIsNone(self.add(engine, "the", "Prefer peaches in summer.", NEW))

    def test_same_file_and_cross_file_appends_check_only_new_rules(self):
        self.memory.write_text(OLD, encoding="utf8")
        for initial, expected in (("Unrelated guidance.", "MEMORY.md"), (OLD, "AGENTS.md")):
            self.agents.write_text(initial, encoding="utf8")
            for tool, args in (
                ("patch", {"path": str(self.agents), "old_string": initial, "new_string": initial + "\n" + NEW}),
                ("patch", {"patch": f"*** Begin Patch\n*** Update File: {self.agents}\n@@\n {initial}\n+{NEW}\n*** End Patch"}),
                ("write_file", {"path": str(self.agents), "content": initial + "\n" + NEW}),
            ):
                with self.subTest(tool=tool, expected=expected):
                    result = self.engine().before_tool(tool, args, session_id="s")
                    self.assertIn(expected, result["message"])
                    self.assertIn("opposite instructions", result["message"])
        unrelated = {"path": str(self.agents), "content": OLD + "\nUse plain vegetable stock."}
        self.assertIsNone(self.engine().before_tool("write_file", unrelated, session_id="s"))

    def test_scalar_change_across_profile_and_project(self):
        (self.home / "SOUL.md").write_text("Worker timeout: 30s", encoding="utf8")
        result = self.engine().before_tool(
            "write_file", {"path": str(self.agents), "content": "Worker timeout: 45s"}, session_id="s"
        )
        self.assertIn("different values", result["message"])
        self.assertIn("SOUL.md", result["message"])

    def test_one_store_match_does_not_mask_a_second_project_conflict(self):
        self.memory.write_text("Check the printer queue every morning.", encoding="utf8")
        self.agents.write_text(OLD, encoding="utf8")
        result = self.add(self.engine(), "Check the printer queue every morning.", NEW)
        self.assertIn("MEMORY.md", result["message"])
        self.assertIn("AGENTS.md", result["message"])
        self.assertIn("opposite instructions", result["message"])

    def test_in_place_changes_pass_even_when_another_file_still_has_the_old_rule(self):
        self.memory.write_text(OLD, encoding="utf8")
        self.agents.write_text("# Release\n" + OLD, encoding="utf8")
        for tool, args in (
            ("patch", {"path": str(self.agents), "old_string": OLD, "new_string": NEW}),
            ("write_file", {"path": str(self.agents), "content": "# Release\n" + NEW}),
            ("memory", {"target": "memory", "operations": [{"action": "patch", "old_text": OLD, "content": NEW}]}),
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(self.engine().before_tool(tool, args, session_id="s"))

    def test_disabled_instructions_skip_cursor_profile_and_project_probes(self):
        cursor = self.work / ".cursor" / "rules" / "deploy.mdc"
        cursor.parent.mkdir(parents=True)
        files = (self.agents, self.home / "SOUL.md", cursor, self.work / ".cursorrules")
        for path in files:
            path.write_text(OLD, encoding="utf8")
        engine = self.engine(bootstrap=False)
        with mock.patch.object(os, "open", wraps=os.open) as opened, mock.patch.object(
            os, "scandir", wraps=os.scandir
        ) as listed:
            self.assertIsNone(self.add(engine, NEW))
            for path in files:
                write = {"path": str(path), "content": OLD + "\n" + NEW}
                patch = {"path": str(path), "old_string": OLD, "new_string": OLD + "\n" + NEW}
                self.assertIsNone(engine.before_tool("write_file", write, session_id="s"))
                self.assertIsNone(engine.before_tool("patch", patch, session_id="s"))
            opened.assert_not_called()
            listed.assert_not_called()

    def test_disabled_instructions_keep_memory_stores_and_ordinary_notes(self):
        for target, name in (("memory", "MEMORY.md"), ("user", "USER.md")):
            self.memory.with_name(name).write_text(OLD, encoding="utf8")
            result = self.add(self.engine(bootstrap=False), NEW, target=target)
            self.assertIn(name, result["message"])
            self.assertIn("opposite instructions", result["message"])
        (self.work / "deploy.md").write_text(OLD, encoding="utf8")
        result = self.engine(bootstrap=False).before_tool(
            "write_file", {"path": "guide.md", "content": NEW}, session_id="s"
        )
        self.assertIn("deploy.md", result["message"])

    def test_policy_denied_project_instruction_is_never_read(self):
        self.agents.write_text(OLD, encoding="utf8")
        engine = self.engine(read_blocked=lambda path: Path(path) == self.agents)
        with mock.patch.object(os, "open", wraps=os.open) as opened:
            self.assertIsNone(self.add(engine, NEW))
        self.assertNotIn(self.agents, [Path(call.args[0]) for call in opened.call_args_list])
        self.memory.write_text(OLD, encoding="utf8")
        self.assertIsNone(engine.before_tool("write_file", {"path": str(self.agents), "content": NEW}, session_id="s"))
