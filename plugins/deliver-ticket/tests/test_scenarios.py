import json
import unittest
from pathlib import Path

import fakes
from fakes import BACKEND, DESKTOP, TICKET
from dt import config, jira as adf, state

BRANCH = "feature/TAPLO-1-close-button"


class HappyPathTest(fakes.World):
    def test_happy_path_one_repo(self):
        self.go("ci")
        self.assertTrue(self.ok("ci")["passed"])
        out = self.ok("ready")
        self.assertEqual((out["stage"], out["jira_synced"], out["discord_error"]), ("ready", True, None))
        self.assertEqual(self.transitions, ["21", "3"])
        review, plan = [adf.adf_to_text(c["body"]) for c in self.own_comments()]
        self.assertIn("Ready for review", review)
        self.assertIn("TC-01 | Відкрити вікно", plan)
        prs = self.github()["prs"]
        self.assertEqual([(p["title"], p["isDraft"], p["baseRefName"]) for p in prs], [("TAPLO-1: Close button", False, "main")])
        self.assertIn("✅ Verified", prs[0]["body"])
        self.assertEqual(self.remote_sha(DESKTOP, BRANCH), self.load()["repos"][DESKTOP]["head_sha"])
        self.assertEqual(len(self.messages), 2)
        self.assertIn("🎉", self.messages[1])
        self.assertIn("✅ CI", self.edits[-1])
        self.assertIsNone(self.hook("stop"))

    def test_happy_path_two_repos(self):
        repos = (BACKEND, DESKTOP)
        self.go("ci", repos)
        self.set_ci(DESKTOP, "FAILURE")
        self.assertFalse(self.ok("ci")["passed"])
        self.assertEqual(self.dt("ready")[0], 2)
        self.assertTrue(all(p["isDraft"] for p in self.github()["prs"]))
        self.set_ci(DESKTOP, "SUCCESS")
        self.assertTrue(self.ok("ci")["passed"])
        self.ok("ready")
        first, second = self.github()["prs"]
        self.assertFalse(first["isDraft"] or second["isDraft"])
        self.assertIn(second["url"], first["body"])
        self.assertIn(first["url"], second["body"])
        self.assertIn("Merge order: taplo-backend → taplo-desktop", first["body"])

    def test_preflight(self):
        code, out = self.process("preflight")
        self.assertEqual(code, 0)
        self.assertIn("taplo-specs", json.loads(out)["clones"])

    def test_fix_after_review(self):
        self.go("review")
        self.ok("fix", "--to", "code", "--reason", "bug")
        for current, following in (("code", "verify"), ("verify", "review"), ("review", "draft_pr"), ("draft_pr", "ci")):
            self.work(current, (DESKTOP,))
            self.ok("advance", "--to", following)
        self.ok("ready")
        self.assertIn("виправлень: 1 з 3", self.edits[-1])


