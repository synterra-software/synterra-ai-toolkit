import copy
import json
import os
import unittest
from pathlib import Path

import helpers
from dt import config, flow, hooks, jira as jira_module, proc, skills, state
from dt.github import GithubError

T = "TAPLO-1"
DESKTOP, BACKEND = "taplo-desktop", "taplo-backend"


class FakeJira:
    def __init__(self):
        self.calls = []
        self.account = {"id": "me", "name": "Me"}
        self.issues = {T: self.make(T, "Given A, then B")}
        self.people = []
        self.own = {}
        self.fail_on = set()

    @staticmethod
    def make(key, text, **extra):
        return dict({
            "key": key, "title": "Close button", "type": "Task", "text": text, "updated": "u1", "status": "1",
            "status_name": "To do", "done": False, "assignee": None, "reporter": {"id": "r", "name": "Rep"},
            "parent": None, "url": "https://jira/browse/" + key,
        }, **extra)

    def _do(self, *call):
        if call[0] in self.fail_on:
            raise jira_module.JiraError("Jira недоступна: " + call[0])
        self.calls.append(call)

    def me(self):
        return self.account

    def issue(self, key):
        return copy.deepcopy(self.issues[key])

    def assign(self, key, account):
        self._do("assign", account)
        self.issues[key]["assignee"] = {"id": account, "name": "Me"}

    def transition(self, key, name):
        status = {"in_progress": "10895", "in_review": "10930"}[name]
        if self.issues[key]["status"] != status:
            self._do("transition", name)
            self.issues[key]["status"] = status

    def comment(self, key, text, mention=None, tag=""):
        if tag not in self.own:
            self._do("comment", text, mention, tag)
            self.own[tag] = str(100 + len(self.own) * 10)
        return self.own[tag]

    def replies(self, key, after_id):
        return [p for p in self.people if int(p["id"]) > int(after_id)]


class FakeGithub:
    def __init__(self):
        self.calls = []
        self.prs = {}
        self.ci = {}
        self.conflicts = set()
        self.foreign = []
        self.git = None

    def login(self):
        return "octocat"

    def foreign_work(self, org, repos, ticket, login, own=()):
        return self.foreign

    def find_pr(self, org, repo, branch):
        pr = self.prs.get(repo)
        return dict(pr, head=self.git.pushed[repo]) if pr else None

    def ensure_draft(self, org, repo, branch, base, title, body_file):
        if repo not in self.prs:
            self.calls.append(("create", repo, title))
            number = 5 + len(self.prs)
            self.prs[repo] = {"number": number, "url": "https://github.com/o/{}/pull/{}".format(repo, number), "draft": True, "author": "octocat"}
        return self.find_pr(org, repo, branch)

    def update_body(self, org, repo, number, body_file):
        self.calls.append(("body", repo, Path(body_file).read_text()))

    def checks(self, org, repo, number):
        answers = self.ci.get(repo, [{"checks": "pass"}])
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def conflicting(self, org, repo, number):
        return repo in self.conflicts

    def mark_ready(self, org, repo, number):
        self.calls.append(("ready", repo))
        self.prs[repo]["draft"] = False

    def to_draft(self, org, repo, number):
        self.calls.append(("draft", repo))
        self.prs[repo]["draft"] = True

    def rerun_failed(self, org, repo, sha):
        self.calls.append(("rerun", repo))
        return 1


class FakeGit:
    """A worktree is a real folder; its commit and uncommitted files are kept in memory."""

    def __init__(self, home):
        self.home = home
        self.heads = {}
        self.files = {}
        self.pushed = {}
        self.calls = []
        self.lost = set()  # repositories whose folder has been deleted
        self.merges = {}  # (repository, ref): the new commit, or the list of conflicting files

    def ensure_clone(self, project, repo):
        return self.home / "clone" / repo

    def ensure_worktree(self, project, ticket, repo, branch):
        path = self.home / "w" / repo
        path.mkdir(parents=True, exist_ok=True)
        self.heads.setdefault(str(path), "base")
        self.files.setdefault(str(path), {})
        self.calls.append(("worktree", repo, branch))
        created = repo in self.lost or ("made", repo) not in self.calls
        self.lost.discard(repo)
        self.calls.append(("made", repo))
        return {"worktree": str(path), "base_sha": "base", "head_sha": self.heads[str(path)], "created": created}

    def merge(self, worktree, ref, message):
        result = self.merges.pop((Path(worktree).name, ref), [])
        if isinstance(result, str):
            self.heads[worktree], result = result, []
        return result

    def head(self, worktree):
        return self.heads[worktree]

    def dirty(self, worktree):
        return bool(self.files[worktree])

    def restore(self, worktree):
        self.files[worktree] = {}

    def fingerprint(self, worktree):
        return dict(self.files[worktree], **{":head": self.heads[worktree]})

    def commit(self, worktree, message):
        if self.files[worktree]:
            self.files[worktree] = {}
            self.heads[worktree] = "sha{}".format(len(self.calls))
            self.calls.append(("commit", message))
        return self.heads[worktree]

    def push(self, worktree, branch, base, ticket):
        self.calls.append(("push", branch))
        self.pushed[Path(worktree).name] = self.heads[worktree]


class FlowTestCase(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["DELIVER_RUN"] = T
        self.jira, self.github, self.git = FakeJira(), FakeGithub(), FakeGit(self.home)
        self.github.git = self.git
        self.commands, self.codes, self.rewrites, self.notified, self.slept = [], {}, {}, [], []
        self.d = flow.Deps(
            jira=lambda project: self.jira, github=self.github, gitops=self.git, notify=self.notify,
            run=self.run_command, sleep=self.slept.append,
        )

    def notify(self, st, event=None, detail=""):
        self.notified.append((st["stage"], event, detail))

    def run_command(self, args, cwd=None, timeout=None, env=None):
        self.commands.append((Path(cwd).name, args[-1]))
        self.env = env
        self.git.files[cwd].update(self.rewrites.get(args[-1], {}))
        return proc.Result(self.codes.get(args[-1], 0), "output of " + args[-1], "")

    def load(self):
        return state.load("taplo", T)

    def person_types(self, prompt="Red"):
        hooks.on_prompt({"session_id": self.load()["session"], "prompt": prompt})

    def refused(self, call, *args, **kwargs):
        with self.assertRaises(flow.Refused) as caught:
            call(self.d, T, *args, **kwargs)
        return caught.exception

    def plan_file(self, *repos, **extra):
        repos = list(repos or (DESKTOP,))
        return dict({
            "type": "feature", "slug": "close-button", "repos": repos, "merge_order": repos,
            "criteria": [{"id": "AC1", "text": "Given A, then B", "repos": repos}],
        }, **extra)

    def code_review(self, repo=DESKTOP, report="No findings."):
        call = flow.status(self.d, T)["code_review"][repo]
        hooks.on_pretool({
            "session_id": self.load()["session"], "tool_name": "Skill",
            "tool_input": {"skill": "code-review", "args": call["args"]},
        })
        if report is not None:
            Path(call["report"]).parent.mkdir(exist_ok=True)
            Path(call["report"]).write_text(report, encoding="utf-8")
        return call

    def role(self, role, repo=DESKTOP, files=None):
        if role == "reviewer":
            self.code_review(repo)
        flow.role_begin(self.d, T, role, repo)
        self.git.files[self.load()["repos"][repo]["worktree"]].update(files or {})
        flow.role_end(self.d, T, role, repo)

    def bodies(self, *repos):
        self.skill("pr-description")
        folder = self.home / "bodies"
        folder.mkdir(exist_ok=True)
        for repo in repos or (DESKTOP,):
            (folder / (repo + ".md")).write_text("WHAT " + repo)
        return folder

    def to(self, stage, repos=(DESKTOP,), kind="red"):
        """Walks the ticket honestly to a stage."""
        order = state.STAGES
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.plan_file(*repos))
        for step in order[1:order.index(stage) + 1]:
            getattr(self, "pass_" + order[order.index(step) - 1])(repos, kind)
            flow.advance(self.d, T, step)

    def pass_start(self, repos, kind):
        pass

    def pass_tests(self, repos, kind):
        for repo in repos:
            self.role("test-author", repo, {"src/a.test.ts" if repo == DESKTOP else "src/a.spec.ts": "t"})
            flow.commit(self.d, T, repo, "test: add")
        record = {"criterion": "AC1", "kind": kind, "command": "npm test", "exit_code": 1, "reason": "no button"}
        flow.evidence(self.d, T, [dict(record, repo=repo) for repo in repos])

    def pass_code(self, repos, kind):
        for repo in repos:
            self.role("implementer", repo, {"src/a.ts": "c"})
            flow.commit(self.d, T, repo, "feat: add")
            flow.check(self.d, T, repo)

    def proof(self, repo=DESKTOP, **extra):
        return dict({
            "criterion": "AC1", "repo": repo, "result": "PASS", "check": "npm test", "outcome": "1 passed",
            "sha": self.load()["repos"][repo]["head_sha"], "limitation": "",
        }, **extra)

    def pass_verify(self, repos, kind):
        for repo in repos:
            self.role("verifier", repo)
        flow.evidence(self.d, T, [self.proof(repo) for repo in repos] if kind != "manual" else [])

    def pass_review(self, repos, kind):
        for repo in repos:
            self.role("reviewer", repo)
        flow.findings(self.d, T, [])

    def pass_draft_pr(self, repos, kind):
        flow.publish(self.d, T, self.bodies(*repos))
        self.qa_plan()

    def skill(self, name):
        hooks.on_pretool({
            "session_id": self.load()["session"], "tool_name": "Skill", "tool_input": {"skill": "synterra-dev:" + name},
        })

    def qa_file(self):
        return config.ticket_dir("taplo", T) / "qa-test-plan.md"

    def qa_plan(self, text="# TAPLO-1: як перевірити\n\n| ID |\n|---|\n| TC-01 |"):
        self.skill("qa-test-plan")
        self.qa_file().write_text(text, encoding="utf-8")


