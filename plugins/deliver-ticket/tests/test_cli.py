import json
import os
import subprocess
import sys
import unittest

import helpers
from dt import config, state

SCRIPT = helpers.PLUGIN / "scripts" / "dt.py"


class CliTest(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["DELIVER_RUN"] = "TAPLO-1"

    def dt(self, *args, stdin=""):
        result = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args), input=stdin.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        self.assertEqual(result.stderr.decode(), "", result.stdout.decode())
        return result.returncode, json.loads(result.stdout.decode("utf-8"))

    def saved(self, **extra):
        st = state.new("taplo", "TAPLO-1", "Назва", "u", "s", "me")
        st.update(extra)
        state.save(st)
        return st

    def test_success_is_json(self):
        self.saved()
        code, out = self.dt("status", "TAPLO-1")
        self.assertEqual((code, out["ok"], out["title"]), (0, True, "Назва"))

    def test_refusal_is_code_two(self):
        code, out = self.dt("status", "TAPLO-1")
        self.assertEqual((code, out["ok"], out["next"]), (2, False, "start"))
        self.assertIn("TAPLO-1", out["error"])

    def test_bad_ticket(self):
        self.assertEqual(self.dt("status", "nonsense")[0], 2)

    def test_nothing_works_without_the_launcher(self):
        before = self.saved(stage="tests", session="s1")
        calls = [
            ("start", "TAPLO-1", "--session", "s"), ("block", "TAPLO-1", "--reason", "x"), ("publish", "TAPLO-1", "--bodies", "x"),
            ("ready", "TAPLO-1"), ("cancel", "TAPLO-1"), ("allow-more-fixes", "TAPLO-1"), ("preflight",),
        ]
        for value in (None, "", "TAPLO-2"):
            os.environ.pop("DELIVER_RUN")
            os.environ.update({} if value is None else {"DELIVER_RUN": value})
            for call in calls:
                if call == ("preflight",) and value:
                    continue
                code, out = self.dt(*call)
                self.assertEqual(code, 2, call)
                self.assertIn("deliver TAPLO-", out["error"])
            os.environ["DELIVER_RUN"] = ""
        self.assertEqual(state.load("taplo", "TAPLO-1"), before)

    def test_reading_works_without_the_launcher(self):
        self.saved()
        os.environ.pop("DELIVER_RUN")
        self.assertEqual(self.dt("status", "TAPLO-1")[0], 0)

    def test_input_file(self):
        self.saved(stage="tests", criteria=[{"id": "AC1", "text": "x", "repos": ["taplo-desktop"]}])
        path = self.home / "e.json"
        path.write_text(json.dumps([{"criterion": "AC1", "kind": "manual", "reason": "на око"}]))
        code, out = self.dt("evidence", "TAPLO-1", "--file", str(path))
        self.assertEqual((code, out["tests"]), (0, ["AC1"]))

    def test_bad_input_file(self):
        self.saved(stage="tests")
        path = self.home / "e.json"
        path.write_text("not json")
        for name in (str(path), str(self.home / "missing.json")):
            code, out = self.dt("evidence", "TAPLO-1", "--file", name)
            self.assertEqual(code, 2)
            self.assertIn(name, out["error"])

    def test_broken_state_is_explained(self):
        st = self.saved()
        (config.ticket_dir("taplo", st["ticket"]) / "state.json").write_text("")
        code, out = self.dt("status", "TAPLO-1")
        self.assertEqual(code, 2)
        self.assertIn("пошкоджено", out["error"])

    def test_second_command_waits_its_turn(self):
        self.saved()
        with state.lock("taplo", "TAPLO-1"):
            self.assertEqual(self.dt("block", "TAPLO-1", "--reason", "x")[0], 2)
            self.assertEqual(self.dt("status", "TAPLO-1")[0], 0)

    def test_unexpected_failure_hides_details(self):
        self.saved(stage="tests", criteria=None)
        path = self.home / "e.json"
        path.write_text("[]")
        code, out = self.dt("evidence", "TAPLO-1", "--file", str(path))
        self.assertEqual(code, 2)
        self.assertIn("TypeError", out["error"])


if __name__ == "__main__":
    unittest.main()
