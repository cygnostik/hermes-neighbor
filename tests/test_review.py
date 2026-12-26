"""On-demand review tests use temporary, isolated profile and project roots."""

from contextvars import ContextVar
from importlib import import_module
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from test_plugin import plugin


review = import_module(f"{plugin.__name__}.review")
OLD = "Restart Sheer service after config changes."
NEW = "Reload Sheer after configuration changes, and restart only after a binary upgrade."


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "profile"
        self.project = Path(temp.name) / "project"
        self.memory = self.home / "memories" / "MEMORY.md"
        self.memory.parent.mkdir(parents=True)
        self.project.mkdir()

    def scan(self):
        return review.review_existing(self.home, self.project, api=plugin)

    def test_rewording_located_without_exposing_or_writing_text(self):
        self.memory.write_text(f"{OLD}\n\u00a7\n{NEW}", encoding="utf8")
        before = self.memory.read_bytes()
        report = self.scan()
        self.assertIn("profile/memories/MEMORY.md:1", report)
        self.assertIn("profile/memories/MEMORY.md:3", report)
        self.assertNotIn("Sheer", report)
        self.assertEqual(self.memory.read_bytes(), before)
        self.assertEqual(list(self.memory.parent.iterdir()), [self.memory])

    def test_skip_exact_memory_copies_hermes_already_collapses(self):
        self.memory.write_text(f"{OLD}\n\u00a7\n{OLD}", encoding="utf8")
        self.assertIn("No likely repeats", self.scan())

    def test_denied_empty_file_is_not_counted_as_read(self):
        self.memory.touch()
        report = review.review_existing(
            self.home, api=plugin, read_blocked=lambda path: Path(path) == self.memory
        )
        self.assertIn("Checked 0 files", report)
        self.assertIn("Partial review", report)
        self.assertIn("Checked 1 file", self.scan())

    def test_hermes_read_policy_runs_in_callers_context_before_open(self):
        policy = ContextVar("blocked_path", default=None)
        self.memory.write_text(OLD, encoding="utf8")
        blocked = self.project / "AGENTS.md"
        blocked.write_text(NEW, encoding="utf8")
        policy.set(blocked)
        with mock.patch.object(os, "open", wraps=os.open) as opened:
            report = review.review_existing(
                self.home, self.project, api=plugin, read_blocked=lambda path: Path(path) == policy.get()
            )
        self.assertIn("Checked 1 file", report)
        self.assertIn("Partial review", report)
        self.assertNotIn("AGENTS.md", report)
        self.assertNotIn(blocked, [Path(call.args[0]) for call in opened.call_args_list])

    def test_revisions_beyond_entry_48(self):
        unrelated = [f"Host {i}" for i in range(48)]
        self.memory.write_text("\n\u00a7\n".join([*unrelated, OLD, NEW]), encoding="utf8")
        report = self.scan()
        self.assertIn("MEMORY.md:97", report)
        self.assertIn("MEMORY.md:99", report)

    def test_project_and_categorized_skill_with_unrelated_user_store(self):
        skill = self.home / "skills" / "ops" / "worker" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("# Config\n" + OLD, encoding="utf8")
        self.memory.with_name("USER.md").write_text("Use a warm writing style.", encoding="utf8")
        (self.project / "AGENTS.md").write_text(NEW, encoding="utf8")
        report = self.scan()
        self.assertIn("project/AGENTS.md:1", report)
        self.assertIn("profile/skills/ops/worker/SKILL.md:1-2", report)
        self.assertNotIn("USER.md", report)
        self.assertIn("No likely repeats", review.review_existing(self.home, api=plugin))

    def test_profile_instructions_and_user_preferences(self):
        self.memory.with_name("USER.md").write_text(OLD, encoding="utf8")
        (self.home / "SOUL.md").write_text(NEW, encoding="utf8")
        report = self.scan()
        self.assertIn("profile/memories/USER.md:1", report)
        self.assertIn("profile/SOUL.md:1", report)

    def test_conflicts_across_instructions_and_within_a_single_bootstrap(self):
        root = self.home / "SOUL.md"
        root.write_text("Always restart the worker after deployment.", encoding="utf8")
        (self.project / "AGENTS.md").write_text(
            "Never restart the worker after deployment.\n\n- Worker timeout: 30s\n- Worker timeout: 60s",
            encoding="utf8"
        )
        report = self.scan()
        self.assertIn("opposite instructions", report)
        self.assertIn("different values", report)
        self.assertIn("profile/SOUL.md:1", report)
        self.assertIn("project/AGENTS.md:3", report)
        self.assertIn("project/AGENTS.md:4", report)
        self.assertNotIn("Worker timeout", report)

    def test_conflict_without_shared_keywords_and_short_repeats(self):
        self.memory.write_text("Use YAML.\n\u00a7\nWrite files.", encoding="utf8")
        (self.project / "AGENTS.md").write_text("Use JSON.\n\nDo not write files.", encoding="utf8")
        report = self.scan()
        self.assertIn("different values", report)
        self.assertIn("opposite instructions", report)
        (self.project / "AGENTS.md").write_text("Use YAML.", encoding="utf8")
        self.assertIn("possible repeats", self.scan())

    def test_different_environment_headings_are_not_labeled_as_conflicts(self):
        (self.project / "AGENTS.md").write_text(
            "## Production\nWorker timeout: 30s\n## Staging\nWorker timeout: 60s", encoding="utf8")
        self.assertNotIn("Possible conflicts", self.scan())

    def test_disabled_review_excludes_bootstraps_but_retains_memory(self):
        self.memory.write_text(OLD + "\n\u00a7\n" + NEW, encoding="utf8")
        (self.home / "SOUL.md").write_text(OLD, encoding="utf8")
        (self.project / "AGENTS.md").write_text(NEW, encoding="utf8")
        cursor = self.project / ".cursor" / "rules"
        cursor.mkdir(parents=True)
        (cursor / "worker.mdc").write_text(NEW, encoding="utf8")
        with mock.patch.object(os, "open", wraps=os.open) as opened:
            report = review.review_existing(self.home, self.project, api=plugin, bootstrap=False)
        self.assertIn("MEMORY.md:3", report)
        self.assertEqual([Path(call.args[0]) for call in opened.call_args_list], [self.memory])

    def test_ignore_other_profiles_project_parents_and_ordinary_files(self):
        self.memory.write_text(OLD, encoding="utf8")
        (self.project.parent / "AGENTS.md").write_text(NEW, encoding="utf8")
        (self.project / "notes.md").write_text(NEW, encoding="utf8")
        sibling = self.home.parent / "other" / "memories" / "MEMORY.md"
        sibling.parent.mkdir(parents=True)
        sibling.write_text(NEW, encoding="utf8")
        self.assertIn("No likely repeats", self.scan())

    def test_project_documents_rotate_across_folders_and_show_only_locations(self):
        self.memory.write_text(OLD, encoding="utf8")
        for folder, name in (("docs", "install.md"), ("notes", "ops.txt"), ("runbooks", "handler.markdown")):
            directory = self.project / folder
            directory.mkdir()
            (directory / name).write_text("# Ops\n" + NEW, encoding="utf8")
        report = self.scan()
        for path in ("docs/install.md", "notes/ops.txt", "runbooks/handler.markdown"):
            self.assertIn(f"project/{path}:1-2", report)
        self.assertNotIn("Sheer", report)
        for i in range(70):
            (self.project / "docs" / f"other-{i}.md").write_text("Different topic.", encoding="utf8")
        report = self.scan()
        self.assertIn("project/notes/ops.txt:1-2", report)
        self.assertIn("project/runbooks/handler.markdown:1-2", report)
        self.assertIn("Partial review", report)

    def test_scan_only_immediate_visible_project_text_documents(self):
        self.memory.write_text(OLD, encoding="utf8")
        for path in (
            self.project / "docs" / "nested" / "private.md",
            self.project / "docs" / ".hidden.md",
            self.project / "notes" / "file.py",
            self.project / "archive" / "file.txt",
            self.home / "docs" / "unrelated.md",
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(NEW, encoding="utf8")
        self.assertIn("No likely repeats", self.scan())
        self.assertIn("No likely repeats", review.review_existing(self.home, self.home, api=plugin))
        self.assertIn("No likely repeats", review.review_existing(self.home, None, api=plugin))

    def test_large_project_retains_skill_budget_and_file_ceiling(self):
        self.memory.write_text(OLD, encoding="utf8")
        folder = self.project / "docs"
        folder.mkdir()
        for i in range(25):
            (folder / f"{i}.md").write_text("# Appendix\n" + "- Word\n" * 200, encoding="utf8")
        for i in range(30):
            skill = self.home / "skills" / f"skill-{i:02d}" / "SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(NEW if i == 7 else "Unrelated introduction.", encoding="utf8")
        with mock.patch.object(os, "open", wraps=os.open) as opened:
            report = self.scan()
        paths = [Path(call.args[0]) for call in opened.call_args_list]
        self.assertIn("profile/skills/skill-07/SKILL.md:1", report)
        self.assertGreaterEqual(sum(p.name == "SKILL.md" for p in paths), 8)
        self.assertTrue(any(p.parent == folder for p in paths))
        self.assertLessEqual(len(paths), plugin.MAX_HEADERS)
        self.assertIn("Partial review", report)

    def test_read_policy_blocks_document_folder_before_enumeration(self):
        self.memory.write_text(OLD, encoding="utf8")
        folder = self.project / "runbooks"
        folder.mkdir()
        (folder / "worker.md").write_text(NEW, encoding="utf8")
        with mock.patch.object(os, "scandir", wraps=os.scandir) as scanned:
            report = review.review_existing(
                self.home, self.project, api=plugin, read_blocked=lambda path: Path(path) == folder
            )
        self.assertNotIn(folder, [Path(call.args[0]) for call in scanned.call_args_list])
        self.assertIn("No likely repeats", report)
        self.assertIn("Partial review", report)

    def test_absent_optional_folders_do_not_make_a_review_partial(self):
        self.memory.write_text(OLD, encoding="utf8")
        self.assertNotIn("Partial review", self.scan())
        (self.project / "notes").write_text("An ordinary file.", encoding="utf8")
        (self.project / "docs").mkdir()
        self.assertNotIn("Partial review", self.scan())

    def test_unavailable_project_root_reports_only_the_profile_as_checked(self):
        self.memory.write_text(OLD, encoding="utf8")
        for workspace in (self.project / "missing", self.memory, "relative", "//remote/share", "bad\x00path"):
            with self.subTest(workspace=workspace):
                report = review.review_existing(self.home, workspace, api=plugin)
                self.assertIn("Checked 1 file in this profile.", report)
                self.assertIn("Partial review", report)
                self.assertIn("Project skipped", report)
                self.assertNotIn(str(workspace), report)
        for workspace in (None, ""):
            report = review.review_existing(self.home, workspace, api=plugin)
            self.assertNotIn("Partial review", report)
            self.assertNotIn("Project skipped", report)

    def test_denied_or_unreadable_root_skips_all_project_reads(self):
        self.memory.write_text(OLD, encoding="utf8")
        (self.project / "AGENTS.md").write_text(NEW, encoding="utf8")
        original = os.scandir

        def cannot_list(path):
            if Path(path) == self.project:
                raise PermissionError("unavailable")
            return original(path)

        for denied in (True, False):
            with self.subTest(denied=denied), mock.patch.object(os, "open", wraps=os.open) as opened, \
                    mock.patch.object(os, "scandir", side_effect=cannot_list) as listed:
                report = review.review_existing(
                    self.home, self.project, api=plugin, read_blocked=lambda path: denied and Path(path) == self.project
                )
                self.assertIn("Checked 1 file in this profile.", report)
                self.assertIn("Partial review", report)
                self.assertIn("Project skipped", report)
                self.assertEqual([Path(call.args[0]) for call in opened.call_args_list], [self.memory])
                if denied:
                    self.assertNotIn(self.project, [Path(call.args[0]) for call in listed.call_args_list])

    def test_linked_project_is_skipped_even_when_bootstrap_checks_are_off(self):
        self.memory.write_text(OLD, encoding="utf8")
        linked = self.project.parent / "alias"
        try:
            linked.symlink_to(self.project, target_is_directory=True)
        except OSError as error:
            if os.name == "nt" and error.winerror == 1314:
                self.skipTest("No symlink privilege")
            raise
        docs = self.project / "docs"
        docs.mkdir()
        (docs / "private.md").write_text(NEW, encoding="utf8")
        report = review.review_existing(self.home, linked, api=plugin, bootstrap=False)
        self.assertIn("Project skipped", report)
        self.assertIn("Partial review", report)
        self.assertNotIn("private.md", report)

    def test_unreadable_folder_does_not_hide_other_folders(self):
        self.memory.write_text(OLD, encoding="utf8")
        blocked = self.project / "docs"
        blocked.mkdir()
        (blocked / "unavailable.md").write_text(NEW, encoding="utf8")
        notes = self.project / "notes"
        notes.mkdir()
        (notes / "visible.md").write_text(NEW, encoding="utf8")
        for operation in ("lstat", "scandir"):
            original = getattr(os, operation)

            def unavailable(path, *args, **kwargs):
                if Path(path) == blocked:
                    raise PermissionError("unavailable")
                return original(path, *args, **kwargs)

            with self.subTest(operation=operation), mock.patch.object(os, operation, unavailable):
                report = self.scan()
                self.assertIn("Partial review", report)
                self.assertIn("Checked 2 files", report)
                self.assertIn("notes/visible.md", report)
                self.assertNotIn("unavailable.md", report)

    def test_failed_skill_and_cursor_rule_listings_are_partial(self):
        self.memory.write_text(OLD, encoding="utf8")
        for folder in (self.home / "skills", self.project / ".cursor" / "rules"):
            folder.mkdir(parents=True)
            with self.subTest(folder=folder):
                report = review.review_existing(
                    self.home, self.project, api=plugin, read_blocked=lambda path: Path(path) == folder
                )
                self.assertIn("Partial review", report)
                self.assertIn("Checked 1 file", report)

    def test_listing_budget_only_marks_skipped_entries_partial(self):
        self.memory.write_text(OLD, encoding="utf8")
        docs = self.project / "docs"
        docs.mkdir()
        with mock.patch.object(plugin, "MAX_ENTRIES", 1):
            (docs / "first.md").touch()
            self.assertNotIn("Partial review", self.scan())
            (docs / "second.md").touch()
            self.assertIn("Partial review", self.scan())

    def test_unreadable_skill_directory_entry_does_not_abort_review(self):
        self.memory.write_text(OLD, encoding="utf8")
        skills = self.home / "skills"
        unreadable = mock.Mock()
        unreadable.is_dir.side_effect = PermissionError
        with mock.patch.object(plugin._Probe, "children",
                               side_effect=lambda path: [unreadable] if Path(path) == skills else []):
            report = self.scan()
        self.assertIn("Partial review", report)
        self.assertIn("Checked 1 file", report)

    def test_skip_linked_instructions(self):
        self.memory.write_text(OLD, encoding="utf8")
        outside = self.home.parent / "outside.md"
        outside.write_text(NEW, encoding="utf8")
        try:
            (self.project / "AGENTS.md").symlink_to(outside)
        except OSError as error:
            if os.name == "nt" and error.winerror == 1314:
                self.skipTest("No symlink privilege")
            raise
        self.assertIn("No likely repeats", self.scan())

    def test_report_size_and_partial_coverage(self):
        self.memory.write_text("\n\u00a7\n".join(f"{OLD} Attempt {i}" for i in range(16)), encoding="utf8")
        (self.project / "AGENTS.md").write_text(NEW, encoding="utf8")
        with mock.patch.object(plugin, "MAX_HEADERS", 1):
            report = self.scan()
        self.assertEqual(report.count("\n- "), review._MAX_PAIRS)
        self.assertIn("Partial review", report)

    def test_stalled_disk_limits_wait_and_prevents_a_second_worker(self):
        released = threading.Event()
        with mock.patch.object(review, "_TIME_LIMIT", 0.05), mock.patch.object(
            review, "_scan", side_effect=lambda *_: released.wait(2)
        ):
            try:
                self.assertIn("timed out", self.scan())
                self.assertIn("already running", self.scan())
            finally:
                released.set()
                self.assertTrue(review._review_lock.acquire(timeout=2))
                review._review_lock.release()
