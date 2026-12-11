"""Possible conflict signals require an unchanged subject and scope."""
import importlib.util
from pathlib import Path
import unittest


SPEC = importlib.util.spec_from_file_location("conflict", Path(__file__).resolve().parents[1] / "conflict.py")
conflict = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(conflict)


class ConflictTests(unittest.TestCase):
    def check_pairs(self, expected, pairs):
        for left, right in pairs:
            with self.subTest(left=left, right=right):
                self.assertEqual(conflict.conflict_reason(left, right), expected)
                self.assertEqual(conflict.conflict_reason(right, left), expected)

    def test_opposite_instructions(self):
        self.check_pairs("opposite instructions", [
            ("Always reload Sheer after config edits.", "- Never reload Sheer after config edits."),
            ("Use `pnpm` for the frontend", "Do not use pnpm for the frontend."),
            ("Enable debug logging in staging", "Disable debug logging in staging"),
            ("Allow automatic deployments", "Deny automatic deployments"),
            ("You must cache API responses", "You must not cache API responses"),
            ("Store server logs", "Don’t store server logs."),
            ("Production: always use TLS", "Production: never use TLS"),
        ])

    def test_changed_values(self):
        self.check_pairs("different values", [
            ("Sheer reload timeout: 10s", "Sheer reload timeout is 30 seconds."),
            ("Poll the dashboard every 3 minutes.", "Poll the dashboard every 1h."),
            ("Frontend package manager = npm", "Frontend package manager: pnpm"),
            ("Use YAML for release notes.", "Use JSON for release notes"),
            ("1. Retries: 2", "Retries: 5"),
            ("Sheer verification: on", "Sheer verification: off"),
        ])

    def test_equivalent_values_and_instructions(self):
        self.check_pairs("", [
            ("Timeout: 1.5 minutes", "Timeout: 90 sec"),
            ("Wait 1s before reload", "Wait 1000 milliseconds before reload"),
            ("Delay = 24 hours", "Delay is 1 day"),
            ("Set retry interval to 2 hr", "Set retry interval to 120 mins"),
            ("Always use the proxy.", "Use the proxy"),
            ("Never disable uploads", "Enable uploads"),
            ("Retries: 2", "Retries: 2.0"),
        ])

    def test_uncertain_scope_or_exceptions(self):
        self.check_pairs("", [
            ("Restart Sheer after config changes", "Never restart Sheer after binary upgrades"),
            ("Enable logging in staging", "Disable logging in production"),
            ("Never cache requests", "Cache requests only if authenticated"),
            ("Enable logging unless offline", "Disable logging unless offline"),
            ("Production timeout: 10s", "Staging timeout: 30s"),
            ("Wait 60s and retry every 30s", "Wait 60s and retry every 10s"),
            ("Timeout: 10s\nExcept during upgrades", "Timeout: 20s\nExcept during upgrades"),
            ("Retry after 30s unless busy", "Retry after 1s unless busy"),
            ("Use npm for builds", "Use yarn for tests"),
            ("Use npm", "Use XML"),
            ("Timeout: 1", "Timeout: 1s"),
            ("10s", "20s"),
            ("Example", "Example"),
            ("", "Never save a draft"),
            ("Set " + "x" * 520 + ": 1s", "Set " + "x" * 520 + ": 2s"),
        ])


if __name__ == "__main__":
    unittest.main()
