import contextlib
import fcntl
import io
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers
from dt import config, launch, state

T = "TAPLO-100"
FAKE_CLAUDE = """#!/bin/sh
case "$1 $2" in
"auth status") cat "$FAKE/auth.json"; exit 0;;
esac
[ "$1" = "--version" ] && { cat "$FAKE/version"; exit 0; }
{ pwd; for a in "$@"; do echo "$a"; done; env; } > "$FAKE/run.txt"
exit 7
"""


class RulesTest(unittest.TestCase):
    def test_model(self):
        c = launch.choose_model
        self.assertEqual(c("max", (2, 1, 321), False, False), "fable")
        self.assertEqual(c("ultra", (2, 1, 330), False, False), "fable")
        self.assertEqual(c("Max", (2, 2, 0), False, False), "fable")
        self.assertEqual(c("pro", (2, 1, 330), False, False), "opus")
        self.assertEqual(c("team", (2, 1, 330), False, False), "opus")
        self.assertEqual(c("team", (2, 1, 330), False, True), "fable")
        self.assertEqual(c("pro", (2, 1, 330), False, True), "opus")
        self.assertEqual(c(None, (2, 1, 330), False, False), "opus")
        self.assertEqual(c(None, (2, 1, 330), False, True), "opus")
        self.assertEqual(c("max", (2, 1, 320), False, False), "opus")
        self.assertEqual(c("max", None, False, False), "opus")
        self.assertEqual(c("max", (2, 1, 330), True, False), "opus")

    def test_only_subscription_login(self):
        good = {"loggedIn": True, "authMethod": "claude.ai"}
        self.assertEqual(launch.billing_problems(good, {}), [])
        for auth in ({"loggedIn": False, "authMethod": "none"}, {"loggedIn": True, "authMethod": "api_key"}, {}):
            self.assertEqual(len(launch.billing_problems(auth, {})), 1)
        self.assertEqual(len(launch.billing_problems(good, {"apiKeyHelper": "x"})), 1)
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"):
            self.assertEqual(len(launch.billing_problems(good, {"env": {name: "x"}})), 1)
        self.assertEqual(launch.billing_problems(good, {"env": {"OTHER": "x"}}), [])

    def test_clean_env(self):
        env = launch.clean_env({
            "PATH": "/x", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "k", "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_CODE_USE_VERTEX": "1", "CLAUDE_CODE_USE_FOUNDRY": "1", "ANTHROPIC_BASE_URL": "u",
            "CLAUDE_CODE_SUBAGENT_MODEL": "haiku", "CLAUDE_CODE_EFFORT_LEVEL": "low",
        })
        self.assertEqual(env, {"PATH": "/x", "CLAUDE_CODE_DISABLE_FAST_MODE": "1"})

    def test_command(self):
        self.assertEqual(launch.command("fable", T), [
            "caffeinate", "-i", "claude", "--model", "fable", "--fallback-model", "opus",
            "--permission-mode", "auto", "/deliver-ticket TAPLO-100",
        ])
        self.assertEqual(launch.command("opus", T), [
            "caffeinate", "-i", "claude", "--model", "opus", "--permission-mode", "auto", "/deliver-ticket TAPLO-100",
        ])
        self.assertEqual(launch.command("opus", T, "/plugin")[7:], ["--plugin-dir", "/plugin", "/deliver-ticket TAPLO-100"])