class StopTest(fakes.World):
    def test_question_then_answer(self):
        self.go("tests")
        self.assertEqual(self.hook("stop")["decision"], "block")
        question = self.file("question.txt", "Which colour?")
        self.ok("clarify", "--kind", "question", "--file", question)
        self.assertIsNone(self.hook("stop"))
        self.assertIn("❓", self.messages[-1])
        out = self.ok("start", "--session", "s2")
        self.assertEqual((out["stage"], out["answers"]), ("needs_clarification", []))
        comment = self.person_comments("Red")
        self.assertEqual(self.ok("start", "--session", "s3")["answers"][0]["text"], "Red")
        self.ok("resolve", "--file", self.file("answer.json", {"source": "jira", "comment_ids": [comment], "answer": "Red"}))
        self.assertEqual(self.load()["stage"], "tests")
        self.assertEqual(self.hook("stop", session_id="s3")["decision"], "block")
        self.assertIsNone(self.hook("stop", session_id="s1"))

    def test_four_failures_block(self):
        self.go("verify")
        for _ in range(4):
            self.ok("fix", "--to", "code", "--reason", "still wrong")
        self.assertEqual(self.load()["stage"], "blocked")
        self.assertIn("🛑", self.messages[-1])
        self.assertIsNone(self.hook("stop"))
        code, out = self.dt("start", "--session", "s2")
        self.assertEqual(code, 2)
        self.assertIn("--allow-more-fixes", out["error"])

    def test_push_to_main_is_impossible(self):
        self.go("draft_pr")
        main = self.remote_sha(DESKTOP, "main")
        for command in ("git push origin main", "git push --force origin HEAD:main", "gh pr merge 1"):
            answer = self.hook("pretool", tool_name="Bash", tool_input={"command": command})
            self.assertEqual(answer["hookSpecificOutput"]["permissionDecision"], "deny")
        st = self.load()
        st["repos"][DESKTOP]["branch"] = "main"
        state.save(st)
        self.publish(run=lambda *args: self.assertEqual(self.dt(*args)[0], 2))
        self.assertEqual(self.remote_sha(DESKTOP, "main"), main)

    def test_discord_down_does_not_stop(self):
        self.go("ci")
        self.discord_status = 500
        out = self.ok("ready")
        self.assertEqual(out["stage"], "ready")
        self.assertIn("500", out["discord_error"])

    def test_person_pushed_to_the_ticket_branch(self):
        self.go("ci")
        seed = self.fake / "seed" / DESKTOP
        self.git(seed, "fetch", "-q")
        self.git(seed, "checkout", "-q", BRANCH)
        (seed / "src" / "a.ts").write_text("person\n")
        self.git(seed, "commit", "-qam", "person")
        self.git(seed, "push", "-q", "origin", BRANCH)
        person = self.remote_sha(DESKTOP, BRANCH)
        code, out = self.dt("ready")
        self.assertEqual(code, 2)
        self.assertIn("інший коміт", out["error"])
        self.ok("fix", "--to", "code", "--reason", "x")
        for current, following in (("code", "verify"), ("verify", "review"), ("review", "draft_pr")):
            self.work(current, (DESKTOP,))
            self.ok("advance", "--to", following)
        self.publish(run=lambda *args: self.assertEqual(self.dt(*args)[0], 2))
        self.assertEqual(self.remote_sha(DESKTOP, BRANCH), person)

    def test_role_outside_its_limits(self):
        self.go("code")
        worktree = Path(self.ok("role-begin", "--role", "implementer", "--repo", DESKTOP)["worktree"])
        (worktree / "src" / "a.test.ts").write_text("weaker\n")
        code, out = self.dt("role-end", "--role", "implementer", "--repo", DESKTOP)
        self.assertEqual(code, 2)
        self.assertIn("src/a.test.ts", out["error"])
        self.git(worktree, "checkout", "--", "src/a.test.ts")
        self.ok("role-end", "--role", "implementer", "--repo", DESKTOP)

    def test_red_main_blocks_until_it_is_fixed(self):
        seed = self.fake / "seed" / DESKTOP
        (seed / "check.sh").write_text("exit 1\n")
        self.git(seed, "commit", "-qam", "red")
        self.git(seed, "push", "-q", "origin", "main")
        with self.assertRaises(AssertionError):
            self.go("tests")
        self.assertEqual(self.load()["stage"], "blocked")
        (seed / "check.sh").write_text("exit 0\n")
        self.git(seed, "commit", "-qam", "green")
        self.git(seed, "push", "-q", "origin", "main")
        self.go("tests")
        self.assertEqual(self.load()["repos"][DESKTOP]["base_sha"], self.remote_sha(DESKTOP, "main"))