class StartTest(FlowTestCase):
    def test_start_assigns_free_ticket(self):
        out = flow.start(self.d, T, "s1")
        self.assertEqual(self.jira.calls, [("assign", "me"), ("transition", "in_progress")])
        self.assertEqual(out["stage"], "start")
        self.assertEqual(out["ticket"]["text"], "Given A, then B")
        st = self.load()
        self.assertEqual((st["session"], st["runner"], st["title"]), ("s1", "octocat", "Close button"))
        self.assertEqual(self.notified, [("start", None, "")])

    def test_start_continues_own_ticket(self):
        self.jira.issues[T].update(assignee={"id": "me", "name": "Me"}, status="10930")
        flow.start(self.d, T, "s1")
        self.assertEqual(self.jira.calls, [])

    def test_start_refuses_ticket_of_someone_else(self):
        self.jira.issues[T]["assignee"] = {"id": "x", "name": "Other"}
        self.assertIn("Other", str(self.refused(flow.start, "s1")))
        self.assertEqual(self.jira.calls, [])
        self.assertIsNone(self.load())

    def test_start_refuses_foreign_work(self):
        self.github.foreign = ["PR https://x (other)"]
        self.assertIn("https://x", str(self.refused(flow.start, "s1")))
        self.assertEqual(self.jira.calls, [])

    def test_start_refuses_finished_ticket(self):
        self.jira.issues[T]["done"] = True
        self.refused(flow.start, "s1")
        self.assertEqual(self.jira.calls, [])

    def test_start_requires_session(self):
        self.refused(flow.start, "")

    def test_subtask_without_text_gets_parent_text(self):
        self.jira.issues[T].update(text="", parent="TAPLO-9")
        self.jira.issues["TAPLO-9"] = FakeJira.make("TAPLO-9", "Parent criteria")
        self.assertEqual(flow.start(self.d, T, "s1")["parent"]["text"], "Parent criteria")

    def test_start_shows_comments(self):
        self.jira.people = [{"id": "7", "author": "Rep", "text": "Note"}]
        self.assertEqual(flow.start(self.d, T, "s1")["comments"][0]["text"], "Note")

    def test_jira_failure_then_second_start_finishes(self):
        self.jira.fail_on = {"transition"}
        with self.assertRaises(jira_module.JiraError):
            flow.start(self.d, T, "s1")
        self.jira.fail_on = set()
        flow.start(self.d, T, "s2")
        self.assertEqual(self.jira.issues[T]["status"], "10895")
        self.assertEqual(self.load()["session"], "s2")

    def test_crash_continues_same_stage(self):
        self.to("code")
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "code")
        self.assertEqual(self.load()["session"], "s2")

    def test_blocked_ticket_continues(self):
        self.to("code")
        flow.block(self.d, T, "немає доступу")
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "code")
        self.assertIsNone(self.load()["blocked"])


class PlanTest(FlowTestCase):
    def plan(self, **extra):
        return flow.plan(self.d, T, self.plan_file(**extra))

    def test_plan_creates_branch_and_checks_main(self):
        flow.start(self.d, T, "s1")
        self.plan()
        repo = self.load()["repos"][DESKTOP]
        self.assertEqual(repo["branch"], "feature/TAPLO-1-close-button")
        self.assertEqual([c for _, c in self.commands], ["npm ci --ignore-scripts", "npm run typecheck", "npm test", "npm run build"])

    def test_default_install(self):
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.plan_file(BACKEND))
        self.assertEqual(self.commands[0], (BACKEND, "npm ci"))

    def test_bad_plans_are_refused(self):
        flow.start(self.d, T, "s1")
        for bad in (
            {"type": "main"}, {"slug": "Close Button"}, {"slug": "x; rm"}, {"repos": []}, {"repos": ["other"]},
            {"merge_order": []}, {"criteria": []}, {"criteria": [{"id": "AC1", "text": " "}]},
            {"criteria": [{"id": "AC1", "text": "a"}, {"id": "AC1", "text": "b"}]}, {"repos": None},
            {"criteria": [{"id": "AC1", "text": "a", "repos": [BACKEND]}]}, {"criteria": [{"id": "AC1", "text": "a", "repos": []}]},
        ):
            self.refused(flow.plan, self.plan_file(**bad))
        self.assertEqual(self.load()["repos"], {})

    def test_failing_baseline_blocks(self):
        flow.start(self.d, T, "s1")
        self.codes["npm test"] = 1
        self.refused(flow.plan, self.plan_file())
        st = self.load()
        self.assertEqual(st["stage"], "blocked")
        self.assertIn("npm test", st["blocked"]["reason"])
        self.assertEqual(self.notified[-1][:2], ("blocked", "blocked"))

    def test_failing_install_blocks(self):
        flow.start(self.d, T, "s1")
        self.codes["npm ci --ignore-scripts"] = 1
        self.refused(flow.plan, self.plan_file())
        self.assertIn("npm ci", self.load()["blocked"]["reason"])

    def test_plan_after_blocked_baseline_tries_again(self):
        flow.start(self.d, T, "s1")
        self.codes["npm test"] = 1
        self.refused(flow.plan, self.plan_file())
        self.codes.clear()
        flow.start(self.d, T, "s2")
        self.plan()
        flow.advance(self.d, T, "tests")

    def test_second_plan_does_not_repeat_the_baseline(self):
        flow.start(self.d, T, "s1")
        self.plan()
        self.commands.clear()
        self.plan()
        self.assertEqual(self.commands, [])

    def test_new_criteria_return_to_tests_and_keep_unchanged_proofs(self):
        self.to("review")
        self.plan(criteria=[{"id": "AC1", "text": "Given A, then B"}, {"id": "AC2", "text": "new"}])
        st = self.load()
        self.assertEqual((st["stage"], st["fix_cycles"]), ("tests", 0))
        self.assertIn("AC1", st["tests"])
        self.assertEqual([e["criterion"] for e in st["evidence"]], ["AC1"])

    def test_changed_criterion_loses_its_proof(self):
        self.to("review")
        self.jira.issues[T]["text"] = "Given A, then something different"
        self.plan(criteria=[{"id": "AC1", "text": "different"}])
        st = self.load()
        self.assertEqual((st["stage"], st["tests"], st["evidence"]), ("tests", {}, []))

    def test_same_criteria_keep_the_stage(self):
        self.to("review")
        self.plan()
        self.assertEqual(self.load()["stage"], "review")

    def test_untouched_repo_can_be_dropped(self):
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.plan_file(DESKTOP, BACKEND))
        flow.plan(self.d, T, self.plan_file(DESKTOP))
        self.assertEqual(list(self.load()["repos"]), [DESKTOP])

    def test_repo_with_commits_cannot_be_dropped(self):
        self.to("verify", (DESKTOP, BACKEND))
        self.refused(flow.plan, self.plan_file(DESKTOP))


AC1 = {"id": "AC1", "text": "Given A, then B"}
AC2 = {"id": "AC2", "text": "Given C, then D"}


