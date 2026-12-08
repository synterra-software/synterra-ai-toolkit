"""Shared test setup: import path and an isolated working folder per test."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN / "scripts"))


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
