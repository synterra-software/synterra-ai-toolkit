import json
import unittest
from unittest import mock

import helpers
from dt import github, proc

ORG, REPO, BRANCH = "synterra-software", "taplo-desktop", "feature/TAPLO-1-x"


def raw_pr(number=5, author="me", **extra):
    return dict({
        "number": number, "url": "https://github.com/o/r/pull/%d" % number, "headRefOid": "sha1", "isDraft": True,
        "author": {"login": author}, "state": "OPEN", "headRefName": BRANCH, "title": "TAPLO-1: x",
    }, **extra)


class GithubTestCase(unittest.TestCase):
    """Answers gh calls by the first rule whose words all appear in the command."""

    def setUp(self):
        self.calls = []
        self.rules = []
        patcher = mock.patch.object(proc, "run", self.run_gh)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_gh(self, args, **kwargs):
        line = " ".join(args)
        self.calls.append(line)
        for rule in self.rules:
            words, answers = rule
            if all(w in line for w in words.split()):
                answer = answers.pop(0) if len(answers) > 1 else answers[0]
                if isinstance(answer, proc.Result):
                    return answer
                return proc.Result(0, answer if isinstance(answer, str) else json.dumps(answer), "")
        raise AssertionError("unexpected: " + line)

    def on(self, words, *answers):
        self.rules.append((words, list(answers)))

    def count(self, words):
        return sum(all(w in c for w in words.split()) for c in self.calls)


FAILED = proc.Result(1, "", "network")


class PullRequestTest(GithubTestCase):
    def ensure(self):
        return github.ensure_draft(ORG, REPO, BRANCH, "main", "TAPLO-1: x", "/tmp/body.md")

    def test_login(self):
        self.on("gh api user", "octocat\n")
        self.assertEqual(github.login(), "octocat")

    def test_not_logged_in(self):
        self.on("gh api user", FAILED)
        with self.assertRaises(github.GithubError):
            github.login()

    def test_existing_pr_is_reused(self):
        self.on("pr list", [raw_pr()])
        self.assertEqual(self.ensure(), {
            "number": 5, "url": "https://github.com/o/r/pull/5", "head": "sha1", "draft": True, "author": "me",
        })
        self.assertEqual(self.count("pr create"), 0)

    def test_new_pr_is_a_draft(self):
        self.on("pr list", [])
        self.on("pr create", "https://github.com/o/r/pull/7\n")
        self.on("pr view", raw_pr(7))
        self.assertEqual(self.ensure()["number"], 7)
        self.assertEqual(self.count("pr create --draft --head " + BRANCH + " --base main"), 1)

    def test_create_timeout_then_found(self):
        self.on("pr list", [], [raw_pr()])
        self.on("pr create", FAILED)
        self.assertEqual(self.ensure()["number"], 5)

    def test_create_failed(self):
        self.on("pr list", [])
        self.on("pr create", FAILED)
        with self.assertRaises(github.GithubError):
            self.ensure()

    def test_pr_closed_by_a_person_is_not_recreated(self):
        self.on("pr list", [raw_pr(state="CLOSED")])
        with self.assertRaises(github.GithubError):
            self.ensure()
        self.assertEqual(self.count("pr create"), 0)

    def test_find_pr_ignores_closed(self):
        self.on("pr list", [raw_pr(4, state="MERGED"), raw_pr(5)])
        self.assertEqual(github.find_pr(ORG, REPO, BRANCH)["number"], 5)

    def test_ready_and_draft(self):
        self.on("pr ready", "")
        github.mark_ready(ORG, REPO, 5)
        github.to_draft(ORG, REPO, 5)
        self.assertEqual(self.count("--undo"), 1)
        self.assertEqual(self.count("pr ready 5"), 2)

    def test_nothing_here_can_merge(self):
        import inspect
        self.assertNotIn("merge", inspect.getsource(github).lower().replace("merged", "").replace("mergeable", ""))


