"""Run with Hermes' Python: python -B -m unittest discover -s tests -p test_manifest.py"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HERMES = importlib.util.find_spec("hermes_cli")


class ManifestTests(unittest.TestCase):
    @unittest.skipUnless(HERMES, "requires Hermes' Python environment")
    def test_discovery_validation_and_settings(self):
        # Start fresh: Hermes binds its profile and plugin manager at import time.
        with tempfile.TemporaryDirectory(prefix=".fixture-", dir=ROOT / "tests") as tmp:
            home = Path(tmp) / "profile"
            plugin = home / "plugins" / "neighbor"
            plugin.mkdir(parents=True)
            (home / "config.yaml").write_text(
                "plugins:\n  enabled: [neighbor]\nmemory:\n  write_approval: true\n", encoding="utf-8"
            )
            (home / "memories").mkdir()
            (home / "memories" / "MEMORY.md").write_text("Sheer reload timeout: 10s", encoding="utf-8")
            for source in [ROOT / "plugin.yaml", *ROOT.glob("*.py")]:
                shutil.copyfile(source, plugin / source.name)
            shutil.copytree(ROOT / "skills", plugin / "skills")
            bundled = Path(tmp) / "empty"
            bundled.mkdir()
            result = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--probe"],
                cwd=tmp, capture_output=True, text=True, timeout=60,
                env={"HOME": tmp, "TMPDIR": tmp, "PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1",
                     "PYTHONPATH": str(Path(HERMES.origin).parents[1]), "HERMES_HOME": str(home),
                     "HERMES_BUNDLED_PLUGINS": str(bundled), "HERMES_ENABLE_PROJECT_PLUGINS": "0"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("unknown manifest field", result.stdout + result.stderr)


def probe():
    # Never import the host or save settings from a standalone --probe invocation.
    fixture = Path.cwd()
    home = fixture / "profile"
    if (fixture.parent != ROOT / "tests" or not fixture.name.startswith(".fixture-")
            or os.environ.get("HERMES_HOME") != str(home) or not __debug__):
        raise RuntimeError("Run the unittest, not --probe directly")

    from hermes_constants import get_hermes_home
    from hermes_cli import plugins
    from hermes_cli.middleware import apply_tool_request_middleware
    from hermes_cli.plugin_validate import validate_plugin_dir
    from hermes_cli.plugins_manifest import parse_manifest_file, validate_config_schema
    from hermes_cli.plugins_settings import plugin_settings_fields, save_plugin_settings
    import hermes_yaml

    assert get_hermes_home().resolve() == home
    plugin = home / "plugins" / "neighbor"
    path = plugin / "plugin.yaml"
    data = hermes_yaml.safe_load(path.read_text(encoding="utf-8"))
    manifest = parse_manifest_file(path, plugin, "user", "")
    assert manifest.key == manifest.name == "neighbor" and manifest.api_version == 1
    assert manifest.requires_hermes == ">=0.23.2"
    assert data["provides_middleware"] == ["tool_request"]
    assert manifest.config_schema == data["config_schema"]
    assert validate_config_schema("neighbor", manifest.config_schema, {"automatic": "yes"})
    fields = plugin_settings_fields("neighbor", plugin)
    for field in fields:
        spec = manifest.config_schema[field["key"]]
        assert field["description"] == spec["description"] and field.get("choices") == spec.get("choices")
    assert {f["key"]: f["value"] for f in fields} == {
        "posture": "nudge", "automatic": False, "bootstrap": True, "semantic_review": "off", "workspace": "",
    }
    report = validate_plugin_dir(plugin)
    assert report.ok and not report.warnings, (report.failures, report.warnings)
    assert any(name == "declared middleware" for name, _, _ in report.checks)

    manager = plugins.get_plugin_manager()
    manager.discover_and_load()
    assert manager.has_middleware("tool_request")
    assert manager.list_plugin_skills("neighbor") == ["rule-review"]
    assert "/neighbor review" in plugins.get_plugin_command_handler("neighbor")(platform="cli")
    args = {"target": "memory", "operations": [{"action": "add", "content": "Sheer reload timeout: 30s"}]}
    turn = {"session_id": "local", "user_message": "Set the Sheer reload timeout to 30s."}
    manager.invoke_hook("pre_llm_call", **turn)
    assert not apply_tool_request_middleware("memory", args, session_id="local").changed
    save_plugin_settings("neighbor", plugin, {"automatic": True})
    manager.discover_and_load(force=True)
    manager.invoke_hook("pre_llm_call", **turn)
    result = apply_tool_request_middleware("memory", args, session_id="local")
    assert result.changed and result.trace[0]["source"] == "neighbor"
    assert result.payload["operations"] == [
        {"action": "patch", "old_text": "Sheer reload timeout: 10s", "content": "Sheer reload timeout: 30s"},
    ]
    # Dispatch the actual middleware output. Without an interactive approver,
    # Hermes must hold the patch for /memory pending and honor rejection.
    from approval import write_approval
    from hermes_cli.write_approval_commands import handle_pending_subcommand
    from tools.memory_tool import load_on_disk_store
    from tools.registry import registry
    from tools.terminal_tool import set_approval_callback

    memory = home / "memories" / "MEMORY.md"
    original = memory.read_bytes()
    store = load_on_disk_store()
    decision = json.loads(registry.dispatch("memory", result.payload, store=store))
    assert decision.get("staged") is True, decision
    pending_id = decision["pending_id"]
    pending = write_approval.get_pending("memory", pending_id)["payload"]
    assert pending["action"] == "batch" and pending["target"] == "memory"
    assert pending["operations"] == [{**result.payload["operations"][0], "matched_entry": original.decode()}]
    assert memory.read_bytes() == original and store.memory_entries == [original.decode()]
    handle_pending_subcommand("memory", ["reject", pending_id], memory_store=store)
    assert write_approval.pending_count("memory") == 0
    assert memory.read_bytes() == original

    set_approval_callback(lambda *args, **kwargs: "deny")
    try:
        denied = json.loads(registry.dispatch("memory", result.payload, store=store))
    finally:
        set_approval_callback(None)
    assert denied["success"] is False and "denied" in denied["error"].lower(), denied
    assert write_approval.pending_count("memory") == 0
    assert memory.read_bytes() == original and store.memory_entries == [original.decode()]

    # Settings can change before the gateway unloads the old registration.
    save_plugin_settings("neighbor", plugin, {"automatic": False})
    assert not apply_tool_request_middleware("memory", args, session_id="local").changed
    save_plugin_settings("neighbor", plugin, {"automatic": True})
    assert apply_tool_request_middleware("memory", args, session_id="local").changed
    manager.invoke_hook("on_session_finalize", session_id="local")
    assert not apply_tool_request_middleware("memory", args, session_id="local").changed
    assert (home / "memories" / "MEMORY.md").read_text(encoding="utf-8") == "Sheer reload timeout: 10s"


if __name__ == "__main__":
    if sys.argv[1:] == ["--probe"]:
        probe()
    else:
        unittest.main()
