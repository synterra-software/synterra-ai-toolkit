import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers
from dt import config, hooks, skills, state

T = "TAPLO-1"
DT = 'python3 "/p/scripts/dt.py" '
IMPLEMENTER, TESTER = "deliver-ticket:implementer", "deliver-ticket:test-author"
VERIFIER, REVIEWER = "deliver-ticket:verifier", "deliver-ticket:reviewer"


class HooksTestCase(helpers.HomeTestCase):
    def setUp(self):
        super().setUp()
        os.environ["DELIVER_RUN"] = T
        self.notified = []
        self.ticket_dir = config.ticket_dir("taplo", T)
        self.worktree = self.ticket_dir / "worktrees" / "taplo-desktop"
        (self.worktree / "src").mkdir(parents=True)
        st = state.new("taplo", T, "Title", "u", "s1", "me")
        st["stage"] = "tests"
        st["repos"] = {"taplo-desktop": {"worktree": str(self.worktree), "branch": "b", "pr": None}}
        state.save(st)

    def notify(self, st, event=None, detail=""):
        self.notified.append(event)

    def load(self):
        return state.load("taplo", T)

    def set(self, **fields):
        st = self.load()
        st.update(fields)
        state.save(st)

    def payload(self, **extra):
        return dict({"session_id": "s1", "cwd": str(self.home), "background_tasks": []}, **extra)

    def stop(self, **extra):
        return hooks.on_stop(self.payload(**extra), notify=self.notify)


class OtherSessionTest(HooksTestCase):
    def test_other_sessions_untouched(self):
        other = self.payload(session_id="other", tool_name="Bash", tool_input={"command": "git push origin main"}, error="rate_limit", notification_type="permission_prompt")
        self.assertIsNone(hooks.on_stop(other, notify=self.notify))
        self.assertIsNone(hooks.on_pretool(other))
        hooks.on_stop_failure(other, notify=self.notify)
        hooks.on_notification(other, notify=self.notify)
        self.assertEqual(self.notified, [])

    def test_no_session(self):
        self.assertIsNone(hooks.on_pretool({"tool_name": "Bash", "tool_input": {"command": "git push"}}))


class LauncherTest(HooksTestCase):
    """Only a person starts the work, and only with `deliver`."""

    def agent(self, kind, tool="Agent", session="other"):
        return hooks.on_pretool(self.payload(session_id=session, tool_name=tool, tool_input={"subagent_type": kind}))

    def test_roles_do_not_start_in_other_sessions(self):
        for value in (None, ""):
            os.environ.pop("DELIVER_RUN", None)
            os.environ.update({} if value is None else {"DELIVER_RUN": value})
            for session in ("other", "s1"):
                for kind in (IMPLEMENTER, TESTER, VERIFIER, REVIEWER):
                    for tool in ("Agent", "Task"):
                        reason = self.agent(kind, tool, session)["hookSpecificOutput"]["permissionDecisionReason"]
                        self.assertIn("deliver", reason)

    def test_other_agents_start(self):
        os.environ.pop("DELIVER_RUN")
        for kind in ("Explore", "other:implementer", None):
            self.assertIsNone(self.agent(kind))
        self.assertIsNone(hooks.on_pretool(self.payload(session_id="other", tool_name="Agent")))

    def test_roles_start_inside_deliver(self):
        self.assertIsNone(self.agent(IMPLEMENTER, session="s1"))

    def test_reopened_session_is_not_pushed_to_work(self):
        for value in (None, "TAPLO-2"):
            os.environ.pop("DELIVER_RUN", None)
            os.environ.update({} if value is None else {"DELIVER_RUN": value})
            self.assertIsNone(self.stop())
        self.assertEqual(self.load()["guard"]["returns"], 0)

    def test_reopened_session_keeps_its_limits(self):
        os.environ.pop("DELIVER_RUN")
        self.assertIsNotNone(hooks.on_pretool(self.payload(tool_name="Bash", tool_input={"command": "git push"})))


