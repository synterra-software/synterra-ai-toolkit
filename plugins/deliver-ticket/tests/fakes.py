"""A whole outside world on this computer: Jira and Discord over HTTP, gh as a program, GitHub as bare repositories.

`kill_after` names an action; the world performs it and then kills the dt.py process that asked for it.
"""
import json
import os
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import helpers
from dt import config, jira as adf, state

TICKET = "TAPLO-1"
DESKTOP, BACKEND = "taplo-desktop", "taplo-backend"
GH = r'''#!{python}
import json, os, signal, subprocess, sys

FAKE = {fake!r}
args = sys.argv[1:]
world_file = os.path.join(FAKE, "github.json")
with open(world_file) as file:
    world = json.load(file)


def option(name):
    return args[args.index(name) + 1] if name in args else None


def finish(action=None):
    with open(world_file, "w") as file:
        json.dump(world, file)
    flag = os.path.join(FAKE, "kill-after")
    if action and os.path.exists(flag) and open(flag).read() == action:
        os.remove(flag)
        os.kill(int(open(os.path.join(FAKE, "pid")).read()), signal.SIGKILL)
    sys.exit(0)


def bare(repo):
    return os.path.join(FAKE, "remote", repo + ".git")


def sha(repo, branch):
    return subprocess.run(["git", "-C", bare(repo), "rev-parse", "refs/heads/" + branch], stdout=subprocess.PIPE).stdout.decode().strip()


def view(pr):
    result = world["ci"].get(pr["repo"], "SUCCESS")
    rollup = [] if result == "NONE" else [
        {{"__typename": "CheckRun", "name": "checks", "status": "COMPLETED", "conclusion": result}}
    ]
    return dict(pr, headRefOid=sha(pr["repo"], pr["headRefName"]), statusCheckRollup=rollup, mergeable="MERGEABLE")


def find(number):
    return [p for p in world["prs"] if str(p["number"]) == number or p["url"] == number][0]


if args[:2] == ["api", "user"]:
    print("octocat")
elif args[0] == "api" and "/branches" in args[2]:
    repo = args[2].split("/branches")[0].split("repos/")[1]
    subprocess.run(["git", "-C", bare(repo), "for-each-ref", "--format=%(refname:short)", "refs/heads"])
elif args[0] == "api" and "/commits/" in args[1]:
    repo, branch = args[1].split("repos/")[1].split("/commits/heads/")
    print(sha(repo, branch), world["authors"].get(branch, "octocat"))
elif args[:2] == ["pr", "list"]:
    print(json.dumps([
        view(p) for p in world["prs"]
        if p["repo"] == option("--repo") and (option("--head") in (None, p["headRefName"])) and (option("--state") == "all" or p["state"] == "OPEN")
    ]))
elif args[:2] == ["pr", "view"]:
    print(json.dumps(view(find(args[2]))))
elif args[:2] == ["pr", "create"]:
    repo, number = option("--repo"), len(world["prs"]) + 1
    url = "https://github.com/{{}}/pull/{{}}".format(repo, number)
    world["prs"].append({{
        "repo": repo, "number": number, "url": url, "isDraft": "--draft" in args, "author": {{"login": "octocat"}}, "state": "OPEN",
        "headRefName": option("--head"), "baseRefName": option("--base"), "title": option("--title"), "body": open(option("--body-file")).read(),
    }})
    print(url)
    sys.stdout.flush()
    finish("pr create")
elif args[:2] == ["pr", "edit"]:
    find(args[2])["body"] = open(option("--body-file")).read()
    finish()
elif args[:2] == ["pr", "ready"]:
    find(args[2])["isDraft"] = "--undo" in args
    world["readied"].append([args[2], "--undo" not in args])
    finish("pr ready")
elif args[:2] == ["run", "list"]:
    print("[]")
else:
    sys.stderr.write("fake gh does not know: " + " ".join(args))
    sys.exit(1)
'''