class CriteriaTest(FlowTestCase):
    """Criteria belong to people: the orchestrator may not drop or reword one to get a green result."""

    def begin(self):
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.plan_file(criteria=[AC1, AC2]))
        flow.advance(self.d, T, "tests")

    def ids(self):
        return [c["id"] for c in self.load()["criteria"]]

    def test_not_dropped_or_reworded_without_a_person(self):
        self.begin()
        for criteria in ([AC1], [AC1, dict(AC2, text="easier")], [AC1, dict(AC2, id="AC3")]):
            error = self.refused(flow.plan, self.plan_file(criteria=criteria))
            self.assertIn("AC2", str(error))
            self.assertIn("clarify", error.next)
        self.assertEqual(self.ids(), ["AC1", "AC2"])

    def test_one_more_is_fine_but_stays(self):
        self.begin()
        more = [AC1, AC2, {"id": "AC3", "text": "missed at first"}]
        flow.plan(self.d, T, self.plan_file(criteria=more))
        self.assertEqual(self.ids(), ["AC1", "AC2", "AC3"])
        self.refused(flow.plan, self.plan_file(criteria=[AC1, AC2]))

    def test_free_until_the_work_begins(self):
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.plan_file(criteria=[AC1, AC2]))
        flow.plan(self.d, T, self.plan_file(criteria=[AC1]))
        self.assertEqual(self.ids(), ["AC1"])

    def test_changed_ticket_allows_one_change(self):
        self.begin()
        self.jira.issues[T]["text"] = "Given A, then B (C is not needed)"
        flow.plan(self.d, T, self.plan_file(criteria=[AC1]))
        self.assertEqual(self.ids(), ["AC1"])
        self.refused(flow.plan, self.plan_file(criteria=[dict(AC1, text="easier")]))

    def test_decision_of_a_person_allows_one_change(self):
        self.begin()
        flow.clarify(self.d, T, "question", "AC2 contradicts AC1. Is it needed?")
        self.person_types("No")
        flow.resolve(self.d, T, {"source": "terminal", "answer": "AC2 is not needed"})
        flow.plan(self.d, T, self.plan_file(criteria=[AC1]))
        self.refused(flow.plan, self.plan_file(criteria=[dict(AC1, text="easier")]))

    def test_pull_request_shows_what_changed(self):
        self.begin()
        self.jira.issues[T]["text"] = "new"
        flow.plan(self.d, T, self.plan_file(criteria=[dict(AC1, text="Given A, then X")]))
        for step in ("tests", "code", "verify", "review"):
            getattr(self, "pass_" + step)((DESKTOP,), "red")
            flow.advance(self.d, T, state.STAGES[state.STAGES.index(step) + 1])
        flow.publish(self.d, T, self.bodies())
        body = [c for c in self.github.calls if c[0] == "body"][0][2]
        self.assertIn("- AC1 (reworded), before: Given A, then B\n", body)
        self.assertIn("- AC2 (removed), before: Given C, then D\n", body)

    def test_pull_request_without_changes_does_not_mention_them(self):
        self.to("draft_pr")
        flow.publish(self.d, T, self.bodies())
        self.assertNotIn("before:", [c for c in self.github.calls if c[0] == "body"][0][2])


class RepositoriesTest(FlowTestCase):
    """Two repositories: each criterion is tested and proven only where it is implemented."""

    API = {"id": "AC1", "text": "The API returns B", "repos": [BACKEND]}
    UI = {"id": "AC2", "text": "The window shows B", "repos": [DESKTOP]}
    REPOS = (BACKEND, DESKTOP)

    def two(self, *criteria):
        return self.plan_file(*self.REPOS, criteria=list(criteria or (self.API, self.UI)))

    def begin(self, *criteria):
        flow.start(self.d, T, "s1")
        flow.plan(self.d, T, self.two(*criteria))
        flow.advance(self.d, T, "tests")

    def record(self, criterion, repo, kind="red"):
        return {"criterion": criterion, "repo": repo, "kind": kind, "command": "npm test", "exit_code": 1, "reason": "x"}

    def verify(self, *records):
        for repo in self.REPOS:
            self.role("test-author", repo, {"src/a.test.ts" if repo == DESKTOP else "src/a.spec.ts": "t"})
            flow.commit(self.d, T, repo, "test: add")
        flow.evidence(self.d, T, list(records))
        flow.advance(self.d, T, "code")
        self.pass_code(self.REPOS, "red")
        flow.advance(self.d, T, "verify")
        for repo in self.REPOS:
            self.role("verifier", repo)

    def test_every_criterion_names_its_repositories(self):
        flow.start(self.d, T, "s1")
        for bad in ((AC1, self.UI), (self.API, dict(self.UI, repos=["taplo-mobile"])), (self.API,)):
            self.assertIn("repos", str(self.refused(flow.plan, self.two(*bad))))

    def test_role_gets_only_its_criteria(self):
        self.begin()
        for repo, criterion in ((BACKEND, self.API), (DESKTOP, self.UI)):
            out = flow.role_begin(self.d, T, "test-author", repo)
            self.assertEqual(out["criteria"], [{"id": criterion["id"], "text": criterion["text"]}])

    def test_proof_is_needed_only_where_the_criterion_lives(self):
        self.begin()
        self.verify(self.record("AC1", BACKEND), self.record("AC2", DESKTOP))
        flow.evidence(self.d, T, [self.proof(BACKEND)])
        self.assertIn("AC2", str(self.refused(flow.advance, "review")))
        flow.evidence(self.d, T, [self.proof(DESKTOP, criterion="AC2")])
        self.assertEqual(flow.advance(self.d, T, "review")["stage"], "review")

    def test_every_repository_of_a_criterion_needs_tests_and_proof(self):
        self.begin(dict(self.API, repos=list(self.REPOS)), self.UI)
        flow.evidence(self.d, T, [self.record("AC1", BACKEND), self.record("AC2", DESKTOP)])
        self.assertIn(DESKTOP, str(self.refused(flow.advance, "code")))
        self.verify(self.record("AC1", DESKTOP))
        flow.evidence(self.d, T, [self.proof(DESKTOP), self.proof(DESKTOP, criterion="AC2")])
        self.assertIn(BACKEND, str(self.refused(flow.advance, "review")))

    def test_manual_in_one_repository_does_not_excuse_another(self):
        self.begin(dict(self.API, repos=list(self.REPOS)), self.UI)
        self.verify(self.record("AC1", BACKEND), self.record("AC1", DESKTOP, "manual"), self.record("AC2", DESKTOP))
        flow.evidence(self.d, T, [self.proof(DESKTOP, criterion="AC2")])
        error = str(self.refused(flow.advance, "review"))
        self.assertIn(BACKEND, error)
        self.assertNotIn(DESKTOP, error)

    def test_entry_about_a_criterion_of_another_repository(self):
        self.begin()
        self.assertIn(DESKTOP, str(self.refused(flow.evidence, [self.record("AC1", DESKTOP)])))
        self.verify(self.record("AC1", BACKEND), self.record("AC2", DESKTOP))
        self.refused(flow.evidence, [self.proof(DESKTOP)])

    def test_only_repository_may_be_left_out_of_an_entry(self):
        self.begin()
        record = self.record("AC1", BACKEND)
        del record["repo"]
        flow.evidence(self.d, T, [record])
        self.assertEqual(list(self.load()["tests"]["AC1"]), [BACKEND])

    def test_criterion_leaves_a_repository_that_cannot_prove_it(self):
        both = dict(self.UI, repos=list(self.REPOS))
        self.begin(self.API, both)
        self.verify(self.record("AC1", BACKEND), self.record("AC2", BACKEND), self.record("AC2", DESKTOP))
        unverified = self.proof(BACKEND, criterion="AC2", result="UNVERIFIED")
        flow.evidence(self.d, T, [self.proof(BACKEND), unverified, self.proof(DESKTOP, criterion="AC2")])
        self.refused(flow.advance, "review")
        flow.plan(self.d, T, self.two(self.API, self.UI))
        flow.advance(self.d, T, "review")

    def test_criterion_does_not_leave_a_repository_where_it_failed(self):
        both = dict(self.UI, repos=list(self.REPOS))
        self.begin(self.API, both)
        self.verify(self.record("AC1", BACKEND), self.record("AC2", BACKEND), self.record("AC2", DESKTOP))
        flow.evidence(self.d, T, [self.proof(BACKEND, criterion="AC2", result="FAIL")])
        self.assertIn("AC2", str(self.refused(flow.plan, self.two(self.API, self.UI))))

    def test_one_more_repository_needs_tests(self):
        self.begin()
        self.verify(self.record("AC1", BACKEND), self.record("AC2", DESKTOP))
        flow.plan(self.d, T, self.two(dict(self.API, repos=list(self.REPOS)), self.UI))
        self.assertEqual(self.load()["stage"], "tests")

    def test_person_confirms_only_the_manual_part(self):
        self.begin(dict(self.API, repos=list(self.REPOS)), self.UI)
        self.verify(self.record("AC1", BACKEND), self.record("AC1", DESKTOP, "manual"), self.record("AC2", DESKTOP))
        flow.evidence(self.d, T, [self.proof(BACKEND), self.proof(DESKTOP, criterion="AC2")])
        flow.advance(self.d, T, "review")
        self.pass_review(self.REPOS, "red")
        flow.advance(self.d, T, "draft_pr")
        self.pass_draft_pr(self.REPOS, "red")
        flow.advance(self.d, T, "ci")
        flow.clarify(self.d, T, "manual_check", "Please look")
        self.person_types("ok")
        flow.resolve(self.d, T, {"source": "terminal", "answer": "ok", "confirmed": ["AC1"]})
        proofs = {e["repo"]: e.get("by") for e in self.load()["evidence"] if e["criterion"] == "AC1"}
        self.assertEqual(proofs, {BACKEND: None, DESKTOP: "human"})
        flow.ready(self.d, T)