class LaunchTestCase(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        self.fake = self.home / "fake"
        self.fake.mkdir()
        (self.fake / "claude").write_text(FAKE_CLAUDE)
        (self.fake / "claude").chmod(0o755)
        (self.fake / "caffeinate").write_text('#!/bin/sh\nshift\nexec "$@"\n')
        (self.fake / "caffeinate").chmod(0o755)
        self.auth(loggedIn=True, authMethod="claude.ai", subscriptionType="max")
        (self.fake / "version").write_text("2.1.330 (Claude Code)\n")
        os.environ.update(PATH="{}:/usr/bin:/bin".format(self.fake), FAKE=str(self.fake), CLAUDE_CONFIG_DIR=str(self.home / "claude"), ANTHROPIC_API_KEY="k")
        os.environ["HOME"] = str(self.home / "user")
        (self.home / "user").mkdir()
        helpers.install_skills()
        os.environ.pop("CLAUDECODE", None)
        self.terminal = True
        patch = mock.patch.object(launch, "_at_terminal", lambda: self.terminal)
        patch.start()
        self.addCleanup(patch.stop)

    def auth(self, **fields):
        (self.fake / "auth.json").write_text(json.dumps(fields))

    def deliver(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = launch.main(list(args))
        self.out = out.getvalue()
        return code

    def ran(self):
        path = self.fake / "run.txt"
        return path.read_text().splitlines() if path.exists() else None


class LaunchTest(LaunchTestCase):
    def test_run(self):
        self.assertEqual(self.deliver(T), 7)
        lines = self.ran()
        self.assertEqual(os.path.realpath(lines[0]), str(self.home / "taplo"))
        self.assertEqual(lines[1:3], ["--model", "fable"])
        self.assertIn("/deliver-ticket " + T, lines)
        for expected in ("DELIVER_RUN=" + T, "DELIVER_MODEL=fable", "CLAUDE_CODE_DISABLE_FAST_MODE=1"):
            self.assertIn(expected, lines)
        self.assertFalse([line for line in lines if line.startswith("ANTHROPIC_")])

    def test_plugin_that_is_not_installed_is_given_directly(self):
        self.deliver(T)
        self.assertIn("--plugin-dir", self.ran())
        helpers.install_skills(**{"deliver-ticket@m": [{"installPath": "/x"}]})
        self.deliver(T)
        self.assertNotIn("--plugin-dir", self.ran())

    def test_only_a_person_at_a_terminal(self):
        self.terminal = False
        self.assertEqual(self.deliver(T), 2)
        self.assertIn("deliver " + T, self.out)
        self.terminal = True
        os.environ["CLAUDECODE"] = "1"
        self.assertEqual(self.deliver(T, "--allow-more-fixes"), 2)
        self.assertIsNone(self.ran())
        self.assertFalse((self.home / "taplo").exists())

    def test_a_program_is_not_a_person(self):
        command = [sys.executable, str(helpers.PLUGIN / "scripts" / "deliver"), T]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((result.returncode, result.stderr.decode()), (2, ""))
        self.assertIsNone(self.ran())

    def test_missing_skills_are_refused(self):
        (self.home / "claude" / "plugins" / "installed_plugins.json").unlink()
        self.assertEqual(self.deliver(T), 2)
        self.assertIn("qa-test-plan", self.out)
        self.assertIn("claude plugin install synterra-dev@synterra-marketplace", self.out)
        self.assertIsNone(self.ran())

    def test_pro_runs_on_opus(self):
        self.auth(loggedIn=True, authMethod="claude.ai", subscriptionType="pro")
        self.deliver(T)
        self.assertEqual(self.ran()[1:3], ["--model", "opus"])
        self.assertIn("Opus", self.out)

    def test_plan_from_personal_config(self):
        self.auth(loggedIn=True, authMethod="claude.ai")
        self.deliver(T)
        self.assertEqual(self.ran()[1:3], ["--model", "opus"])
        (self.home / "config.json").write_text('{"plan": "max"}')
        self.deliver(T)
        self.assertEqual(self.ran()[1:3], ["--model", "fable"])

    def test_fable_limit_lasts_a_day(self):
        for age, model in ((3600, "opus"), (25 * 3600, "fable")):
            (self.home / "fable-limit.json").write_text(json.dumps({"at": time.time() - age}))
            self.deliver(T)
            self.assertEqual(self.ran()[1:3], ["--model", model])

    def test_old_claude_asks_to_update(self):
        (self.fake / "version").write_text("2.1.292 (Claude Code)\n")
        self.deliver(T)
        self.assertEqual(self.ran()[1:3], ["--model", "opus"])
        self.assertIn("claude update", self.out)

    def test_wrong_login_is_refused(self):
        for auth in ({"loggedIn": False, "authMethod": "none"}, {"loggedIn": True, "authMethod": "api_key"}):
            self.auth(**auth)
            self.assertEqual(self.deliver(T), 2)
            self.assertIn("/login", self.out)
        self.assertIsNone(self.ran())

    def test_paid_settings_are_refused(self):
        (self.home / "claude" / "settings.json").write_text('{"apiKeyHelper": "x"}')
        self.assertEqual(self.deliver(T), 2)
        self.assertIsNone(self.ran())

    def test_unreadable_settings_are_refused(self):
        (self.home / "claude" / "settings.json").write_text("{")
        self.assertEqual(self.deliver(T), 2)

    def test_claude_is_missing(self):
        (self.fake / "claude").unlink()
        self.assertEqual(self.deliver(T), 2)

    def test_second_run_of_same_ticket_refused(self):
        folder = config.ticket_dir("taplo", T)
        folder.mkdir(parents=True)
        with open(str(folder / ".lock"), "w") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            self.assertEqual(self.deliver(T), 2)
        self.assertIsNone(self.ran())
        self.assertEqual(self.deliver(T), 7)

    def test_bad_key_refused(self):
        for key in ("taplo100", "TAPLO-1; rm", "OTHER-1", "--nonsense", ""):
            self.assertEqual(self.deliver(key), 2)
        self.assertEqual(self.deliver(), 2)
        self.assertIsNone(self.ran())

    def test_allow_more_fixes(self):
        st = state.new("taplo", T, "T", "u", "s", "me")
        st.update(stage="blocked", previous_stage="code", blocked={"kind": "fix_limit", "reason": "x"})
        state.save(st)
        self.assertEqual(self.deliver(T, "--allow-more-fixes"), 7)
        self.assertEqual(state.load("taplo", T)["fix_allowance"], 6)
        self.assertEqual(self.deliver(T, "--allow-more-fixes"), 2)


class ToolsTest(LaunchTestCase):
    def test_install_and_run_through_the_wrapper(self):
        self.assertEqual(self.deliver("--install"), 0)
        wrapper = self.home / "user" / ".local" / "bin" / "deliver"
        result = subprocess.run([sys.executable, str(wrapper), "nonsense"], stdout=subprocess.PIPE)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(os.access(str(wrapper), os.X_OK))
        self.assertEqual(self.deliver("--install"), 0)

    def test_wrapper_follows_plugin_updates(self):
        self.deliver("--install")
        newer = self.home / "newer" / "scripts"
        newer.mkdir(parents=True)
        (newer / "deliver").write_text("print('newer version')")
        helpers.install_skills(**{"deliver-ticket@m": [{"installPath": str(newer.parent)}]})
        result = subprocess.run([sys.executable, str(self.home / "user" / ".local" / "bin" / "deliver")], stdout=subprocess.PIPE)
        self.assertEqual(result.stdout.decode().strip(), "newer version")

    def test_install_keeps_a_foreign_program(self):
        folder = self.home / "user" / ".local" / "bin"
        folder.mkdir(parents=True)
        (folder / "deliver").write_text("something else")
        self.assertEqual(self.deliver("--install"), 2)
        self.assertEqual((folder / "deliver").read_text(), "something else")

    def test_test_discord(self):
        sent = []

        def send(method, url, body):
            sent.append((method, body["content"]))
            return 200, {"id": "1"}, {}

        self.assertIsNone(launch.test_discord(send))
        self.assertEqual(sent[0][0], "POST")
        self.assertIn("deliver-ticket", sent[0][1])

    def test_test_discord_failure_hides_the_address(self):
        self.assertEqual(self.deliver("--test-discord"), 2)
        self.assertNotIn("/hook", self.out)
        self.assertIn("Discord", self.out)


if __name__ == "__main__":
    unittest.main()