class StopTest(HooksTestCase):
    def test_stop_returns_to_work(self):
        out = self.stop()
        self.assertEqual(out["decision"], "block")
        self.assertIn("tests", out["reason"])

    def test_stop_allows_background_tasks(self):
        self.assertIsNone(self.stop(background_tasks=[{"type": "subagent", "status": "running"}]))
        self.assertIsNone(self.stop(background_tasks=[{"type": "shell", "status": "running", "command": DT + "ci TAPLO-1"}]))

    def test_server_in_background_is_not_waiting(self):
        for command in ("npm run start:dev", "cd x && npm run dev", "docker compose up", "npx vite", "npm start"):
            out = self.stop(background_tasks=[{"type": "shell", "status": "running", "command": command}])
            self.assertIsNotNone(out, command)
            self.set()

    def test_stop_allows_terminal(self):
        for stage in state.TERMINAL:
            self.set(stage=stage)
            self.assertIsNone(self.stop(), stage)

    def test_fourth_stop_without_progress_blocks_ticket(self):
        for _ in range(3):
            self.assertEqual(self.stop()["decision"], "block")
        self.assertIsNone(self.stop())
        st = self.load()
        self.assertEqual((st["stage"], st["previous_stage"]), ("blocked", "tests"))
        self.assertIn("tests", st["blocked"]["reason"])
        self.assertEqual(self.notified, ["blocked"])

    def test_progress_resets_counter(self):
        for _ in range(3):
            self.stop()
        self.set()
        for _ in range(3):
            self.assertIsNotNone(self.stop())
        self.assertIsNone(self.stop())

    def test_running_command_is_progress(self):
        with state.lock("taplo", T):
            self.assertIsNone(self.stop())