class RoleTest(FlowTestCase):
    def test_role_breaking_its_limits_is_refused_until_reverted(self):
        self.to("code")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        files = self.git.files[self.load()["repos"][DESKTOP]["worktree"]]
        files["src/a.test.ts"] = "weaker"
        self.assertIn("src/a.test.ts", str(self.refused(flow.role_end, "implementer", DESKTOP)))
        self.refused(flow.commit, DESKTOP, "feat: x")
        del files["src/a.test.ts"]
        files["src/a.ts"] = "code"
        flow.role_end(self.d, T, "implementer", DESKTOP)
        flow.commit(self.d, T, DESKTOP, "feat: x")

    def test_commit_refuses_changes_outside_a_role(self):
        self.to("code")
        self.role("implementer", files={"src/a.ts": "c"})
        self.git.files[self.load()["repos"][DESKTOP]["worktree"]]["src/b.ts"] = "late"
        self.refused(flow.commit, DESKTOP, "feat: x")
        self.assertEqual(self.load()["repos"][DESKTOP]["head_sha"], self.git.head(str(self.home / "w" / DESKTOP)))

    def test_commit_refuses_without_any_role(self):
        self.to("code")
        self.git.files[self.load()["repos"][DESKTOP]["worktree"]]["src/b.ts"] = "x"
        self.refused(flow.commit, DESKTOP, "feat: x")

    def test_commit_needs_message(self):
        self.to("code")
        self.refused(flow.commit, DESKTOP, "  ")

    def test_role_belongs_to_its_stage(self):
        self.to("code")
        for role in ("test-author", "verifier", "reviewer", "stranger"):
            self.refused(flow.role_begin, role, DESKTOP)

    def test_interrupted_role_keeps_the_first_snapshot(self):
        self.to("code")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.git.files[self.load()["repos"][DESKTOP]["worktree"]]["src/a.test.ts"] = "weaker"
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.refused(flow.role_end, "implementer", DESKTOP)

    def test_reviewer_starts_from_the_report_of_code_review(self):
        self.to("review")
        call = flow.status(self.d, T)["code_review"][DESKTOP]
        self.assertIn(call["args"], self.refused(flow.role_begin, "reviewer", DESKTOP).next)
        self.assertNotEqual(self.load()["repos"][DESKTOP]["role"]["name"], "reviewer")
        self.code_review()
        self.assertEqual(flow.role_begin(self.d, T, "reviewer", DESKTOP)["code_review"], call["report"])

    def test_code_review_must_run_and_leave_a_report(self):
        self.to("review")
        self.code_review(report=None)
        self.refused(flow.role_begin, "reviewer", DESKTOP)
        self.code_review(report=" \n")
        self.refused(flow.role_begin, "reviewer", DESKTOP)

    def test_report_alone_does_not_replace_code_review(self):
        self.to("review")
        path = Path(flow.status(self.d, T)["code_review"][DESKTOP]["report"])
        path.parent.mkdir()
        path.write_text("No findings.")
        self.refused(flow.role_begin, "reviewer", DESKTOP)

    def test_code_review_of_an_old_commit_does_not_count(self):
        self.to("review")
        old = self.code_review()
        flow.fix(self.d, T, "code", "bug")
        self.pass_code((DESKTOP,), "red")
        flow.advance(self.d, T, "verify")
        self.pass_verify((DESKTOP,), "red")
        flow.advance(self.d, T, "review")
        new = flow.status(self.d, T)["code_review"][DESKTOP]
        self.assertNotEqual((old["args"], old["report"]), (new["args"], new["report"]))
        self.refused(flow.role_begin, "reviewer", DESKTOP)

    def test_every_repository_has_its_own_code_review(self):
        self.to("review", repos=(BACKEND, DESKTOP))
        self.code_review(BACKEND)
        flow.role_begin(self.d, T, "reviewer", BACKEND)
        self.refused(flow.role_begin, "reviewer", DESKTOP)

    def test_code_review_is_only_for_the_review(self):
        self.to("code")
        self.assertNotIn("code_review", flow.status(self.d, T))
        self.assertNotIn("code_review", flow.role_begin(self.d, T, "implementer", DESKTOP))

    def test_role_begin_tells_what_the_role_needs(self):
        self.to("code")
        out = flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.assertEqual(out["skills"], skills.for_role(config.load_project("taplo"), "implementer", DESKTOP))
        self.assertIn("synterra-dev:react-engineering", out["skills"])
        self.assertIn("src/**/*.test.tsx", out["test_files"])
        self.assertIn("npm run typecheck", out["checks"])
        self.assertEqual(out["worktree"], self.load()["repos"][DESKTOP]["worktree"])

    def test_role_end_without_begin(self):
        self.to("code")
        self.refused(flow.role_end, "implementer", DESKTOP)

    def test_role_begins_only_without_foreign_changes(self):
        self.to("code")
        files = self.git.files[self.load()["repos"][DESKTOP]["worktree"]]
        files["src/a.test.ts"] = "weaker"
        error = self.refused(flow.role_begin, "implementer", DESKTOP)
        self.assertIn("src/a.test.ts", str(error))
        self.assertIn("git checkout", error.next)
        files.clear()
        flow.role_begin(self.d, T, "implementer", DESKTOP)

    def test_next_role_waits_for_the_commit(self):
        self.to("tests")
        self.role("test-author", files={"src/a.test.ts": "t"})
        flow.evidence(self.d, T, [{"criterion": "AC1", "kind": "red", "command": "npm test", "exit_code": 1, "reason": "x"}])
        flow.advance(self.d, T, "code")
        self.refused(flow.role_begin, "implementer", DESKTOP)
        flow.commit(self.d, T, DESKTOP, "test: add")
        flow.role_begin(self.d, T, "implementer", DESKTOP)

    def test_files_rewritten_by_the_first_checks_are_restored(self):
        self.rewrites["npm run build"] = {"src/generated.ts": "new"}
        self.to("tests")
        self.assertFalse(self.git.dirty(self.load()["repos"][DESKTOP]["worktree"]))
        flow.role_begin(self.d, T, "test-author", DESKTOP)

    def test_files_rewritten_by_a_failing_first_check_are_restored_too(self):
        self.rewrites["npm run build"] = {"src/generated.ts": "new"}
        self.codes["npm run build"] = 1
        flow.start(self.d, T, "s1")
        self.refused(flow.plan, self.plan_file())
        self.assertFalse(self.git.dirty(self.load()["repos"][DESKTOP]["worktree"]))

    def test_advance_waits_for_the_role(self):
        self.to("code")
        self.pass_code((DESKTOP,), "red")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.refused(flow.advance, "verify")


class CheckTest(FlowTestCase):
    def setUp(self):
        super().setUp()
        self.codes = {}

    def test_results_belong_to_the_commit(self):
        self.to("code")
        self.codes["npm test"] = 1
        out = flow.check(self.d, T, DESKTOP)
        repo = self.load()["repos"][DESKTOP]
        self.assertFalse(out["passed"])
        self.assertIn("output of npm test", out["failed"]["npm test"])
        self.assertEqual(repo["checks"][repo["head_sha"]], {"npm run typecheck": 0, "npm test": 1, "npm run build": 0})

    def test_check_needs_a_commit(self):
        self.to("code")
        self.role("implementer", files={"src/a.ts": "c"})
        self.refused(flow.check, DESKTOP)

    def test_secrets_are_not_given_to_project_commands(self):
        os.environ.update(JIRA_API_TOKEN="t", JIRA_EMAIL="e", DISCORD_WEBHOOK_URL="u", KEEP="1")
        self.to("code")
        flow.check(self.d, T, DESKTOP)
        self.assertEqual(self.env["KEEP"], "1")
        for name in ("JIRA_API_TOKEN", "JIRA_EMAIL", "DISCORD_WEBHOOK_URL"):
            self.assertNotIn(name, self.env)

    def e2e(self, env_text):
        (Path(self.load()["repos"][BACKEND]["worktree"]) / ".env").write_text(env_text)
        self.commands.clear()
        return flow.check(self.d, T, BACKEND, e2e=True)

    def test_e2e_refused_for_remote_database(self):
        self.to("code", (BACKEND,))
        for line in (
            "DATABASE_URL=postgresql://u:secret@db.example.com:5432/x", "REDIS_URL='rediss://cache.example.com'",
            "export NEO4J_URI=neo4j+s://x.databases.neo4j.io", "SUPABASE_URL=https://abc.supabase.co",
            "DATABASE_URL=postgres://u:p@${HOST}/x", "REDIS_HOST=cache.example.com",
            'DATABASE_URL="postgresql://u:p@localhost.example.com/x"',
        ):
            with self.assertRaises(flow.Refused) as caught:
                self.e2e("# comment\nOK=1\n" + line + "\n")
            self.assertIn("UNVERIFIED", str(caught.exception))
            self.assertNotIn("secret", str(caught.exception))
            self.assertEqual(self.commands, [])

    def test_e2e_runs_on_local_services(self):
        self.to("code", (BACKEND,))
        out = self.e2e(
            "DATABASE_URL=postgresql://u:p@localhost:5432/x # local\nREDIS_URL=redis://127.0.0.1:6379\n"
            "NEO4J_URI=bolt://[::1]:7687\nSUPABASE_URL=http://127.0.0.1:54321\nSUPABASE_KEY=abc\nOTHER=https://example.com\nREDIS_HOST=localhost\n"
        )
        self.assertTrue(out["passed"])
        self.assertEqual(self.commands, [(BACKEND, "npm run test:e2e")])

    def test_e2e_refused_for_remote_database_in_environment(self):
        self.to("code", (BACKEND,))
        os.environ["DATABASE_URL"] = "postgresql://db.example.com/x"
        with self.assertRaises(flow.Refused):
            self.e2e("A=1\n")

    def test_e2e_refused_without_env_file(self):
        self.to("code", (BACKEND,))
        self.refused(flow.check, BACKEND, e2e=True)

    def test_repo_without_e2e(self):
        self.to("code")
        self.refused(flow.check, DESKTOP, e2e=True)