class World(helpers.HomeTestCase):
    """Base test case; `self.dt(...)` runs the real dt.py against the fake world."""

    def setUp(self):
        super().setUp()
        self.fake = self.home / "world"
        self.fake.mkdir()
        self.user = self.home / "user"
        self.user.mkdir()
        self._git_settings()
        self._serve()
        self._projects()
        for repo in (DESKTOP, BACKEND, "taplo-specs"):
            self._repository(repo)
        (self.fake / "github.json").write_text(json.dumps({"prs": [], "ci": {}, "authors": {}, "readied": []}))
        bin_dir = self.fake / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh").write_text(GH.format(python=sys.executable, fake=str(self.fake)))
        (bin_dir / "gh").chmod(0o755)
        os.environ.update(
            PATH="{}:{}".format(bin_dir, os.environ["PATH"]), DELIVER_RUN=TICKET, CLAUDE_CONFIG_DIR=str(self.home / "claude")
        )

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    # --- GitHub ------------------------------------------------------------------------------

    def _git_settings(self):
        text = (
            "[user]\n name = Test\n email = test@example.com\n[init]\n defaultBranch = main\n"
            '[url "file://{}/"]\n insteadOf = https://github.com/\n'.format(self.fake / "remote")
        )
        (self.user / ".gitconfig").write_text(text)
        os.environ.update(HOME=str(self.user), GIT_CONFIG_GLOBAL=str(self.user / ".gitconfig"), GIT_CONFIG_NOSYSTEM="1")

    def git(self, cwd, *args):
        result = subprocess.run(["git"] + list(args), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return result.stdout.decode().strip()

    def bare(self, repo):
        return self.fake / "remote" / "synterra-software" / (repo + ".git")

    def _repository(self, repo):
        bare = self.bare(repo)
        bare.mkdir(parents=True)
        self.git(bare, "init", "-q", "--bare", "-b", "main")
        seed = self.fake / "seed" / repo
        seed.parent.mkdir(exist_ok=True)
        self.git(self.fake, "clone", "-q", str(bare), str(seed))
        (seed / "src").mkdir()
        (seed / "src" / "a.ts").write_text("old\n")
        (seed / "check.sh").write_text("exit 0\n")
        self.git(seed, "add", "-A")
        self.git(seed, "commit", "-qm", "seed")
        self.git(seed, "push", "-q", "origin", "main")
        hook = bare / "hooks" / "post-receive"
        hook.write_text(
            '#!/bin/sh\nf="{0}/kill-after"\nif [ -f "$f" ] && [ "$(cat "$f")" = push ]; then rm "$f"; kill -9 "$(cat "{0}/pid")"; fi\n'.format(self.fake)
        )
        hook.chmod(0o755)

    def github(self):
        return json.loads((self.fake / "github.json").read_text())

    def set_ci(self, repo, conclusion):
        world = self.github()
        world["ci"]["synterra-software/" + repo] = conclusion
        (self.fake / "github.json").write_text(json.dumps(world))

    def remote_sha(self, repo, branch):
        return self.git(self.bare(repo), "rev-parse", "refs/heads/" + branch)

    # --- Jira and Discord --------------------------------------------------------------------

    def _serve(self):
        world = self
        self.status, self.comments, self.transitions, self.assignee = "1", [], [], None
        self.description = adf.text_to_adf("- Given A, then B")
        self.messages, self.edits, self.discord_status = [], [], 200

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _any(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size).decode()) if size else None
                path = urlsplit(self.path).path
                code, answer, action = (world._discord if path.startswith("/hook") else world._jira)(self.command, path, body)
                world._kill(action)
                raw = json.dumps(answer).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except OSError:
                    pass  # the asking process has just been killed

            do_GET = do_POST = do_PUT = do_PATCH = _any

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:{}".format(self.server.server_port)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        os.environ["DISCORD_WEBHOOK_URL"] = self.url + "/hook"

    def _discord(self, method, path, body):
        if self.discord_status != 200:
            return self.discord_status, {}, None
        if method == "PATCH":
            self.edits.append(body["content"])
            return 200, {"id": path.split("/")[-1]}, None
        self.messages.append(body["content"])
        return 200, {"id": str(len(self.messages))}, None

    def _jira(self, method, path, body):
        path = path.replace("/rest/api/3", "")
        if path == "/myself":
            return 200, {"accountId": "me", "displayName": "Me"}, None
        if path.endswith("/comment"):
            if method == "POST":
                self.comments.append({"id": str(100 + len(self.comments)), "author": {"displayName": "Me"}, "body": body["body"]})
                return 201, {"id": self.comments[-1]["id"]}, "comment"
            return 200, {"comments": self.comments, "total": len(self.comments), "startAt": 0}, None
        if path.endswith("/transitions"):
            self.transitions.append(body["transition"]["id"])
            self.status = {"21": "10895", "3": "10930"}[body["transition"]["id"]]
            return 204, {}, "transition"
        if path.endswith("/assignee"):
            self.assignee = {"accountId": body["accountId"], "displayName": "Me"}
            return 204, {}, None
        return 200, {"key": TICKET, "fields": {
            "summary": "Close button", "description": self.description, "updated": "now", "issuetype": {"name": "Task"},
            "status": {"id": self.status, "name": "x", "statusCategory": {"key": "new"}}, "assignee": self.assignee,
            "reporter": {"accountId": "rep", "displayName": "Rep"}, "parent": None,
        }}, None

    def person_comments(self, text):
        self.comments.append({"id": str(100 + len(self.comments)), "author": {"displayName": "Rep"}, "body": adf.text_to_adf(text)})
        return self.comments[-1]["id"]

    def own_comments(self):
        return [c for c in self.comments if adf.adf_to_text(c["body"]).startswith(adf.MARKER)]

    # --- running dt.py -----------------------------------------------------------------------

    def _projects(self):
        folder = self.fake / "projects"
        folder.mkdir()
        project = json.loads((helpers.PLUGIN / "projects" / "taplo.json").read_text())
        project["jira"]["site"] = self.url
        project["repos"] = {
            name: dict(project["repos"][name], install="true", checks=["sh check.sh"]) for name in (DESKTOP, BACKEND)
        }
        (folder / "taplo.json").write_text(json.dumps(project))
        os.environ["DELIVER_PROJECTS"] = str(folder)

    def kill_after(self, action):
        (self.fake / "kill-after").write_text(action)

    def _kill(self, action):
        flag = self.fake / "kill-after"
        if action and flag.exists() and flag.read_text() == action:
            flag.unlink()
            os.kill(int((self.fake / "pid").read_text()), signal.SIGKILL)

    def process(self, *args, stdin=""):
        script = str(helpers.PLUGIN / "scripts" / "dt.py")
        process = subprocess.Popen(
            [sys.executable, script] + list(args), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        (self.fake / "pid").write_text(str(process.pid))
        out, err = process.communicate(stdin.encode(), timeout=120)
        self.assertEqual(err.decode(), "")
        return process.returncode, out.decode("utf-8")

    def dt(self, command, *args):
        code, out = self.process(command, TICKET, *args)
        return code, json.loads(out) if out else None

    def ok(self, command, *args):
        code, out = self.dt(command, *args)
        self.assertEqual(code, 0, out)
        return out

    def killed(self, command, *args):
        code, _ = self.dt(command, *args)
        self.assertEqual(code, -signal.SIGKILL)

    def hook(self, name, **payload):
        _, out = self.process("hook", name, stdin=json.dumps(dict({"session_id": "s1", "background_tasks": []}, **payload)))
        return json.loads(out) if out else None

    def file(self, name, content):
        path = config.ticket_dir("taplo", TICKET) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content))
        return str(path)

    def load(self):
        return state.load("taplo", TICKET)

    # --- the work of the orchestrator and its subagents ----------------------------------------

    def skill(self, name, **agent):
        answer = self.hook("pretool", session_id=self.load()["session"], tool_name="Skill", tool_input={"skill": "synterra-dev:" + name}, **agent)
        self.assertIsNone(answer)

    def qa_plan(self):
        self.skill("qa-test-plan")
        self.file("qa-test-plan.md", "# TAPLO-1: як перевірити\n\n| ID | Кроки |\n|---|---|\n| TC-01 | **Відкрити** вікно |\n")

    def code_review(self, repo):
        call = self.ok("status")["code_review"][repo]
        answer = self.hook("pretool", session_id=self.load()["session"], tool_name="Skill", tool_input={"skill": "code-review", "args": call["args"]})
        self.assertIsNone(answer)
        self.file(call["report"], "No findings.")

    def role(self, role, repo, files=None):
        if role == "reviewer":
            self.code_review(repo)
        worktree = self.ok("role-begin", "--role", role, "--repo", repo)["worktree"]
        for name, content in (files or {}).items():
            (Path(worktree) / name).write_text(content)
        self.ok("role-end", "--role", role, "--repo", repo)
        if files:
            self.ok("commit", "--repo", repo, "--message", "feat: " + role)

    def go(self, stage, repos=(DESKTOP,)):
        """Walks honestly from the beginning to a stage."""
        self.ok("start", "--session", "s1")
        self.ok("plan", "--file", self.file("plan.json", {
            "type": "feature", "slug": "close-button", "repos": list(repos), "merge_order": list(repos),
            "criteria": [{"id": "AC1", "text": "Given A, then B", "repos": list(repos)}],
        }))
        for current, following in zip(state.STAGES, state.STAGES[1:]):
            if current == stage:
                return
            self.work(current, repos)
            self.ok("advance", "--to", following)

    def work(self, stage, repos):
        if stage == "tests":
            for repo in repos:
                self.role("test-author", repo, {"src/a.test.ts" if repo == DESKTOP else "src/a.spec.ts": "expect(B)\n"})
            self.ok("evidence", "--file", self.file("tests.json", [
                {"criterion": "AC1", "repo": repo, "kind": "red", "command": "npm test", "exit_code": 1, "reason": "no B"} for repo in repos
            ]))
        elif stage == "code":
            for repo in repos:
                self.role("implementer", repo, {"src/a.ts": "new {}\n".format(self.load()["fix_cycles"])})
                self.assertTrue(self.ok("check", "--repo", repo)["passed"])
        elif stage == "verify":
            for repo in repos:
                self.role("verifier", repo)
            heads = {name: box["head_sha"] for name, box in self.load()["repos"].items()}
            self.ok("evidence", "--file", self.file("proofs.json", [
                {"criterion": "AC1", "repo": r, "result": "PASS", "check": "npm test", "outcome": "1 passed", "sha": heads[r], "limitation": ""}
                for r in repos
            ]))
        elif stage == "review":
            for repo in repos:
                self.role("reviewer", repo)
            self.ok("findings", "--file", self.file("findings.json", []))
        elif stage == "draft_pr":
            self.publish(repos)
            self.qa_plan()

    def finish(self, stage, repos=(DESKTOP,)):
        """Walks from a stage to ready."""
        for current, following in zip(state.STAGES, state.STAGES[1:]):
            if state.STAGES.index(current) >= state.STAGES.index(stage) and current != "ci":
                self.work(current, repos)
                self.ok("advance", "--to", following)
        self.assertTrue(self.ok("ci")["passed"])
        self.ok("ready")

    def person_pushes(self, repo, branch, name, text="person\n"):
        seed = self.fake / "seed" / repo
        self.git(seed, "fetch", "-q")
        self.git(seed, "checkout", "-q", branch)
        self.git(seed, "merge", "-q", "--ff-only", "origin/" + branch)
        (seed / name).write_text(text)
        self.git(seed, "add", "-A")
        self.git(seed, "commit", "-qm", "person")
        self.git(seed, "push", "-q", "origin", branch)
        return self.git(seed, "rev-parse", "HEAD")

    def publish(self, repos=(DESKTOP,), run=None):
        self.skill("pr-description")
        for repo in repos:
            self.file("bodies/{}.md".format(repo), "## WHAT\n" + repo)
        return (run or self.ok)("publish", "--bodies", str(config.ticket_dir("taplo", TICKET) / "bodies"))
