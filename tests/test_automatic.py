"""Regression tests for the opt-in memory planner, without a live profile."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location("automatic", Path(__file__).resolve().parents[1] / "automatic.py")
automatic = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(automatic)
plan_memory = automatic.plan_memory
OLD = "Sheer reload timeout: 10s"
NEW = "Sheer reload timeout: 30s"
MESSAGE = "Set the Sheer reload timeout to 30s."


def add(content=NEW):
    return {"target": "memory", "operations": [{"action": "add", "content": content}]}


class PlannerTests(unittest.TestCase):
    def test_user_directed_change_produces_a_native_patch(self):
        original = add()
        for message in (NEW, NEW.lower(), MESSAGE, "Please update SHEER RELOAD TIMEOUT to 30 seconds."):
            with self.subTest(message=message):
                plan = plan_memory(original, "Build frontend first.\n§\n" + OLD, message)
                self.assertEqual(plan, {"target": "memory", "operations": [
                    {"action": "patch", "old_text": OLD, "content": NEW},
                ]})
        self.assertEqual(original, add())

    def test_foreground_setting_variations(self):
        for old, new in (
            ("Sheer reload timeout is 10 seconds.", "Sheer reload timeout is 30 seconds."),
            ("Sheer retries: 2", "Sheer retries: 4"),
            ("Refresh Sheer every 10 minutes.", "Refresh Sheer every 20 minutes."),
            ("Frontend package manager: npm", "Frontend package manager: pnpm"),
            ("Sheer output format: JSON", "Sheer output format: CSV"),
        ):
            with self.subTest(new=new):
                self.assertEqual(plan_memory(add(new), old, new)["operations"], [
                    {"action": "patch", "old_text": old, "content": new},
                ])

    def test_legacy_single_and_new_text_alias(self):
        args = {"target": "user", "action": "add", "new_text": NEW}
        plan = plan_memory(args, OLD, MESSAGE)
        self.assertEqual(plan["target"], "user")
        self.assertEqual(plan["operations"], [{"action": "patch", "old_text": OLD, "content": NEW}])

    def test_directive_can_name_the_setting_with_or_without_the_article(self):
        before = "The Sheer reload timeout is 10 seconds."
        after = "The Sheer reload timeout is 30 seconds."
        self.assertEqual(plan_memory(add(after), before, MESSAGE)["operations"], [
            {"action": "patch", "old_text": before, "content": after},
        ])

    def test_leading_article_does_not_hide_a_conflicting_value_or_exception(self):
        before = "The Sheer reload timeout is 10 seconds."
        after = "The Sheer reload timeout is 30 seconds."
        for other in ("Sheer reload timeout: 15s", "Sheer reload timeout: 10s except on weekends"):
            with self.subTest(other=other):
                self.assertIsNone(plan_memory(add(after), before + "\n§\n" + other, MESSAGE))

    def test_only_equivalent_copies_of_the_same_setting_are_updated(self):
        variation = "Sheer  reload timeout:  10s."
        body = "\r\n§\r\n".join((OLD, "Build frontend first.", variation, OLD))
        plan = plan_memory(add(), body, MESSAGE)
        self.assertEqual(plan["operations"], [
            {"action": "patch", "old_text": OLD, "content": NEW},
            {"action": "patch", "old_text": variation, "content": NEW},
        ])

    def test_ambiguous_or_incomplete_store_stays_for_review(self):
        for body in (
            "", NEW, OLD + " unless load is high", OLD + "\nexcept on weekends",
            OLD + "\n§\nSheer reload timeout: 15s",
            OLD + "\n§\nStaging Sheer reload timeout: 20s",
            OLD + "\n§\nSheer reload timeout: 10s if production is busy.",
            OLD + "\n§\nSHEER reload timeout: 20s", OLD + "\n§\n\ufffd",
            OLD + "\n§\n" + ("x" * 65536), "Sheer reload timeout: 10m",
            "Sheer reload timeout: 10s\nBuild frontend first.", "Other service timeout: 10s",
        ):
            with self.subTest(body=body[:80]):
                self.assertIsNone(plan_memory(add(), body, MESSAGE))

    def test_ambiguous_or_indirect_intent_is_never_automatic(self):
        for message in (
            "", "Remember that.", "What if we set the Sheer reload timeout to 30s?",
            "Do not set the Sheer reload timeout to 30s.", "Keep both. " + MESSAGE,
            "Set the Sheer reload timeout to 30 minutes.", "Set the Sheer reload timeout to 3s.",
            "Set the other reload timeout to 30s.", "Set timeout to 30s.",
            MESSAGE + " Only for production.", "Example: " + NEW, "Set it to 30s.",
        ):
            with self.subTest(message=message):
                self.assertIsNone(plan_memory(add(), OLD, message))

    def test_policies_secrets_and_non_scalar_rules_stay_for_review(self):
        for label in (
            "Sheer API secret timeout", "Sheer token timeout", "Previous Sheer timeout", "Timeout",
            "The timeout", "Temporary Sheer timeout", "Sheer credentials timeout",
            "Sheer timeout unless staging", "Sheer config", "Sheer backup timeout", "Sheer if busy timeout",
            "Sheer and Frontend timeout", "Sheer.command timeout", "Sheer 2026 timeout", "`Sheer` timeout",
        ):
            with self.subTest(label=label):
                new = label + ": 30s"
                self.assertIsNone(plan_memory(add(new), label + ": 10s", new))

    def test_do_not_rewrite_unknown_shapes_or_part_of_a_batch(self):
        for args in (
            {"action": "add", "content": NEW},
            {**add(), "target": "project"}, {**add(), "other": "field"},
            {**add(), "operations": add()["operations"] * 2},
            {**add(), "operations": [{"action": "patch", "content": NEW, "old_text": OLD}]},
            {**add(), "operations": [{"action": "add", "target": "user", "content": NEW}]},
            {**add(), "operations": [{"action": "add", "content": NEW, "new_text": "other"}]},
            {**add(), "operations": None}, {**add(), "operations": [None]}, add([NEW]),
        ):
            with self.subTest(args=args):
                before = deepcopy(args)
                self.assertIsNone(plan_memory(args, OLD, MESSAGE))
                self.assertEqual(args, before)


if __name__ == "__main__":
    unittest.main()
