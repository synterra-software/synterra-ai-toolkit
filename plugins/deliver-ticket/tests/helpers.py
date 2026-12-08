"""Shared test setup: import path and an isolated working folder per test."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN / "scripts"))
# What taplo.json and the orchestrator need from synterra-dev.
SKILLS = frozenset({
    "software-engineering", "backend-engineering", "nestjs-engineering", "supabase-engineering", "frontend-engineering",
    "react-engineering", "electron-engineering", "pr-description", "pr-review", "qa-test-plan",
})


def install_skills(names=SKILLS, scope="user", **others):
    """Installs synterra-dev (and other plugins by name) into the test's Claude folder."""
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "plugins"
    root = folder / "cache" / "synterra-dev"
    for name in names:
        (root / "skills" / name).mkdir(parents=True, exist_ok=True)
        (root / "skills" / name / "SKILL.md").write_text("x")
    installed = dict({"synterra-dev@m": [{"scope": scope, "installPath": str(root)}]}, **others)
    (folder / "installed_plugins.json").write_text(json.dumps({"plugins": installed}))


class HomeTestCase(unittest.TestCase):
    """Points DELIVER_HOME at a temporary folder and restores the environment."""

    def setUp(self):
        self._env = dict(os.environ)
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        os.environ["DELIVER_HOME"] = str(self.home)
        # Nothing may reach the real Keychain or network: port 9 on this computer answers nobody.
        os.environ.update(DISCORD_WEBHOOK_URL="http://127.0.0.1:9/hook", JIRA_EMAIL="test", JIRA_API_TOKEN="test")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self._tmp.cleanup()