class AdvanceTest(FlowTestCase):
    def test_happy_path(self):
        self.to("ci")
        self.assertEqual(flow.ci(self.d, T)["passed"], True)
        flow.ready(self.d, T)
        st = self.load()
        self.assertEqual((st["stage"], st["jira_synced"]), ("ready", True))
        self.assertEqual(self.jira.issues[T]["status"], "10930")
        self.assertFalse(self.github.prs[DESKTOP]["draft"])

    def test_advance_requires_exit_condition(self):
        flow.start(self.d, T, "s1")
        self.refused(flow.advance, "tests")
        flow.plan(self.d, T, self.plan_file())
        flow.advance(self.d, T, "tests")
        self.assertIn("AC1", str(self.refused(flow.advance, "code")))

    def test_code_needs_passing_checks_for_this_commit(self):
        self.to("code")
        self.role("implementer", files={"src/a.ts": "c"})
        self.refused(flow.advance, "verify")
        flow.commit(self.d, T, DESKTOP, "feat: x")
        self.assertIn("npm test", str(self.refused(flow.advance, "verify")))

    def test_verify_needs_pass(self):
        self.to("verify")
        self.refused(flow.advance, "review")
        self.role("verifier")
        flow.evidence(self.d, T, [self.proof(result="FAIL")])
        self.refused(flow.advance, "review")

    def test_manual_criterion_waits_for_the_person_only_at_the_end(self):
        self.to("ci", kind="manual")
        self.assertIn("AC1", str(self.refused(flow.ready)))

    def test_verifier_cannot_confirm_a_manual_criterion(self):
        self.to("verify", kind="manual")
        self.role("verifier")
        flow.evidence(self.d, T, [self.proof()])
        for step in ("review", "draft_pr", "ci"):
            flow.advance(self.d, T, step)
            if step != "ci":
                getattr(self, "pass_" + step)((DESKTOP,), "manual")
        self.assertIn("AC1", str(self.refused(flow.ready)))
        self.assertTrue(self.github.prs[DESKTOP]["draft"])

    def test_failed_manual_criterion_does_not_pass(self):
        self.to("verify", kind="manual")
        self.role("verifier")
        flow.evidence(self.d, T, [self.proof(result="FAIL")])
        self.refused(flow.advance, "review")

    def test_review_must_have_happened(self):
        self.to("review")
        self.refused(flow.advance, "draft_pr")

    def test_blocking_finding(self):
        self.to("review")
        self.role("reviewer")
        flow.findings(self.d, T, [{"id": "F1", "severity": "blocking", "file": "a", "line": 1, "text": "bug", "how_to_verify": "x"}])
        self.assertIn("F1", str(self.refused(flow.advance, "draft_pr")))

    def test_draft_pr_needs_pull_requests(self):
        self.to("draft_pr")
        self.refused(flow.advance, "ci")

    def test_ready_only_by_its_own_command(self):
        self.to("ci")
        self.assertIn("ready", str(self.refused(flow.advance, "ready")))

    def test_every_state_change_notifies(self):
        self.to("ci")
        flow.ready(self.d, T)
        stages = [stage for stage, _, _ in self.notified]
        self.assertEqual([s for i, s in enumerate(stages) if i == 0 or stages[i - 1] != s], list(state.STAGES))
        self.assertEqual([e for _, e, _ in self.notified if e], ["ready"])


class EvidenceTest(FlowTestCase):
    def test_bad_test_records(self):
        self.to("tests")
        good = {"criterion": "AC1", "kind": "red", "command": "npm test", "exit_code": 1, "reason": "x"}
        for bad in ({"criterion": "AC9"}, {"kind": "green"}, {"exit_code": 0}, {"reason": ""}, {"command": ""}, {"kind": "already_passing"}):
            self.refused(flow.evidence, [dict(good, **bad)])
        self.assertEqual(self.load()["tests"], {})

    def test_bad_proofs(self):
        self.to("verify")
        self.refused(flow.evidence, [self.proof()])  # the verifier has not worked yet
        self.role("verifier")
        for bad in ({"criterion": "AC9"}, {"repo": "other"}, {"sha": "old"}, {"result": "OK"}, {"check": ""}, {"outcome": ""}):
            self.refused(flow.evidence, [dict(self.proof(), **bad)])
        self.refused(flow.evidence, {"not": "a list"})
        self.assertEqual(self.load()["evidence"], [])

    def test_person_cannot_be_impersonated(self):
        self.to("verify")
        self.role("verifier")
        flow.evidence(self.d, T, [self.proof(by="human")])
        self.assertNotIn("by", self.load()["evidence"][0])

    def test_new_proof_replaces_the_old_one(self):
        self.to("verify")
        self.role("verifier")
        flow.evidence(self.d, T, [self.proof(result="FAIL")])
        flow.evidence(self.d, T, [self.proof()])
        self.assertEqual([e["result"] for e in self.load()["evidence"]], ["PASS"])

    def test_proofs_belong_to_verify(self):
        self.to("code")
        self.refused(flow.evidence, [self.proof()])

    def test_findings_need_the_reviewer(self):
        self.to("review")
        self.refused(flow.findings, [])
        self.role("reviewer")
        self.refused(flow.findings, [{"id": "F1", "severity": "huge", "text": "x"}])
        flow.findings(self.d, T, [])


class FixTest(FlowTestCase):
    def test_three_fixes_allowed_fourth_blocks(self):
        self.to("verify")
        for _ in range(3):
            flow.fix(self.d, T, "code", "x")
        self.assertEqual(self.load()["stage"], "code")
        flow.fix(self.d, T, "code", "x")
        st = self.load()
        self.assertEqual((st["stage"], st["blocked"]["kind"], st["fix_cycles"]), ("blocked", "fix_limit", 3))
        self.assertIn("3", self.notified[-1][2])

    def test_blocked_by_limit_needs_explicit_allowance(self):
        self.to("verify")
        for _ in range(4):
            flow.fix(self.d, T, "code", "x")
        self.assertIn("--allow-more-fixes", str(self.refused(flow.start, "s2")))
        self.assertEqual(self.load()["stage"], "blocked")
        flow.allow_more_fixes(self.d, T)
        self.assertEqual(self.load()["fix_allowance"], 6)
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "code")

    def test_allowance_works_after_cancelling(self):
        self.to("verify")
        for _ in range(4):
            flow.fix(self.d, T, "code", "x")
        flow.cancel(self.d, T)
        self.assertIn("--allow-more-fixes", str(self.refused(flow.start, "s2")))
        flow.allow_more_fixes(self.d, T)
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "code")

    def test_allowance_only_for_the_limit(self):
        self.to("verify")
        self.refused(flow.allow_more_fixes)

    def test_fix_goes_only_back(self):
        self.to("code")
        for stage in ("verify", "start", "ready", "nonsense"):
            self.refused(flow.fix, stage, "x")
        self.assertEqual(self.load()["fix_cycles"], 0)

    def test_fix_makes_old_proof_worthless(self):
        self.to("review")
        flow.fix(self.d, T, "code", "bug")
        self.pass_code((DESKTOP,), "red")
        flow.advance(self.d, T, "verify")
        self.refused(flow.advance, "review")