class PretoolTest(HooksTestCase):
    def decide(self, agent, tool, tool_input):
        extra = {"agent_type": agent, "agent_id": "a1"} if agent else {}
        out = hooks.on_pretool(self.payload(tool_name=tool, tool_input=tool_input, **extra))
        if out is None:
            return None
        answer = out["hookSpecificOutput"]
        self.assertEqual((answer["hookEventName"], answer["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertTrue(answer["permissionDecisionReason"])
        return "deny"

    def test_denied(self):
        wt, home = str(self.worktree), str(self.ticket_dir)
        for case in [
            (None, "Bash", {"command": "git push origin main"}),
            (None, "Bash", {"command": "cd x && git -C y push --force"}),
            (None, "Bash", {"command": "git -c a=b --no-pager push"}),
            (None, "Bash", {"command": "bash -c 'git push'"}),
            (None, "Bash", {"command": "git commit -am x"}),
            (None, "Bash", {"command": "git\tmerge origin/main"}),
            (None, "Bash", {"command": "/usr/bin/git push"}),
            (None, "Bash", {"command": "gh pr merge 5"}),
            (None, "Bash", {"command": "gh pr create --fill"}),
            (None, "Bash", {"command": "gh -R o/r pr merge 5"}),
            (None, "Bash", {"command": "gh api -X PUT repos/o/r/pulls/5/merge"}),
            (None, "Bash", {"command": "gh api --method=POST repos/o/r/pulls"}),
            (None, "Bash", {"command": "gh api repos/o/r/issues -f title=x"}),
            (None, "Bash", {"command": "gh api graphql -f query='mutation{}'"}),
            (None, "Bash", {"command": "gh run rerun 5"}),
            (None, "Bash", {"command": "gh repo delete o/r"}),
            (None, "Bash", {"command": "cat .env.production"}),
            (None, "Read", {"file_path": "/x/.env.production"}),
            (None, "Bash", {"command": "claude -p hi"}),
            (None, "Bash", {"command": "cd x && FOO=1 claude --model fable"}),
            (None, "Bash", {"command": "npx claude"}),
            (None, "Bash", {"command": "deliver TAPLO-2"}),
            (None, "Bash", {"command": "npm run knowledge:eval"}),
            (None, "Bash", {"command": "npm run chat:evaluate -- --all"}),
            (None, "Bash", {"command": "curl -X POST https://discord.com/api/webhooks/1/x"}),
            (None, "Bash", {"command": "curl https://synterrasoftware.atlassian.net/rest/api/3/myself"}),
            (None, "Bash", {"command": "security find-generic-password -s jira-api-token -w"}),
            (None, "Bash", {"command": DT + "allow-more-fixes TAPLO-1"}),
            (None, "Bash", {"command": "DELIVER_HOME=/tmp/x " + DT + "status TAPLO-1"}),
            (None, "Bash", {"command": "python3 -c 'from dt import state'"}),
            (None, "Bash", {"command": "echo {} > " + home + "/state.json"}),
            (None, "Write", {"file_path": home + "/state.json"}),
            (None, "Edit", {"file_path": home + "/state.json.bak"}),
            (None, "Edit", {"file_path": wt + "/src/a.ts"}),
            (None, "Write", {"file_path": str(self.home / "taplo" / ".repos" / "x" / "a.ts")}),
            (None, "Write", {"file_path": str(Path.home() / ".claude" / "settings.json")}),
            (None, "NotebookEdit", {"notebook_path": wt + "/src/a.ipynb"}),
            (None, "AskUserQuestion", {"questions": []}),
            (None, "EnterPlanMode", {}),
            (IMPLEMENTER, "Bash", {"command": "supabase db push"}),
            (IMPLEMENTER, "Bash", {"command": "npx supabase functions deploy x"}),
            (IMPLEMENTER, "Bash", {"command": "cd x && eas update --branch production"}),
            (IMPLEMENTER, "Bash", {"command": "npx eas-cli@latest build"}),
            (None, "Bash", {"command": "vercel --prod"}),
            (None, "Bash", {"command": "npm publish"}),
            (None, "Bash", {"command": "docker push x/y"}),
            (None, "mcp__atlassian__transitionJiraIssue", {}),
            (None, "mcp__atlassian__addCommentToJiraIssue", {}),
            (None, "mcp__github__merge_pull_request", {}),
            (None, "mcp__slack__send_message", {}),
            (IMPLEMENTER, "Bash", {"command": "git commit -m x"}),
            (IMPLEMENTER, "Bash", {"command": "gh pr create"}),
            (IMPLEMENTER, "Bash", {"command": DT + "advance TAPLO-1 --to code"}),
            (IMPLEMENTER, "Edit", {"file_path": wt + "/src/a.test.tsx"}),
            (IMPLEMENTER, "Edit", {"file_path": wt + "/src/../src/a.test.tsx"}),
            (IMPLEMENTER, "Write", {"file_path": wt + "/.git"}),
            (IMPLEMENTER, "Write", {"file_path": home + "/plan.json"}),
            (IMPLEMENTER, "Write", {"file_path": str(Path.home() / "x.ts")}),
            (TESTER, "Write", {"file_path": wt + "/src/a.tsx"}),
            (VERIFIER, "Edit", {"file_path": wt + "/src/a.ts"}),
            (REVIEWER, "Write", {"file_path": wt + "/src/a.ts"}),
            ("Explore", "Write", {"file_path": wt + "/src/a.ts"}),
            ("general-purpose", "Write", {"file_path": wt + "/src/a.test.ts"}),
        ]:
            self.assertEqual(self.decide(*case), "deny", case)

    def test_allowed(self):
        wt, home = str(self.worktree), str(self.ticket_dir)
        outside = os.path.join(tempfile.gettempdir(), "notes.txt")
        for case in [
            (IMPLEMENTER, "Edit", {"file_path": wt + "/src/a.ts"}),
            (IMPLEMENTER, "Write", {"file_path": outside}),
            (TESTER, "Write", {"file_path": wt + "/src/a.test.tsx"}),
            (VERIFIER, "Bash", {"command": "npm test"}),
            (REVIEWER, "Bash", {"command": "git diff main...HEAD && git log --grep push && git stash list"}),
            (IMPLEMENTER, "Bash", {"command": "git checkout -- src/a.ts"}),
            (IMPLEMENTER, "Read", {"file_path": wt + "/.env.example"}),
            (None, "Write", {"file_path": home + "/plan.json"}),
            (None, "Write", {"file_path": home + "/bodies/taplo-desktop.md"}),
            (None, "Bash", {"command": "git status"}),
            (None, "Bash", {"command": "ls ~/.claude/plugins/cache/m/deliver-ticket/0.1.0"}),
            (None, "Bash", {"command": DT + "publish TAPLO-1 --bodies " + home + "/bodies"}),
            (None, "Bash", {"command": "gh pr view 5 --json url && gh run view 5 --log-failed && gh pr checks 5"}),
            (None, "Bash", {"command": "gh api repos/o/r/pulls/5/comments"}),
            (None, "Bash", {"command": "npm run security-check; npm run build"}),
            (IMPLEMENTER, "Bash", {"command": "supabase start && docker compose up -d && grep -rn 'eas update' docs"}),
            (None, "Read", {"file_path": "/x/a.ts"}),
            (None, "mcp__figma__get_design_context", {}),
            (None, "mcp__atlassian__getJiraIssue", {}),
        ]:
            self.assertIsNone(self.decide(*case), case)

    def test_question_window_is_never_used(self):
        # An answer given there would not count as a message of the person.
        self.set(stage="needs_clarification", previous_stage="tests")
        self.assertEqual(self.decide(None, "AskUserQuestion", {}), "deny")

    def test_push_stays_denied_after_the_work_stopped(self):
        for stage in state.TERMINAL:
            self.set(stage=stage, previous_stage="tests")
            self.assertEqual(self.decide(None, "Bash", {"command": "git push origin main"}), "deny")

    def test_symlinked_worktree_path_is_resolved(self):
        link = Path(tempfile.mkdtemp()) / "link"
        link.symlink_to(self.worktree)
        self.addCleanup(link.unlink)
        self.assertEqual(self.decide(IMPLEMENTER, "Edit", {"file_path": str(link / "src" / "a.test.ts")}), "deny")
        self.assertIsNone(self.decide(IMPLEMENTER, "Edit", {"file_path": str(link / "src" / "a.ts")}))

    def test_link_out_of_the_worktree_is_denied(self):
        (self.worktree / "out").symlink_to(Path.home())
        self.assertEqual(self.decide(IMPLEMENTER, "Write", {"file_path": str(self.worktree / "out" / "x.ts")}), "deny")

    def test_failure_inside_the_hook_denies(self):
        self.assertEqual(self.decide(None, "Edit", {"file_path": 5}), "deny")
        self.set(project="missing")  # now the only state of this session belongs to a project without settings
        shutil.rmtree(str(config.ticket_dir("taplo", T)))
        self.assertEqual(self.decide(None, "Bash", {"command": "ls"}), "deny")


class SkillsTest(HooksTestCase):
    """A role does nothing before it has loaded the skills of its repository."""

    NAMES = ["software-engineering", "frontend-engineering", "react-engineering", "electron-engineering"]

    def setUp(self):
        super().setUp()
        self.begin("taplo-desktop", "implementer")

    def begin(self, repo, role):
        st = self.load()
        worktree = self.ticket_dir / "worktrees" / repo
        worktree.mkdir(parents=True, exist_ok=True)
        st["repos"][repo] = {"worktree": str(worktree), "branch": "b", "pr": None, "role": {"name": role, "before": {}}}
        state.save(st)

    def call(self, tool, agent="a1", role=IMPLEMENTER, **given):
        extra = {"agent_type": role, "agent_id": agent} if agent else {}
        out = hooks.on_pretool(self.payload(tool_name=tool, tool_input=given, **extra))
        return out and out["hookSpecificOutput"]["permissionDecisionReason"]

    def use(self, *names, agent="a1", role=IMPLEMENTER):
        for name in names:
            self.assertIsNone(self.call("Skill", agent, role, skill="synterra-dev:" + name))

    def test_work_waits_for_every_skill(self):
        path = str(self.worktree / "src" / "a.ts")
        self.use(*self.NAMES[:-1])
        for tool, given in (("Bash", {"command": "ls"}), ("Edit", {"file_path": path}), ("Write", {"file_path": path})):
            reason = self.call(tool, **given)
            self.assertIn("synterra-dev:electron-engineering", reason)
            self.assertNotIn("react", reason)
        self.assertIsNone(self.call("Read", file_path=path))
        self.use(self.NAMES[-1])
        self.assertIsNone(self.call("Bash", command="ls"))
        self.assertIsNone(self.call("Edit", file_path=path))

    def test_limits_stay_after_the_skills(self):
        self.use(*self.NAMES)
        self.assertIn("git push", self.call("Bash", command="git push"))

    def test_each_agent_loads_its_own(self):
        self.use(*self.NAMES)
        self.assertIn("software-engineering", self.call("Bash", agent="a2", command="ls"))

    def test_reviewer_needs_the_review_skill_too(self):
        self.begin("taplo-desktop", "reviewer")
        self.use(*self.NAMES, role=REVIEWER)
        self.assertIn("synterra-dev:pr-review", self.call("Bash", role=REVIEWER, command="git diff"))
        self.use("pr-review", role=REVIEWER)
        self.assertIsNone(self.call("Bash", role=REVIEWER, command="git diff"))

    def test_same_role_in_two_repositories(self):
        self.begin("taplo-backend", "implementer")
        self.use(*self.NAMES)
        self.assertIsNone(self.call("Bash", command="ls"))
        self.use("software-engineering", "backend-engineering", agent="a2")
        self.assertIn("nestjs-engineering", self.call("Bash", agent="a2", command="ls"))

    def test_orchestrator_and_other_agents_are_free(self):
        self.assertIsNone(self.call("Bash", agent=None, command="ls"))
        self.assertIsNone(self.call("Bash", role="Explore", command="ls"))

    def test_skills_of_the_orchestrator_are_remembered(self):
        self.use("pr-description", agent=None)
        self.use("qa-test-plan", agent="a1")
        self.assertEqual(skills.loaded(self.load()), {"synterra-dev:pr-description"})

    def test_finished_role_needs_nothing(self):
        st = self.load()
        st["repos"]["taplo-desktop"]["role"] = {"name": "implementer", "done": {}}
        state.save(st)
        self.assertIsNone(self.call("Bash", command="ls"))

    def test_other_sessions_leave_no_trace(self):
        hooks.on_pretool(self.payload(session_id="other", tool_name="Skill", tool_input={"skill": "synterra-dev:pr-description"}))
        self.assertEqual(skills.loaded(self.load()), set())


class CodeReviewTest(HooksTestCase):
    """Claude Code's own review: only of the ticket's commits, never in the cloud, never posting or fixing."""

    def setUp(self):
        super().setUp()
        st = self.load()
        st["stage"] = "review"
        st["repos"]["taplo-desktop"].update(base_sha="a" * 40, head_sha="b" * 40)
        state.save(st)
        self.good = skills.code_review(self.load(), "taplo-desktop")["args"]

    def call(self, args, skill="code-review", **extra):
        given = {"skill": skill} if args is None else {"skill": skill, "args": args}
        out = hooks.on_pretool(self.payload(tool_name="Skill", tool_input=given, **extra))
        return out and out["hookSpecificOutput"]["permissionDecisionReason"]

    def ran(self):
        return skills.code_review(self.load(), "taplo-desktop")["mark"] in skills.loaded(self.load())

    def test_orchestrator_reviews_the_current_commit(self):
        self.assertFalse(self.ran())
        for args in (self.good, "  " + self.good.replace(" ", "  ") + "\n"):
            self.assertIsNone(self.call(args))
        self.assertTrue(self.ran())

    def test_other_reviews_are_denied(self):
        rest = self.good.split(" ", 1)[1]
        for args in (
            None, "", "ultra", "ultra " + rest, "max " + rest, rest, self.good + " --fix", self.good + " --comment",
            "xhigh", "xhigh 116", self.good.replace("b" * 40, "c" * 40),
        ):
            self.assertIn("code-review", self.call(args), args)
        for skill in ("code-review:code-review", "engineering:code-review", "review", "ultrareview"):
            self.assertIn("code-review", self.call(self.good, skill), skill)
        self.assertFalse(self.ran())

    def test_subagents_do_not_start_it(self):
        for kind in (REVIEWER, "general-purpose"):
            self.assertIn("code-review", self.call(self.good, agent_id="a1", agent_type=kind))
        self.assertFalse(self.ran())

    def test_other_sessions_review_what_they_want(self):
        self.assertIsNone(self.call("ultra", session_id="other"))

    def test_the_team_review_skill_is_not_confused_with_it(self):
        self.assertIsNone(self.call(None, "synterra-dev:pr-review", agent_id="a1", agent_type=REVIEWER))


class PromptTest(HooksTestCase):
    """Only a message a person typed after the question counts as an answer in the terminal."""

    def setUp(self):
        super().setUp()
        self.set(stage="needs_clarification", previous_stage="tests", clarification={"kind": "question", "text": "?", "comment_id": "1"})

    def heard(self, prompt="Red", **extra):
        self.assertIsNone(hooks.on_prompt(self.payload(prompt=prompt, **extra)))
        return bool(self.load()["clarification"].get("heard"))

    def test_message_of_a_person(self):
        self.assertTrue(self.heard())

    def test_automatic_messages(self):
        for prompt in ("<task-notification>x", "<agent-message from=a>", "Another Claude session sent a message:\n<x>", "/deliver-ticket TAPLO-1", "  ", None):
            self.assertFalse(self.heard(prompt), prompt)

    def test_other_session(self):
        self.assertFalse(self.heard(session_id="other"))

    def test_no_question(self):
        self.set(stage="tests", previous_stage=None, clarification=None)
        revision = self.load()["revision"]
        hooks.on_prompt(self.payload(prompt="Hi"))
        self.assertEqual(self.load()["revision"], revision)

    def test_waits_for_a_running_command(self):
        import threading
        lock = state.lock("taplo", T)
        lock.__enter__()
        threading.Timer(0.5, lambda: lock.__exit__(None, None, None)).start()
        self.assertTrue(self.heard())


class PauseTest(HooksTestCase):
    def fail(self, error):
        hooks.on_stop_failure(self.payload(error=error), notify=self.notify)

    def test_limit_failure_notifies_once(self):
        self.fail("rate_limit")
        self.fail("rate_limit")
        self.assertEqual(self.notified, ["pause_limit"])
        self.set()
        self.fail("rate_limit")
        self.assertEqual(self.notified, ["pause_limit", "pause_limit"])

    def test_other_errors(self):
        self.fail("server_error")
        self.assertEqual(self.notified, ["pause_error"])

    def test_stopped_ticket_is_silent(self):
        self.set(stage="ready")
        self.fail("rate_limit")
        hooks.on_notification(self.payload(notification_type="permission_prompt"), notify=self.notify)
        self.assertEqual(self.notified, [])

    def test_fable_limit_is_remembered(self):
        self.fail("rate_limit")
        self.assertFalse((self.home / "fable-limit.json").exists())
        os.environ["DELIVER_MODEL"] = "fable"
        self.fail("server_error")
        self.assertFalse((self.home / "fable-limit.json").exists())
        self.fail("rate_limit")
        self.assertGreater(json.loads((self.home / "fable-limit.json").read_text())["at"], 0)

    def test_permission_prompt_notifies(self):
        hooks.on_notification(self.payload(notification_type="permission_prompt"), notify=self.notify)
        hooks.on_notification(self.payload(notification_type="idle_prompt"), notify=self.notify)
        self.assertEqual(self.notified, ["pause_permission"])

    def test_pause_while_a_command_runs_does_not_touch_its_state(self):
        revision = self.load()["revision"]
        with state.lock("taplo", T):
            self.fail("rate_limit")
        self.assertEqual(self.notified, ["pause_limit"])
        self.assertEqual(self.load()["revision"], revision)


class HookCommandTest(HooksTestCase):
    def run_hook(self, name, stdin):
        result = subprocess.run(
            [sys.executable, str(helpers.PLUGIN / "scripts" / "dt.py"), "hook", name],
            input=stdin.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        return result.returncode, result.stdout.decode(), result.stderr.decode()

    def test_deny(self):
        code, out, err = self.run_hook("pretool", json.dumps(self.payload(tool_name="Bash", tool_input={"command": "git push"})))
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_stop(self):
        code, out, _ = self.run_hook("stop", json.dumps(self.payload()))
        self.assertEqual((code, json.loads(out)["decision"]), (0, "block"))

    def test_silent_when_there_is_nothing_to_say(self):
        for name in ("stop", "pretool", "stopfailure", "notification", "prompt"):
            for stdin in ("", "not json", "[]", "{}", json.dumps({"session_id": "other"})):
                self.assertEqual(self.run_hook(name, stdin), (0, "", ""), (name, stdin))

    def test_hooks_file(self):
        data = json.loads((helpers.PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
        self.assertEqual(set(data), {"Stop", "PreToolUse", "StopFailure", "Notification", "UserPromptSubmit"})
        for event, name in (("UserPromptSubmit", "prompt"), ("Stop", "stop"), ("PreToolUse", "pretool"), ("StopFailure", "stopfailure"), ("Notification", "notification")):
            hook = data[event][0]["hooks"][0]
            self.assertEqual(hook["command"], 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dt.py" hook ' + name)
            self.assertEqual(hook["timeout"], 60)
        import re
        for tool in ("Agent", "Task", "Bash", "Read", "Skill", "Edit", "Write", "NotebookEdit", "AskUserQuestion", "EnterPlanMode", "mcp__x__y"):
            self.assertTrue(re.fullmatch(data["PreToolUse"][0]["matcher"], tool), tool)


if __name__ == "__main__":
    unittest.main()
