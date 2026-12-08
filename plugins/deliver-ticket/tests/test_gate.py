import copy
import unittest

import helpers
from dt import config, gate, state

PROJECT = config.load_project("taplo")


def repo_ready(sha, checks):
    return {
        "branch": "feature/TAPLO-1-x", "worktree": "/w", "base_sha": "base", "head_sha": sha,
        "pr": {"number": 5, "url": "https://pr/5"}, "reviewed": sha, "checks": {sha: {c: 0 for c in checks}},
    }


def ready_state():
    st = state.new("taplo", "TAPLO-1", "T", "u", "s", "me")
    st["stage"] = "ci"
    st["criteria"] = [{"id": "AC1", "text": "closes", "repos": ["taplo-desktop"]}]
    st["evidence"] = [{"criterion": "AC1", "repo": "taplo-desktop", "result": "PASS", "sha": "sha1", "check": "npm test"}]
    st["repos"] = {"taplo-desktop": repo_ready("sha1", PROJECT["repos"]["taplo-desktop"]["checks"])}
    return st


def ready_live():
    return {"taplo-desktop": {"pr_head": "sha1", "worktree_head": "sha1", "dirty": False, "ci": {"checks": "pass"}}}


class GateTest(unittest.TestCase):
    def test_gate_ready(self):
        self.assertEqual(gate.problems(ready_state(), PROJECT, ready_live()), [])

    def test_resolved_and_minor_findings_do_not_block(self):
        st = ready_state()
        st["findings"] = [
            {"id": "F1", "severity": "blocking", "text": "x", "resolved": True},
            {"id": "F2", "severity": "minor", "text": "x", "resolved": False},
        ]
        self.assertEqual(gate.problems(st, PROJECT, ready_live()), [])

    def test_gate_each_blocker(self):
        desktop = "taplo-desktop"
        for name, change, word in [
            ("no evidence", lambda s, l: s["evidence"].clear(), "AC1"),
            ("unverified", lambda s, l: s["evidence"][0].update(result="UNVERIFIED"), "AC1"),
            ("failed", lambda s, l: s["evidence"][0].update(result="FAIL"), "AC1"),
            ("old evidence", lambda s, l: s["evidence"][0].update(sha="old"), "AC1"),
            ("second repository of the criterion", lambda s, l: s["criteria"][0]["repos"].append("taplo-mobile"), "AC1"),
            ("only a model looked", lambda s, l: s["tests"].update(AC1={desktop: {"kind": "manual"}}), "AC1"),
            ("evidence of unknown repo", lambda s, l: s["evidence"][0].update(repo="other"), "AC1"),
            ("one proof of two is old", lambda s, l: s["evidence"].append(dict(s["evidence"][0], sha="old")), "AC1"),
            ("second criterion", lambda s, l: s["criteria"].append({"id": "AC2", "text": "y", "repos": ["taplo-desktop"]}), "AC2"),
            ("finding", lambda s, l: s["findings"].append({"id": "F1", "severity": "blocking", "text": "x", "resolved": False}), "F1"),
            ("no checks", lambda s, l: s["repos"][desktop]["checks"].clear(), "npm test"),
            ("failed check", lambda s, l: s["repos"][desktop]["checks"]["sha1"].update({"npm test": 1}), "npm test"),
            ("not reviewed", lambda s, l: s["repos"][desktop].update(reviewed="old"), "рев'ю"),
            ("no PR", lambda s, l: s["repos"][desktop].update(pr=None), "PR"),
            ("empty CI", lambda s, l: l[desktop].update(ci={}), "checks"),
            ("other CI only", lambda s, l: l[desktop].update(ci={"lint": "pass"}), "checks"),
            ("pending CI", lambda s, l: l[desktop].update(ci={"checks": "pending"}), "checks"),
            ("failed CI", lambda s, l: l[desktop].update(ci={"checks": "fail"}), "checks"),
            ("PR moved", lambda s, l: l[desktop].update(pr_head="other"), desktop),
            ("worktree moved", lambda s, l: l[desktop].update(worktree_head="other"), desktop),
            ("dirty", lambda s, l: l[desktop].update(dirty=True), desktop),
            ("no criteria", lambda s, l: s.update(criteria=[]), "критері"),
            ("no repos", lambda s, l: (s.update(repos={}), s.update(evidence=[]), s.update(criteria=[{"id": "A", "text": "b", "repos": []}])) and None, "репозитор"),
        ]:
            st, live = ready_state(), ready_live()
            change(st, live)
            found = gate.problems(st, PROJECT, live)
            if name != "no repos":
                self.assertEqual(len(found), 1, (name, found))
            self.assertTrue(any(word in f for f in found), (name, found))

    def test_person_proves_a_manual_criterion(self):
        st = ready_state()
        st["tests"] = {"AC1": {"taplo-desktop": {"kind": "manual"}}}
        st["evidence"][0]["by"] = "human"
        self.assertEqual(gate.problems(st, PROJECT, ready_live()), [])

    def test_verdict_outside_the_criterion_is_not_counted(self):
        st, live = ready_state(), ready_live()
        st["evidence"].append(dict(st["evidence"][0], repo="taplo-backend", result="UNVERIFIED"))
        self.assertEqual(gate.problems(st, PROJECT, live), [])

    def test_second_repo_blocks_first(self):
        st, live = ready_state(), ready_live()
        st["repos"]["taplo-backend"] = dict(
            repo_ready("sha2", PROJECT["repos"]["taplo-backend"]["checks"]), pr=None
        )
        live["taplo-backend"] = {"pr_head": None, "worktree_head": "sha2", "dirty": False, "ci": {}}
        found = gate.problems(st, PROJECT, live)
        self.assertTrue(found)
        self.assertTrue(all("taplo-backend" in f for f in found))

    def test_repo_missing_from_live_is_not_ready(self):
        self.assertTrue(gate.problems(ready_state(), PROJECT, {}))

    def test_gate_does_not_change_the_state(self):
        st = ready_state()
        before = copy.deepcopy(st)
        gate.problems(st, PROJECT, ready_live())
        self.assertEqual(st, before)


if __name__ == "__main__":
    unittest.main()