class RecoveryTest(FlowTestCase):
    """A new run starts from what Git really has."""

    def path(self):
        return str(self.home / "w" / DESKTOP)

    def test_commits_of_people_are_tested_again(self):
        self.to("ci")
        pr = self.load()["repos"][DESKTOP]["pr"]
        self.git.heads[self.path()] = "person"
        out = flow.start(self.d, T, "s2")
        st = self.load()
        self.assertEqual((out["stage"], st["repos"][DESKTOP]["head_sha"], st["fix_cycles"]), ("code", "person", 0))
        self.assertIn("plan", out["next"])
        self.assertIn("plan", self.refused(flow.role_begin, "implementer", DESKTOP).next)
        self.assertIn("plan", self.refused(flow.check, DESKTOP).next)
        self.commands.clear()
        flow.plan(self.d, T, self.plan_file())
        self.assertEqual(self.commands, [(DESKTOP, "npm ci --ignore-scripts")])
        self.assertEqual(self.load()["repos"][DESKTOP]["pr"], pr)
        flow.check(self.d, T, DESKTOP)
        flow.advance(self.d, T, "verify")

    def test_early_stage_stays(self):
        self.to("tests")
        self.git.heads[self.path()] = "person"
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "tests")
        self.assertEqual(self.load()["repos"][DESKTOP]["head_sha"], "person")

    def test_lost_folder_is_prepared_again(self):
        self.to("verify")
        self.git.lost.add(DESKTOP)
        out = flow.start(self.d, T, "s2")
        self.assertEqual(out["stage"], "verify")
        self.assertIn("plan", out["next"])
        self.refused(flow.role_begin, "verifier", DESKTOP)
        flow.plan(self.d, T, self.plan_file())
        self.assertEqual(flow.status(self.d, T)["stage"], "verify")
        flow.role_begin(self.d, T, "verifier", DESKTOP)

    def test_role_in_a_lost_folder_begins_anew(self):
        self.to("code")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.git.lost.add(DESKTOP)
        flow.start(self.d, T, "s2")
        self.assertIsNone(self.load()["repos"][DESKTOP]["role"])

    def test_interrupted_role_goes_on(self):
        self.to("code")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        flow.start(self.d, T, "s2")
        self.assertEqual(flow.status(self.d, T)["repos"][DESKTOP]["role"], "implementer")
        flow.role_end(self.d, T, "implementer", DESKTOP)

    def test_folder_lost_while_waiting_for_an_answer(self):
        self.to("tests")
        flow.clarify(self.d, T, "question", "Which colour?")
        self.git.lost.add(DESKTOP)
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "needs_clarification")
        self.person_types()
        self.assertIn("plan", flow.resolve(self.d, T, {"source": "terminal", "answer": "Red"})["next"])

    def test_own_branches_are_known(self):
        self.to("ci")
        seen = []
        self.github.foreign_work = lambda org, repos, ticket, login, own: seen.append(own) or []
        flow.start(self.d, T, "s2")
        self.assertEqual(seen[0][DESKTOP]["branch"], "feature/TAPLO-1-close-button")
        self.assertEqual(seen[0][DESKTOP]["pr"]["number"], 5)


class SyncTest(FlowTestCase):
    """Brings the ticket branches up to date with GitHub."""

    def test_new_main_is_tested_again(self):
        self.to("ci")
        self.git.merges[(DESKTOP, "origin/main")] = "merged"
        self.commands.clear()
        out = flow.sync(self.d, T)
        st = self.load()
        self.assertEqual((out["changed"], st["stage"], st["fix_cycles"]), ([DESKTOP], "code", 0))
        self.assertEqual(st["repos"][DESKTOP]["head_sha"], "merged")
        self.assertEqual(self.commands, [(DESKTOP, "npm ci --ignore-scripts")])
        flow.check(self.d, T, DESKTOP)

    def test_commits_of_people_come_first(self):
        self.to("ci")
        self.git.merges[(DESKTOP, "origin/feature/TAPLO-1-close-button")] = "with-person"
        self.assertEqual(flow.sync(self.d, T)["changed"], [DESKTOP])
        self.assertEqual(self.load()["repos"][DESKTOP]["head_sha"], "with-person")

    def test_nothing_new(self):
        self.to("ci")
        self.commands.clear()
        out = flow.sync(self.d, T)
        self.assertEqual((out["changed"], out["stage"], self.commands), ([], "ci", []))

    def test_conflict_stops_with_the_exact_step(self):
        self.to("ci")
        self.git.merges[(DESKTOP, "origin/main")] = ["src/a.ts", "src/b.ts"]
        self.refused(flow.sync)
        st = self.load()
        self.assertEqual(st["stage"], "blocked")
        for part in ("src/a.ts, src/b.ts", st["repos"][DESKTOP]["worktree"], "git merge origin/main", "deliver " + T):
            self.assertIn(part, st["blocked"]["reason"])
        self.git.heads[st["repos"][DESKTOP]["worktree"]] = "resolved"
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "code")

    def test_unfinished_work_is_not_touched(self):
        self.to("code")
        self.role("implementer", files={"src/a.ts": "c"})
        self.git.merges[(DESKTOP, "origin/main")] = "merged"
        self.refused(flow.sync)
        self.assertNotEqual(self.load()["repos"][DESKTOP]["head_sha"], "merged")

    def test_running_role_is_not_touched(self):
        self.to("code")
        flow.role_begin(self.d, T, "implementer", DESKTOP)
        self.assertIn("implementer", str(self.refused(flow.sync)))

    def test_there_is_nothing_to_sync_before_the_plan(self):
        flow.start(self.d, T, "s1")
        self.refused(flow.sync)


class PublishTest(FlowTestCase):
    def test_body_has_proofs_and_related_pull_requests(self):
        self.to("draft_pr", (BACKEND, DESKTOP))
        flow.publish(self.d, T, self.bodies(BACKEND, DESKTOP))
        bodies = {c[1]: c[2] for c in self.github.calls if c[0] == "body"}
        self.assertTrue(bodies[DESKTOP].startswith("WHAT taplo-desktop"))
        self.assertIn("| AC1 | Given A, then B | ✅ Verified |", bodies[DESKTOP])
        self.assertIn("https://github.com/o/taplo-backend/pull/5", bodies[DESKTOP])
        self.assertIn("Merge order: taplo-backend → taplo-desktop", bodies[DESKTOP])
        self.assertEqual(self.github.calls[0], ("create", BACKEND, "TAPLO-1: Close button"))

    def test_single_repo_has_no_related_section(self):
        self.to("draft_pr")
        flow.publish(self.d, T, self.bodies())
        self.assertNotIn("Merge order", [c for c in self.github.calls if c[0] == "body"][0][2])

    def test_table_cells_stay_in_one_row_and_mention_nobody(self):
        self.jira.issues[T]["text"] = "x"
        flow.start(self.d, T, "s1")
        criterion = {"id": "AC1", "text": "a | b\nsecond @everyone"}
        self.plan_file_default = self.plan_file(criteria=[criterion])
        flow.plan(self.d, T, self.plan_file_default)
        for step, done in (("tests", "start"), ("code", "tests"), ("verify", "code"), ("review", "verify"), ("draft_pr", "review")):
            getattr(self, "pass_" + done)((DESKTOP,), "red")
            flow.advance(self.d, T, step)
        flow.publish(self.d, T, self.bodies())
        body = [c for c in self.github.calls if c[0] == "body"][0][2]
        row = [line for line in body.splitlines() if line.startswith("| AC1")][0]
        self.assertIn("a \\| b second @<!-- -->everyone", row)

    def test_description_needs_the_skill(self):
        self.to("draft_pr")
        bodies = self.bodies()
        (config.ticket_dir("taplo", T) / ".state.skills").unlink()
        self.assertIn("synterra-dev:pr-description", str(self.refused(flow.publish, bodies)))
        self.assertNotIn("push", [c[0] for c in self.git.calls])

    def test_missing_body_is_refused_before_push(self):
        self.to("draft_pr")
        self.bodies()
        empty = self.home / "empty"
        empty.mkdir()
        self.refused(flow.publish, empty)
        self.assertNotIn("push", [c[0] for c in self.git.calls])

    def test_repo_without_commits_is_refused(self):
        self.to("draft_pr", (BACKEND, DESKTOP))
        st = self.load()
        st["repos"][BACKEND]["base_sha"] = st["repos"][BACKEND]["head_sha"]
        state.save(st)
        self.assertIn(BACKEND, str(self.refused(flow.publish, self.bodies(BACKEND, DESKTOP))))

    def test_requirements_change_before_publish(self):
        self.to("draft_pr")
        self.jira.issues[T]["text"] = "Given A, then C"
        error = self.refused(flow.publish, self.bodies())
        self.assertIn("plan", error.next)
        self.assertNotIn("push", [c[0] for c in self.git.calls])

    def test_parent_change_counts_too(self):
        self.jira.issues[T]["parent"] = "TAPLO-9"
        self.jira.issues["TAPLO-9"] = FakeJira.make("TAPLO-9", "Parent")
        self.to("draft_pr")
        self.jira.issues["TAPLO-9"]["text"] = "Parent changed"
        self.refused(flow.publish, self.bodies())

    def test_own_comment_does_not_change_requirements(self):
        self.to("draft_pr")
        self.jira.issues[T]["updated"] = "u2"
        flow.publish(self.d, T, self.bodies())

    def test_publish_only_at_its_stage(self):
        self.to("review")
        self.refused(flow.publish, self.bodies())

    def test_pull_request_made_ready_by_somebody_returns_to_draft(self):
        self.to("draft_pr")
        flow.publish(self.d, T, self.bodies())
        self.github.prs[DESKTOP]["draft"] = False
        flow.publish(self.d, T, self.bodies())
        self.assertTrue(self.github.prs[DESKTOP]["draft"])

    def test_pull_request_of_someone_else_is_refused(self):
        self.to("draft_pr")
        self.github.prs[DESKTOP] = {"number": 9, "url": "u", "draft": True, "author": "other"}
        self.assertIn("other", str(self.refused(flow.publish, self.bodies())))