class ChecksTest(GithubTestCase):
    def checks(self, *rollup):
        self.rules = []
        self.on("pr view", {"statusCheckRollup": list(rollup)})
        return github.checks(ORG, REPO, 5)

    def test_states(self):
        run = lambda name, status, conclusion="": {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}
        self.assertEqual(
            self.checks(
                run("ok", "COMPLETED", "SUCCESS"), run("bad", "COMPLETED", "FAILURE"), run("skip", "COMPLETED", "SKIPPED"),
                run("cancel", "COMPLETED", "CANCELLED"), run("run", "IN_PROGRESS"), run("queue", "QUEUED"),
                {"__typename": "StatusContext", "context": "old", "state": "SUCCESS"},
                {"__typename": "StatusContext", "context": "wait", "state": "PENDING"},
            ),
            {"ok": "pass", "bad": "fail", "skip": "fail", "cancel": "fail", "run": "pending", "queue": "pending", "old": "pass", "wait": "pending"},
        )

    def test_same_name_takes_the_worst(self):
        run = lambda status, conclusion: {"__typename": "CheckRun", "name": "checks", "status": status, "conclusion": conclusion}
        self.assertEqual(self.checks(run("COMPLETED", "SUCCESS"), run("COMPLETED", "FAILURE")), {"checks": "fail"})
        self.assertEqual(self.checks(run("IN_PROGRESS", ""), run("COMPLETED", "SUCCESS")), {"checks": "pending"})

    def test_no_checks(self):
        self.assertEqual(self.checks(), {})

    def test_conflict_with_the_base(self):
        for answer, expected in (("CONFLICTING", True), ("MERGEABLE", False), ("UNKNOWN", False)):
            self.rules = []
            self.on("pr view", {"mergeable": answer})
            self.assertEqual(github.conflicting(ORG, REPO, 5), expected)

    def test_rerun_only_failed(self):
        self.on("run list", [
            {"databaseId": 1, "conclusion": "success"}, {"databaseId": 2, "conclusion": "failure"},
            {"databaseId": 3, "conclusion": "cancelled"}, {"databaseId": 4, "conclusion": ""},
        ])
        self.on("run rerun", "")
        self.assertEqual(github.rerun_failed(ORG, REPO, "sha1"), 2)
        self.assertEqual(self.count("run rerun 2 --failed"), 1)
        self.assertEqual(self.count("run rerun 3 --failed"), 1)


class ForeignTest(GithubTestCase):
    def foreign(self, prs=(), branches=(), author="", own=None):
        self.rules = []
        self.on("pr list", list(prs))
        self.on("/branches", "\n".join(branches) + "\n")
        self.on("/commits/", "sha1 {}\n".format(author))
        return github.foreign_work(ORG, [REPO], "TAPLO-1", "me", own or {})

    @staticmethod
    def own(head="sha1", pr=None, repo=REPO):
        return {repo: {"branch": BRANCH, "head_sha": head, "pr": pr}}

    def test_nothing(self):
        self.assertEqual(self.foreign(branches=["main"]), [])

    def test_foreign_pr_detected(self):
        found = self.foreign([raw_pr(author="other")])
        self.assertEqual(len(found), 1)
        self.assertIn("https://github.com/o/r/pull/5", found[0])
        self.assertIn("other", found[0])

    def test_own_pr_is_fine(self):
        self.assertEqual(self.foreign([raw_pr(author="me")]), [])

    def test_similar_key_is_another_ticket(self):
        self.assertEqual(self.foreign([raw_pr(author="other", headRefName="feature/TAPLO-10-x", title="TAPLO-10: x")]), [])
        self.assertEqual(self.foreign(branches=["feature/TAPLO-10-x", "feature/XTAPLO-1-x"], author="other"), [])

    def test_key_in_title_only(self):
        self.assertEqual(len(self.foreign([raw_pr(author="other", headRefName="fix")])), 1)

    def test_foreign_branch_detected(self):
        found = self.foreign(branches=["bugfix/taplo-1-y"], author="other")
        self.assertEqual(len(found), 1)
        self.assertIn("bugfix/taplo-1-y", found[0])

    def test_own_branch_is_fine(self):
        self.assertEqual(self.foreign(branches=[BRANCH], author="me"), [])

    def test_branch_without_github_author(self):
        self.assertEqual(len(self.foreign(branches=[BRANCH], author="")), 1)
        self.assertEqual(self.foreign(branches=[BRANCH], author="", own=self.own()), [])

    def test_our_commit_with_the_email_of_another_account(self):
        self.assertEqual(self.foreign(branches=[BRANCH], author="other", own=self.own()), [])
        self.assertEqual(len(self.foreign(branches=[BRANCH], author="other", own=self.own(repo="other-repo"))), 1)

    def test_somebody_has_a_branch_with_the_same_name(self):
        self.assertEqual(len(self.foreign(branches=[BRANCH], author="other", own=self.own("sha2"))), 1)

    def test_somebody_helps_in_our_pull_request(self):
        self.assertEqual(self.foreign(branches=[BRANCH], author="other", own=self.own("sha2", {"number": 5})), [])


if __name__ == "__main__":
    unittest.main()