class RecoveryTest(fakes.World):
    """Ordinary events between runs must not end in a state nobody can leave."""

    def again(self):
        out = self.ok("start", "--session", "s2")
        self.ok("plan", "--file", str(config.ticket_dir("taplo", TICKET) / "plan.json"))
        return out["stage"]

    def in_pull_request(self):
        self.assertEqual(self.remote_sha(DESKTOP, BRANCH), self.load()["repos"][DESKTOP]["head_sha"])
        self.assertEqual(len(self.github()["prs"]), 1)
        self.assertFalse(self.github()["prs"][0]["isDraft"])

    def test_person_pushed_between_runs(self):
        self.go("ci")
        self.person_pushes(DESKTOP, BRANCH, "src/person.ts")
        self.assertEqual(self.again(), "code")
        self.finish("code")
        self.in_pull_request()

    def test_person_pushed_during_the_run(self):
        self.go("ci")
        self.person_pushes(DESKTOP, BRANCH, "src/person.ts")
        self.assertIn("інший коміт", self.dt("ready")[1]["error"])
        self.assertEqual(self.ok("sync")["changed"], [DESKTOP])
        self.finish("code")
        self.in_pull_request()

    def test_main_moved(self):
        self.go("ci")
        main = self.person_pushes(DESKTOP, "main", "src/other.ts")
        self.assertEqual(self.ok("sync")["changed"], [DESKTOP])
        self.assertEqual(self.load()["repos"][DESKTOP]["base_sha"], main)
        self.finish("code")
        self.in_pull_request()
        self.assertEqual(self.remote_sha(DESKTOP, "main"), main)

    def test_main_conflicts(self):
        self.go("ci")
        self.person_pushes(DESKTOP, "main", "src/a.ts")
        code, out = self.dt("sync")
        self.assertEqual(code, 2)
        self.assertIn("src/a.ts", out["error"])
        self.assertEqual(self.load()["stage"], "blocked")
        worktree = Path(self.load()["repos"][DESKTOP]["worktree"])
        import subprocess
        self.assertNotEqual(subprocess.call(["git", "merge", "-q", "origin/main"], cwd=str(worktree), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), 0)
        (worktree / "src" / "a.ts").write_text("both\n")
        self.git(worktree, "commit", "-qam", "resolved")
        self.assertEqual(self.again(), "code")
        self.finish("code")
        self.in_pull_request()

    def test_worktree_was_deleted(self):
        import shutil
        for stage in ("code", "verify"):
            with self.subTest(stage):
                if stage == "code":
                    self.go(stage)
                shutil.rmtree(str(config.ticket_dir("taplo", TICKET) / "worktrees"))
                self.assertEqual(self.again(), stage)
                self.work(stage, (DESKTOP,))
                self.ok("advance", "--to", state.STAGES[state.STAGES.index(stage) + 1])
        self.finish("review")
        self.in_pull_request()

    def test_commits_belong_to_another_account(self):
        self.go("ci")
        world = self.github()
        world["authors"][BRANCH] = "my-other-account"
        (self.fake / "github.json").write_text(json.dumps(world))
        self.assertEqual(self.ok("start", "--session", "s2")["stage"], "ci")


class KillTest(fakes.World):
    """The process dies right after an outside action; the second run must not repeat it."""

    def restart(self):
        self.ok("start", "--session", "s2")

    def test_after_start_transition(self):
        self.kill_after("transition")
        self.killed("start", "--session", "s1")
        self.restart()
        self.assertEqual(self.transitions, ["21"])

    def test_after_question(self):
        self.go("tests")
        args = ("clarify", "--kind", "question", "--file", self.file("q.txt", "Which colour?"))
        self.kill_after("comment")
        self.killed(*args)
        self.restart()
        self.ok(*args)
        self.assertEqual(len(self.own_comments()), 1)
        self.assertEqual(self.load()["stage"], "needs_clarification")

    def test_after_push(self):
        self.go("draft_pr")
        self.kill_after("push")
        self.publish(run=self.killed)
        self.restart()
        self.publish()
        self.assertEqual(len(self.github()["prs"]), 1)
        self.assertEqual(self.remote_sha(DESKTOP, BRANCH), self.load()["repos"][DESKTOP]["head_sha"])

    def test_after_pr_create(self):
        repos = (BACKEND, DESKTOP)
        self.go("draft_pr", repos)
        self.kill_after("pr create")
        self.publish(repos, run=self.killed)
        self.assertEqual(len(self.github()["prs"]), 1)
        self.restart()
        self.publish(repos)
        self.assertEqual(len(self.github()["prs"]), 2)

    def test_after_pr_ready(self):
        repos = (BACKEND, DESKTOP)
        self.go("ci", repos)
        self.kill_after("pr ready")
        self.killed("ready")
        self.restart()
        self.ok("ready")
        self.assertEqual(self.github()["readied"], [["1", True], ["2", True]])
        self.assertEqual(self.transitions, ["21", "3"])

    def test_after_final_transition(self):
        self.go("ci")
        self.kill_after("transition")
        self.killed("ready")
        self.restart()
        self.ok("ready")
        self.assertEqual(self.transitions, ["21", "3"])
        self.assertEqual(len(self.own_comments()), 2)
        self.assertEqual(len([m for m in self.messages if "🎉" in m]), 1)

    def test_after_final_comment(self):
        self.go("ci")
        self.kill_after("comment")
        self.killed("ready")
        self.restart()
        self.ok("ready")
        self.assertEqual(len(self.own_comments()), 2)
        self.assertTrue(self.load()["jira_synced"])


if __name__ == "__main__":
    unittest.main()