class CiTest(FlowTestCase):
    def test_waits_until_finished(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{}, {"checks": "pending"}, {"checks": "pass"}]
        self.assertTrue(flow.ci(self.d, T)["passed"])
        self.assertEqual(self.slept, [30, 30])

    def test_failure_is_reported_at_once(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{"checks": "fail"}]
        out = flow.ci(self.d, T)
        self.assertEqual((out["passed"], out["checks"][DESKTOP]), (False, {"checks": "fail"}))
        self.assertEqual(self.slept, [])

    def test_never_started_ci_times_out(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{}]
        out = flow.ci(self.d, T)
        self.assertEqual((out["passed"], out["timeout"]), (False, True))
        self.assertEqual(sum(self.slept), 30 * 60)

    def test_conflict_with_main_is_not_a_broken_ci(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{}]
        self.github.conflicts = {DESKTOP}
        out = flow.ci(self.d, T)
        self.assertEqual((out["passed"], out["conflicts"], self.slept), (False, [DESKTOP], []))
        self.assertIn("sync", out["next"])

    def test_one_network_failure_while_asking_about_a_conflict(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{}, {"checks": "pass"}]
        def fail(*args):
            raise GithubError("network")
        self.github.conflicting = fail
        self.assertTrue(flow.ci(self.d, T)["passed"])

    def test_infra_retries_are_separate(self):
        self.to("ci")
        flow.ci(self.d, T, retry_infra=True)
        flow.ci(self.d, T, retry_infra=True)
        self.refused(flow.ci, retry_infra=True)
        st = self.load()
        self.assertEqual((st["stage"], st["blocked"]["kind"], st["fix_cycles"]), ("blocked", "infra", 0))
        self.assertEqual([c for c in self.github.calls if c[0] == "rerun"], [("rerun", DESKTOP)] * 2)

    def test_person_restart_gives_new_infra_retries(self):
        self.to("ci")
        for _ in range(2):
            flow.ci(self.d, T, retry_infra=True)
        self.refused(flow.ci, retry_infra=True)
        flow.start(self.d, T, "s2")
        flow.ci(self.d, T, retry_infra=True)


class ReadyTest(FlowTestCase):
    def test_ready_keeps_pr_when_jira_fails(self):
        self.to("ci")
        self.jira.fail_on = {"transition"}
        self.refused(flow.ready)
        st = self.load()
        self.assertEqual((st["stage"], st["jira_synced"]), ("ready", False))
        self.assertFalse(self.github.prs[DESKTOP]["draft"])
        self.jira.fail_on = set()
        before = list(self.github.calls)
        self.assertIn("ready", flow.start(self.d, T, "s2")["next"])
        flow.ready(self.d, T)
        self.assertEqual(self.github.calls, before)
        self.assertTrue(self.load()["jira_synced"])
        self.assertEqual([e for _, e, _ in self.notified if e], ["ready"])

    def test_gate_problem_keeps_the_draft(self):
        self.to("ci")
        self.github.ci[DESKTOP] = [{"checks": "fail"}]
        self.refused(flow.ready)
        self.assertTrue(self.github.prs[DESKTOP]["draft"])
        self.assertEqual(self.load()["stage"], "ci")

    def test_requirements_change_before_ready(self):
        self.to("ci")
        self.jira.issues[T]["text"] = "changed"
        self.refused(flow.ready)
        self.assertTrue(self.github.prs[DESKTOP]["draft"])

    def test_comment_lists_pull_requests_in_merge_order(self):
        self.to("ci", (BACKEND, DESKTOP))
        flow.ready(self.d, T)
        text = [c for c in self.jira.calls if c[0] == "comment"][0][1]
        self.assertLess(text.index("taplo-backend/pull/5"), text.index("taplo-desktop/pull/6"))

    def comments(self):
        return [c for c in self.jira.calls if c[0] == "comment"]

    def test_plan_for_testers_is_posted_after_the_ticket_is_in_review(self):
        self.to("ci")
        out = flow.ready(self.d, T)
        self.assertEqual([c[0] for c in self.jira.calls][-3:], ["transition", "comment", "comment"])
        first, second = self.comments()
        self.assertIn("Ready for review", first[1])
        self.assertEqual([b["type"] for b in second[1]["content"]], ["heading", "table"])
        self.assertEqual(out["test_plan"], "https://jira/browse/TAPLO-1?focusedCommentId=" + self.jira.own[second[3]])

    def test_no_plan_for_testers_keeps_the_draft(self):
        self.to("ci")
        for text in (None, " \n"):
            self.qa_file().unlink() if text is None else self.qa_file().write_text(text)
            error = self.refused(flow.ready)
            self.assertIn("qa-test-plan", error.next)
            self.assertTrue(self.github.prs[DESKTOP]["draft"])
            self.assertEqual((self.load()["stage"], self.comments()), ("ci", []))

    def test_plan_for_testers_needs_the_skill(self):
        self.to("ci")
        (config.ticket_dir("taplo", T) / ".state.skills").unlink()
        self.assertIn("synterra-dev:qa-test-plan", str(self.refused(flow.ready)))
        self.assertTrue(self.github.prs[DESKTOP]["draft"])

    def test_plan_for_testers_that_jira_would_refuse(self):
        self.to("ci")
        self.qa_plan("слово " * 6000)
        self.assertIn("завелик", str(self.refused(flow.ready)))
        self.assertTrue(self.github.prs[DESKTOP]["draft"])

    def test_problems_come_before_the_plan_for_testers(self):
        self.to("ci")
        self.qa_file().unlink()
        self.github.ci[DESKTOP] = [{"checks": "fail"}]
        self.assertNotIn("qa-test-plan", self.refused(flow.ready).next)

    def test_plan_for_testers_is_posted_once(self):
        self.to("ci")
        real, count = self.jira.comment, []

        def fail_second(*args, **kwargs):
            count.append(1)
            if len(count) == 2:
                raise jira_module.JiraError("Jira недоступна")
            return real(*args, **kwargs)

        self.jira.comment = fail_second
        self.refused(flow.ready)
        self.assertFalse(self.load()["jira_synced"])
        flow.start(self.d, T, "s2")
        self.qa_plan("# Same plan in other words")
        flow.ready(self.d, T)
        self.assertEqual(len(self.comments()), 2)
        self.assertTrue(self.load()["jira_synced"])

    def test_old_plan_for_testers_does_not_survive_a_fix(self):
        self.to("ci")
        flow.fix(self.d, T, "code", "bug")
        for step, following in (("code", "verify"), ("verify", "review"), ("review", "draft_pr")):
            getattr(self, "pass_" + step)((DESKTOP,), "red")
            flow.advance(self.d, T, following)
        self.assertTrue(self.qa_file().exists())
        flow.publish(self.d, T, self.bodies())
        self.assertFalse(self.qa_file().exists())

    def test_ticket_closed_by_a_person_is_not_reopened(self):
        self.to("ci")
        self.jira.issues[T].update(done=True, status="10896")
        flow.ready(self.d, T)
        self.assertEqual(self.jira.issues[T]["status"], "10896")

    def test_finished_ticket_has_nothing_to_do(self):
        self.to("ci")
        flow.ready(self.d, T)
        calls = list(self.jira.calls)
        self.assertEqual(flow.start(self.d, T, "s2")["stage"], "ready")
        self.refused(flow.ready)
        self.assertEqual(self.jira.calls, calls)


class ClarifyTest(FlowTestCase):
    def ask(self, kind="question", text="Which colour?"):
        return flow.clarify(self.d, T, kind, text)

    def test_clarify_posts_once(self):
        self.to("tests")
        first = self.ask()
        second = self.ask()
        self.assertEqual(first["comment_id"], second["comment_id"])
        comments = [c for c in self.jira.calls if c[0] == "comment"]
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0][2], {"id": "r", "name": "Rep"})
        self.assertEqual([e for _, e, _ in self.notified if e], ["question"])
        self.assertEqual(self.load()["stage"], "needs_clarification")

    def test_interrupted_question_is_not_asked_twice(self):
        self.to("tests")
        original, state.finish = state.finish, lambda *a: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                self.ask()
        finally:
            state.finish = original
        self.ask(text="Which color, please?")
        self.assertEqual([c[1] for c in self.jira.calls if c[0] == "comment"], ["Which colour?"])

    def test_jira_failure_does_not_stop_silently(self):
        self.to("tests")
        self.jira.fail_on = {"comment"}
        with self.assertRaises(jira_module.JiraError):
            self.ask()
        self.assertEqual(self.load()["stage"], "tests")

    def test_another_question_while_waiting_is_refused(self):
        self.to("tests")
        self.ask()
        self.refused(flow.clarify, "question", "Another?")

    def test_kinds_belong_to_stages(self):
        self.to("tests")
        for kind in ("criteria", "manual_check", "other"):
            self.refused(flow.clarify, kind, "x")
        self.refused(flow.clarify, "question", "  ")

    def test_resume_without_answer_stays_waiting(self):
        self.to("tests")
        self.ask()
        out = flow.start(self.d, T, "s2")
        self.assertEqual((out["stage"], out["answers"]), ("needs_clarification", []))
        self.assertEqual(self.load()["session"], "s2")

    def test_answer_in_jira(self):
        self.to("tests")
        self.ask()
        self.jira.people = [{"id": "50", "author": "Rep", "text": "old"}, {"id": "105", "author": "Rep", "text": "Red"}]
        out = flow.start(self.d, T, "s2")
        self.assertEqual([a["id"] for a in out["answers"]], ["105"])
        self.assertEqual([a["id"] for a in flow.answers(self.d, T)["answers"]], ["105"])
        self.refused(flow.resolve, {"source": "jira", "comment_ids": ["50"], "answer": "old"})
        self.refused(flow.resolve, {"source": "jira", "comment_ids": [], "answer": "Red"})
        flow.resolve(self.d, T, {"source": "jira", "comment_ids": ["105"], "answer": "Red"})
        st = self.load()
        self.assertEqual((st["stage"], st["clarification"]), ("tests", None))
        self.assertEqual((st["decisions"][0]["question"], st["decisions"][0]["answer"]), ("Which colour?", "Red"))

    def test_answer_in_terminal(self):
        self.to("tests")
        self.ask()
        self.person_types()
        self.refused(flow.resolve, {"source": "terminal", "answer": " "})
        self.refused(flow.resolve, {"source": "dream", "answer": "Red"})
        flow.resolve(self.d, T, {"source": "terminal", "answer": "Red"})
        self.assertEqual(self.load()["stage"], "tests")

    def test_model_cannot_answer_for_the_person(self):
        flow.start(self.d, T, "s1")
        self.person_types("a message before the question")
        flow.plan(self.d, T, self.plan_file())
        self.ask()
        answer = {"source": "terminal", "answer": "Red"}
        self.assertIn("термінал", str(self.refused(flow.resolve, answer)))
        for automatic in ("<task-notification>done</task-notification>", "/deliver-ticket TAPLO-1", "", "<agent-message from=x>"):
            self.person_types(automatic)
            self.refused(flow.resolve, answer)
        self.person_types("<pasted_content id=1>\nRed")
        flow.resolve(self.d, T, answer)

    def test_every_question_needs_its_own_answer(self):
        self.to("tests")
        self.ask()
        self.person_types()
        flow.resolve(self.d, T, {"source": "terminal", "answer": "Red"})
        self.ask(text="Which size?")
        self.refused(flow.resolve, {"source": "terminal", "answer": "Big"})

    def test_same_question_again_is_a_new_comment(self):
        self.to("tests")
        self.ask()
        self.person_types()
        flow.resolve(self.d, T, {"source": "terminal", "answer": "Red"})
        self.ask()
        self.assertEqual(len([c for c in self.jira.calls if c[0] == "comment"]), 2)

    def test_resolve_needs_a_question(self):
        self.to("tests")
        self.refused(flow.resolve, {"source": "terminal", "answer": "Red"})

    def test_draft_criteria_at_start(self):
        flow.start(self.d, T, "s1")
        self.ask("criteria", "AC1: ...")
        self.person_types("yes")
        flow.resolve(self.d, T, {"source": "terminal", "answer": "yes"})
        self.assertEqual(self.load()["stage"], "start")

    def test_manual_check_becomes_proof_for_these_commits(self):
        self.to("ci", kind="manual")
        self.ask("manual_check", "Please compare with the design")
        self.assertTrue(self.github.prs[DESKTOP]["draft"])
        self.person_types("ok")
        self.refused(flow.resolve, {"source": "terminal", "answer": "ok", "confirmed": ["AC9"]})
        flow.resolve(self.d, T, {"source": "terminal", "answer": "ok", "confirmed": ["AC1"]})
        self.assertEqual(self.load()["evidence"][0]["by"], "human")
        flow.ready(self.d, T)
        self.assertEqual(self.load()["stage"], "ready")

    def test_confirmation_counts_only_for_manual_criteria(self):
        self.to("ci")
        self.ask("manual_check", "Please check")
        self.person_types("ok")
        self.refused(flow.resolve, {"source": "terminal", "answer": "ok", "confirmed": ["AC1"]})

    def test_rejected_manual_check_is_not_proof(self):
        self.to("ci", kind="manual")
        self.ask("manual_check", "Please compare")
        self.person_types("wrong colour")
        flow.resolve(self.d, T, {"source": "terminal", "answer": "wrong colour", "confirmed": []})
        self.refused(flow.ready)
        flow.fix(self.d, T, "code", "wrong colour")

    def test_ready_pull_request_returns_to_draft(self):
        self.to("ci")
        self.github.prs[DESKTOP]["draft"] = False
        self.ask()
        self.assertTrue(self.github.prs[DESKTOP]["draft"])


class StopTest(FlowTestCase):
    def test_block_and_cancel(self):
        self.to("tests")
        flow.block(self.d, T, "немає доступу")
        self.assertEqual(self.notified[-1], ("blocked", "blocked", "немає доступу"))
        flow.cancel(self.d, T)
        self.assertEqual(self.notified[-1][:2], ("cancelled", "cancelled"))

    def test_stopped_ticket_accepts_no_work(self):
        self.to("tests")
        flow.block(self.d, T, "x")
        for call, args in (
            (flow.plan, (self.plan_file(),)), (flow.role_begin, ("test-author", DESKTOP)), (flow.commit, (DESKTOP, "m")),
            (flow.check, (DESKTOP,)), (flow.evidence, ([],)), (flow.advance, ("code",)), (flow.fix, ("tests", "x")),
            (flow.publish, (self.bodies(),)), (flow.ci, ()), (flow.ready, ()), (flow.clarify, ("question", "x")),
        ):
            self.refused(call, *args)

    def test_unknown_ticket(self):
        self.refused(flow.status)

    def test_unknown_repo(self):
        self.to("code")
        self.refused(flow.check, "taplo-mobile")

    def test_status_reports_failures(self):
        self.to("tests")
        st = self.load()
        st["discord"]["error"] = "Discord відповів 500"
        state.save(st)
        out = flow.status(self.d, T)
        self.assertEqual((out["stage"], out["discord_error"]), ("tests", "Discord відповів 500"))
        self.assertNotIn("before", json.dumps(out))
        self.assertEqual(out["folder"], str(config.ticket_dir("taplo", T)))


class PreflightTest(FlowTestCase):
    def setUp(self):
        super().setUp()
        os.environ["DISCORD_WEBHOOK_URL"] = "https://hook"

    def test_everything_is_fine(self):
        out = flow.preflight(self.d, "taplo")
        self.assertEqual((out["github"], out["jira"], out["warnings"]), ("octocat", "Me", []))
        self.assertIn("taplo-specs", out["clones"])

    def test_discord_only_warns(self):
        os.environ["DISCORD_WEBHOOK_URL"] = ""
        os.environ["PATH"] = str(self.home)
        self.assertEqual(len(flow.preflight(self.d, "taplo")["warnings"]), 1)

    def test_jira_is_required(self):
        def fail():
            raise jira_module.JiraError("401")
        self.jira.me = fail
        with self.assertRaises(jira_module.JiraError):
            flow.preflight(self.d, "taplo")


if __name__ == "__main__":
    unittest.main()
