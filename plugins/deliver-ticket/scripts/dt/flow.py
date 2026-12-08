"""Commands of the orchestrator. Each one checks the facts, changes the state and tells Discord."""
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple
from urllib.parse import urlsplit

from dt import config, gate, markdown, roles, secrets, skills, state
from dt.github import GithubError
from dt.jira import JiraError

BRANCH_TYPES = ("feature", "bugfix", "hotfix", "chore")
ROLE_STAGE = {"test-author": "tests", "implementer": "code", "verifier": "verify", "reviewer": "review"}
POLL_SECONDS = 30
TEST_PLAN_FILE = "qa-test-plan.md"
COMMENT_LIMIT = 32000  # Jira takes 32767 characters; what it counts is not documented, so the whole document is counted
PREPARE = "виконай plan ще раз із тим самим plan.json: робочі папки треба підготувати заново"
NEXT = state.NEXT


class Refused(Exception):
    """The command was understood, but its conditions are not met."""

    def __init__(self, error: str, next: str = ""):
        super().__init__(error)
        self.next = next


class Deps(NamedTuple):
    jira: Callable[[dict], Any]
    github: Any
    gitops: Any
    notify: Callable[..., None]
    run: Callable[..., Any]
    sleep: Callable[[float], None]


# --- helpers -------------------------------------------------------------------------------------

def _load(ticket: str) -> Tuple[dict, dict]:
    project = config.project_for(ticket)
    st = state.load(project["name"], ticket)
    if st is None:
        raise Refused("Роботу над {} ще не почато".format(ticket), "start")
    return project, st


def _working(ticket: str, *stages: str) -> Tuple[dict, dict]:
    project, st = _load(ticket)
    if st["stage"] in state.TERMINAL:
        raise Refused("Тікет зупинено: " + st["stage"], NEXT[st["stage"]])
    if stages and st["stage"] not in stages:
        raise Refused("Зараз крок {}, а ця команда для {}".format(st["stage"], ", ".join(stages)), NEXT[st["stage"]])
    return project, st


def _save(d: Deps, st: dict, event: Optional[str] = None, detail: str = "") -> None:
    state.save(st)
    before = dict(st["discord"])
    d.notify(st, event, detail)
    if st["discord"] != before:
        state.save(st)


def _block(d: Deps, st: dict, kind: str, reason: str) -> None:
    st["blocked"] = {"kind": kind, "reason": reason}
    state.finish(st, "blocked")
    _save(d, st, "blocked", reason)


def _repo(st: dict, name: str) -> dict:
    if name not in st["repos"]:
        raise Refused("{} не входить у план тікета".format(name), "plan")
    return st["repos"][name]


def _prepared(st: dict, name: str) -> dict:
    box = _repo(st, name)
    if not box["baseline"]:
        raise Refused("Робочу папку {} ще не підготовлено".format(name), PREPARE)
    return box


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parent(jira: Any, issue: dict) -> Optional[dict]:
    return jira.issue(issue["parent"]) if issue["parent"] else None


def _requirements(issue: dict, parent: Optional[dict]) -> dict:
    text = issue["text"] + "\n\0\n" + (parent["text"] if parent else "")
    return {"updated": issue["updated"], "hash": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def _same_requirements(jira: Any, st: dict) -> dict:
    issue = jira.issue(st["ticket"])
    if _requirements(issue, _parent(jira, issue))["hash"] != st["requirements"]["hash"]:
        raise Refused("Опис тікета змінився після початку роботи", "перечитай тікет (status, start) і виконай plan ще раз")
    return issue


def _summary(st: dict) -> dict:
    keys = (
        "stage", "previous_stage", "title", "url", "criteria", "tests", "evidence", "findings", "decisions",
        "merge_order", "fix_cycles", "fix_allowance", "infra_retries", "clarification", "blocked", "jira_synced",
    )
    out = {key: st[key] for key in keys}
    out["key"] = st["ticket"]
    out["folder"] = str(config.ticket_dir(st["project"], st["ticket"]))
    out["repos"] = {
        name: dict(
            {k: repo.get(k) for k in ("branch", "worktree", "base_sha", "head_sha", "pr", "reviewed")},
            role=(repo.get("role") or {}).get("name"),
        )
        for name, repo in st["repos"].items()
    }
    if st["stage"] == "review":
        calls = {name: skills.code_review(st, name) for name in st["repos"]}
        out["code_review"] = {name: {"args": call["args"], "report": call["report"]} for name, call in calls.items()}
    out["discord_error"] = st["discord"]["error"]
    out["next"] = NEXT[st["stage"]]
    if st["stage"] in state.STAGES[1:-1] and not all(repo["baseline"] for repo in st["repos"].values()):
        out["next"] = PREPARE
    if st["stage"] == "ready" and not st["jira_synced"]:
        out["next"] = "PR готові, лишилося оновити Jira: виконай ready ще раз"
    return out


# --- start ---------------------------------------------------------------------------------------

def preflight(d: Deps, name: str) -> dict:
    project = config.load_project(name)
    out = {"github": d.github.login(), "jira": d.jira(project).me()["name"], "warnings": []}  # type: Dict[str, Any]
    if not secrets.discord_webhook():
        out["warnings"].append("Discord не налаштовано: сповіщень не буде")
    out["clones"] = {
        repo: str(d.gitops.ensure_clone(project, repo))
        for repo in list(project["repos"]) + project["context_repos"]
    }
    return out


def start(d: Deps, ticket: str, session: str) -> dict:
    project = config.project_for(ticket)
    if not session:
        raise Refused("Немає id сесії Claude")
    jira = d.jira(project)
    me, login, issue = jira.me(), d.github.login(), jira.issue(ticket)
    st = state.load(project["name"], ticket)
    if st and st["stage"] == "ready":
        if not st["jira_synced"]:
            st["session"] = session
            state.save(st)
        return dict(_summary(st), ticket=issue)
    if issue["done"]:
        raise Refused("Тікет у Jira вже має статус «{}»".format(issue["status_name"]))
    if issue["assignee"] and issue["assignee"]["id"] != me["id"]:
        raise Refused("Тікет призначено на іншу людину: " + issue["assignee"]["name"])
    foreign = d.github.foreign_work(project["github_org"], project["repos"], ticket, login, st["repos"] if st else {})
    if foreign:
        raise Refused("Над тікетом уже хтось працює: " + "; ".join(foreign))

    if st is None:
        st = state.new(project["name"], ticket, issue["title"], issue["url"], session, login)
        st["fix_allowance"] = project["fix_limit"]
    elif st["stage"] == "needs_clarification":
        st["session"] = session
    else:
        stop = st["blocked"] or {}
        if stop.get("kind") == "fix_limit":
            raise Refused(
                "Вичерпано {} виправлень. Дозволити ще може лише людина: deliver {} --allow-more-fixes".format(
                    st["fix_allowance"], ticket
                ),
                "передай людині цю команду й зупинися",
            )
        if stop.get("kind") == "infra":
            st["infra_retries"] = 0
        state.resume(st, session)
    st["title"], st["runner"] = issue["title"], login
    st["discord"].pop("disabled", None)
    _save(d, st)

    waiting = st["stage"] == "needs_clarification"
    if not waiting:
        if not issue["assignee"]:
            jira.assign(ticket, me["id"])
        if issue["status"] not in [t["status"] for t in project["jira"]["transitions"].values()]:
            jira.transition(ticket, "in_progress")
        _reconcile(d, project, st)
    out = dict(_summary(st), ticket=issue, parent=_parent(jira, issue), comments=jira.replies(ticket, "0"))
    if waiting:
        out["answers"] = jira.replies(ticket, st["clarification"]["comment_id"])
    return out


def _adopt(st: dict, name: str, made: dict) -> bool:
    """Takes the repository as Git really has it. An unknown commit has to be tested again."""
    box = st["repos"][name]
    moved = made["head_sha"] != box["head_sha"]
    box.update(worktree=made["worktree"], base_sha=made["base_sha"], head_sha=made["head_sha"])
    if moved or made["created"]:
        box.update(role=None, baseline=False)
    if moved and state.STAGES.index(st["stage"]) > state.STAGES.index("code"):
        state.back(st, "code")
    return moved


def _reconcile(d: Deps, project: dict, st: dict) -> None:
    """Since the last run people may have pushed and folders may have been deleted."""
    for name, box in st["repos"].items():
        _adopt(st, name, d.gitops.ensure_worktree(project, st["ticket"], name, box["branch"]))
    if st["repos"]:
        _save(d, st)


def sync(d: Deps, ticket: str) -> dict:
    """Brings the ticket branches up to date: commits people pushed to them and the newest main."""
    project, st = _working(ticket, *state.STAGES[1:-1])
    for name, box in st["repos"].items():
        if box["role"] and "before" in box["role"]:
            raise Refused("Спершу заверши роль {} у {}".format(box["role"]["name"], name), "role-end")
        if d.gitops.dirty(box["worktree"]):
            raise Refused("У {} є незакомічені зміни".format(name), "commit або поверни ці файли")
    changed = []
    for name, box in st["repos"].items():
        d.gitops.ensure_worktree(project, ticket, name, box["branch"])
        for source in (box["branch"], project["base"]):
            files = d.gitops.merge(box["worktree"], "origin/" + source, "chore: merge " + source)
            if files:
                break
        if _adopt(st, name, d.gitops.ensure_worktree(project, ticket, name, box["branch"])):
            changed.append(name)
        if files:
            folder = box["worktree"].replace(str(Path.home()) + os.sep, "~/", 1)
            reason = (
                "{0}: конфлікт із {1} у файлах {2}. У папці {3} виконайте git merge origin/{1}, розв'яжіть конфлікт, "
                "зробіть коміт і запустіть deliver {4}".format(name, source, ", ".join(files), folder, ticket)
            )
            _block(d, st, "conflict", reason)
            raise Refused(reason, NEXT["blocked"])
    _save(d, st)
    for name, box in st["repos"].items():
        if not box["baseline"]:
            _baseline(d, project, st, name)
    return dict(_summary(st), changed=changed)


# --- plan ----------------------------------------------------------------------------------------

def _check_plan(project: dict, data: Any) -> None:
    def need(condition: Any, text: str) -> None:
        if not condition:
            raise Refused("План: " + text)

    need(isinstance(data, dict), "має бути об'єкт JSON")
    need(data.get("type") in BRANCH_TYPES, "type — один із " + ", ".join(BRANCH_TYPES))
    need(re.match(r"[a-z0-9]+(-[a-z0-9]+)*\Z", _text(data.get("slug"))) and len(data["slug"]) <= 50,
         "slug — малі латинські літери, цифри й дефіси, до 50 символів")
    repos = data.get("repos")
    need(isinstance(repos, list) and repos, "потрібен хоча б один репозиторій")
    need(all(r in project["repos"] for r in repos), "репозиторії лише з " + ", ".join(project["repos"]))
    need(sorted(data.get("merge_order") or []) == sorted(set(repos)), "merge_order — ті самі репозиторії")
    criteria = data.get("criteria")
    need(isinstance(criteria, list) and criteria, "потрібен хоча б один критерій")
    need(all(isinstance(c, dict) and _text(c.get("id")) and _text(c.get("text")) for c in criteria),
         "кожен критерій має id і text")
    need(len({c["id"] for c in criteria}) == len(criteria), "id критеріїв не повторюються")
    where = [c.get("repos", repos if len(repos) == 1 else None) for c in criteria]
    need(all(isinstance(names, list) and names and all(n in repos for n in names) for names in where),
         "кожен критерій має repos: репозиторії з плану, де його реалізують")
    need(all(any(r in names for names in where) for r in repos), "у repos критеріїв має бути кожен репозиторій плану")


def _keep_criteria(st: dict, new: Dict[str, dict], requirements: dict) -> None:
    """Once the work has begun, criteria follow the ticket and people, not the wish for a green result."""
    if st["stage"] == "start":
        return
    gone = [c for c in st["criteria"] if c["id"] not in new or new[c["id"]]["text"] != c["text"]]
    if gone and all(requirements[key] == st["requirements"][key] for key in ("hash", "decisions")):
        raise Refused(
            "Критерії змінює лише людина, а тікет не змінився: " + ", ".join(c["id"] for c in gone),
            "лиши ці критерії без змін; якщо критерій неможливий або неясний — clarify --kind question",
        )
    failed = {(e["criterion"], e["repo"]) for e in st["evidence"] if e["result"] == "FAIL"}
    for criterion in st["criteria"]:
        for repo in criterion["repos"]:
            kept = criterion in gone or repo in new[criterion["id"]]["repos"]
            if not kept and (criterion["id"], repo) in failed:
                raise Refused("{} не виконано в {}, прибрати репозиторій не можна".format(criterion["id"], repo), "fix")
    st["old_criteria"] += [{"id": c["id"], "text": c["text"], "removed": c["id"] not in new} for c in gone]


def _places(criteria: Iterable[dict]) -> Set[Tuple[str, str, str]]:
    return {(c["id"], c["text"], repo) for c in criteria for repo in c["repos"]}


def plan(d: Deps, ticket: str, data: dict) -> dict:
    project, st = _working(ticket)
    _check_plan(project, data)
    for name, repo in list(st["repos"].items()):
        if name not in data["repos"]:
            if repo["pr"] or repo["head_sha"] != repo["base_sha"]:
                raise Refused("{} уже має коміти, прибрати його з плану не можна".format(name))
            del st["repos"][name]

    jira = d.jira(project)
    issue = jira.issue(ticket)
    requirements = dict(_requirements(issue, _parent(jira, issue)), decisions=len(st["decisions"]))
    new = {
        c["id"]: {"id": c["id"], "text": c["text"].strip(), "repos": list(c.get("repos", data["repos"]))}
        for c in data["criteria"]
    }
    _keep_criteria(st, new, requirements)
    before, after = _places(st["criteria"]), _places(new.values())
    valid = {(key, repo) for key, _, repo in before & after}
    texts_changed = {place[:2] for place in before} != {place[:2] for place in after}
    st["criteria"] = list(new.values())
    tests = {key: {r: record for r, record in records.items() if (key, r) in valid} for key, records in st["tests"].items()}
    st["tests"] = {key: records for key, records in tests.items() if records}
    st["evidence"] = [e for e in st["evidence"] if (e["criterion"], e["repo"]) in valid]
    st["merge_order"] = list(data["merge_order"])
    st["requirements"] = requirements
    branches = [repo["branch"] for repo in st["repos"].values()]
    branch = branches[0] if branches else "{}/{}-{}".format(data["type"], ticket, data["slug"])
    if (texts_changed or after - before) and state.STAGES.index(st["stage"]) > state.STAGES.index("tests"):
        state.back(st, "tests")

    for name in data["repos"]:
        box = st["repos"].setdefault(name, {
            "branch": branch, "worktree": None, "base_sha": None, "head_sha": None, "pr": None, "checks": {},
            "reviewed": None, "role": None, "baseline": False,
        })
        if not box["baseline"]:
            _adopt(st, name, d.gitops.ensure_worktree(project, ticket, name, branch))
    _save(d, st)
    for name in data["repos"]:
        if not st["repos"][name]["baseline"]:
            _baseline(d, project, st, name)
    return _summary(st)


def _baseline(d: Deps, project: dict, st: dict, name: str) -> None:
    """Installs dependencies and proves that the checks pass before anything is changed."""
    repo, settings = st["repos"][name], project["repos"][name]
    commands = [settings.get("install", "npm ci")]
    if repo["head_sha"] == repo["base_sha"]:
        commands += settings["checks"]
    clean = not d.gitops.dirty(repo["worktree"])
    for command in commands:
        code, tail = _execute(d, project, st, name, command)
        if code:
            break
    if clean:
        d.gitops.restore(repo["worktree"])  # what the commands rewrote belongs to no role
    if code:
        where = " на {} ще до змін".format(project["base"]) if repo["head_sha"] == repo["base_sha"] else ""
        reason = "{}: команда «{}» не проходить{}".format(name, command, where)
        _block(d, st, "baseline", reason)
        raise Refused(reason + "\n" + tail, NEXT["blocked"])
    repo["baseline"] = True
    state.save(st)


# --- roles and commits ---------------------------------------------------------------------------

def _code_review(st: dict, repo: str) -> str:
    """The report of Claude Code's own review of this very commit."""
    call = skills.code_review(st, repo)
    report = Path(call["report"])
    if call["mark"] not in skills.loaded(st) or not report.is_file() or not report.read_bytes().strip():
        raise Refused(
            "Немає звіту code-review для {} на коміті {}".format(repo, st["repos"][repo]["head_sha"][:7]),
            "Skill code-review з args «{args}»; дочекайся звіту, збережи його без змін у {report} і повтори role-begin".format(**call),
        )
    return call["report"]


def role_begin(d: Deps, ticket: str, role: str, repo: str) -> dict:
    if role not in roles.ROLES:
        raise Refused("Немає такої ролі: " + role)
    project, st = _working(ticket, ROLE_STAGE[role])
    box = _prepared(st, repo)
    given = {"code_review": _code_review(st, repo)} if role == "reviewer" else {}
    opened = box["role"] if box["role"] and "before" in box["role"] else None
    if opened and opened["name"] != role:
        raise Refused("Спершу заверши роль " + opened["name"], "role-end")
    if not opened:
        before = d.gitops.fingerprint(box["worktree"])
        extra = sorted(path for path in before if path != ":head")
        if extra:
            raise Refused(
                "У {} є незакомічені зміни: {}".format(repo, ", ".join(extra)),
                "commit, якщо це робота завершеної ролі; інакше поверни файли: git checkout -- <файл>, а новий видали",
            )
        box["role"] = {"name": role, "before": before}
        state.save(st)
    settings = project["repos"][repo]
    return {
        "role": role, "repo": repo, "worktree": box["worktree"], "base_sha": box["base_sha"], "head_sha": box["head_sha"],
        "skills": skills.for_role(project, role, repo),
        "test_files": settings["tests"], "checks": settings["checks"],
        "criteria": [{"id": c["id"], "text": c["text"]} for c in st["criteria"] if repo in c["repos"]],
        "decisions": st["decisions"],
        **given,
    }


def role_end(d: Deps, ticket: str, role: str, repo: str) -> dict:
    project, st = _working(ticket)
    box = _repo(st, repo)
    opened = box["role"]
    if not opened or "before" not in opened or opened["name"] != role:
        raise Refused("Роль {} не починали в {}".format(role, repo), "role-begin")
    after = d.gitops.fingerprint(box["worktree"])
    bad = roles.violations(role, opened["before"], after, project["repos"][repo]["tests"])
    if bad:
        raise Refused(
            "Роль {} змінила те, чого не може: {}".format(role, ", ".join(bad)),
            "поверни ці файли до попереднього вигляду (git checkout -- <файл> або видали новий) і повтори role-end",
        )
    box["role"] = {"name": role, "done": after}
    state.save(st)
    return {"role": role, "repo": repo, "changed": sorted(p for p in after if p != ":head")}


def commit(d: Deps, ticket: str, repo: str, message: str) -> dict:
    _, st = _working(ticket)
    box = _repo(st, repo)
    if not _text(message):
        raise Refused("Потрібен текст коміту")
    done = (box["role"] or {}).get("done")
    if done is None or d.gitops.fingerprint(box["worktree"]) != done:
        raise Refused("Є зміни, яких не робила завершена роль", "role-end або поверни зайві зміни")
    box["head_sha"] = d.gitops.commit(box["worktree"], message.strip())
    box["role"] = None
    state.save(st)
    return {"repo": repo, "head_sha": box["head_sha"]}


# --- checks --------------------------------------------------------------------------------------

SECRETS = re.compile(r"(JIRA_EMAIL|JIRA_API_TOKEN|DISCORD_WEBHOOK_URL|GH_TOKEN|GITHUB_TOKEN|ANTHROPIC_.*)\Z")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
DATABASE_SCHEMES = {
    "postgres", "postgresql", "redis", "rediss", "bolt", "neo4j", "mysql", "mongodb", "amqp", "amqps", "prisma",
}
DATABASE_HOST = re.compile(r"(REDIS|DB|DATABASE|POSTGRES|PG|NEO4J|SUPABASE).*HOST")


def _execute(d: Deps, project: dict, st: dict, name: str, command: str) -> Tuple[int, str]:
    env = {key: value for key, value in os.environ.items() if not SECRETS.match(key)}
    result = d.run(
        ["/bin/sh", "-c", command], cwd=st["repos"][name]["worktree"], timeout=project["check_timeout_min"] * 60, env=env
    )
    output = (result.out + "\n" + result.err).strip()
    logs = config.ticket_dir(st["project"], st["ticket"]) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "{}-{}.log".format(name, re.sub(r"[^a-z0-9]+", "-", command.lower()).strip("-"))
    log.write_text(output, encoding="utf-8")
    return result.code, "\n".join(output.splitlines()[-40:]) + "\n(увесь вивід: {})".format(log)


def _not_local(name: str, value: str) -> bool:
    scheme = value.partition("://")[0].lower().split("+")[0] if "://" in value else ""
    if scheme in DATABASE_SCHEMES or (scheme and "SUPABASE" in name):
        try:
            return (urlsplit(value).hostname or "") not in LOCAL_HOSTS
        except ValueError:
            return True
    if DATABASE_HOST.search(name) and not scheme:
        return value not in LOCAL_HOSTS
    return bool("SUPABASE" in name and re.search(r"PROJECT|_REF", name))


def _remote_services(worktree: str) -> List[str]:
    """Names of variables that lead to a database outside this computer."""
    pairs = list(os.environ.items())
    for path in sorted(Path(worktree).glob(".env*")):
        if path.name.endswith((".example", ".sample", ".template")):
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*\Z", line)
            if match:
                value = match.group(2)
                quoted = re.match(r"""(["'])(.*?)\1""", value)
                pairs.append((match.group(1), quoted.group(2) if quoted else re.split(r"\s#", value)[0].strip()))
    return sorted({name for name, value in pairs if value and _not_local(name.upper(), value)})


def check(d: Deps, ticket: str, repo: str, e2e: bool = False) -> dict:
    project, st = _working(ticket)
    box, settings = _prepared(st, repo), project["repos"][repo]
    commands = settings["checks"]
    if e2e:
        if "e2e" not in settings:
            raise Refused("У {} немає E2E".format(repo))
        commands = [settings["e2e"]]
        if not (Path(box["worktree"]) / ".env").is_file():
            raise Refused("E2E не запущено, немає .env: критерій лишається UNVERIFIED")
        remote = _remote_services(box["worktree"])
        if remote:
            raise Refused("E2E не запущено, адреси не локальні ({}): критерій лишається UNVERIFIED".format(", ".join(remote)))
    if d.gitops.dirty(box["worktree"]) or d.gitops.head(box["worktree"]) != box["head_sha"]:
        raise Refused("Перевірки належать коміту, а в {} є незакомічені зміни".format(repo), "role-end, commit")
    sha, failed = box["head_sha"], {}
    results = box["checks"].setdefault(sha, {})
    for command in commands:
        results[command], tail = _execute(d, project, st, repo, command)
        if results[command]:
            failed[command] = tail
    state.save(st)
    out = {"repo": repo, "sha": sha, "passed": not failed, "failed": failed}
    if d.gitops.dirty(box["worktree"]):
        out["warning"] = "перевірки змінили файли в репозиторії: поверни їх через git checkout"
    return out


# --- proofs and findings -------------------------------------------------------------------------

def _test_record(st: dict, item: dict) -> None:
    kind, code = item.get("kind"), item.get("exit_code")
    ran = _text(item.get("command")) and isinstance(code, int)
    valid = {
        "red": ran and code != 0 and _text(item.get("reason")),
        "already_passing": ran and code == 0,
        "manual": _text(item.get("reason")),
    }
    if not valid.get(kind):
        raise Refused(
            "{}: red потребує command, ненульовий exit_code і reason; already_passing — command і exit_code 0; "
            "manual — reason".format(item["criterion"])
        )
    records = st["tests"].setdefault(item["criterion"], {})
    records[item["repo"]] = {k: item.get(k) for k in ("kind", "command", "exit_code", "reason")}


def _proof(st: dict, item: dict) -> dict:
    name = item["criterion"]
    box = _repo(st, item["repo"])
    if (box["role"] or {}).get("name") != "verifier" or "done" not in box["role"]:
        raise Refused("{}: у {} ще не працював verifier".format(name, item["repo"]), "role-begin --role verifier")
    if item.get("result") not in ("PASS", "FAIL", "UNVERIFIED"):
        raise Refused(name + ": result — PASS, FAIL або UNVERIFIED")
    if item.get("sha") != box["head_sha"]:
        raise Refused("{}: доказ не для поточного коміту {}".format(name, box["head_sha"]))
    if item["result"] == "PASS" and not (_text(item.get("check")) and _text(item.get("outcome"))):
        raise Refused(name + ": PASS потребує check і outcome")
    return {k: item.get(k, "") for k in ("criterion", "repo", "result", "check", "outcome", "sha", "limitation")}


def evidence(d: Deps, ticket: str, items: list) -> dict:
    """Takes the records of test-author at "tests" and the proofs of verifier at "verify"."""
    _, st = _working(ticket, "tests", "verify")
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise Refused("Потрібен список JSON")
    known = {c["id"]: c["repos"] for c in st["criteria"]}
    entries = []
    for item in items:
        places = known.get(item.get("criterion"))
        if not places:
            raise Refused("Немає такого критерію: {}".format(item.get("criterion")))
        entry = dict(item, repo=item.get("repo") or (places[0] if len(places) == 1 else ""))
        if entry["repo"] not in places:
            raise Refused(
                "{} реалізують у {}, а не в «{}»".format(entry["criterion"], ", ".join(places), entry["repo"]),
                "дай ролі лише критерії з role-begin; якщо бракує репозиторію — додай його критерію через plan",
            )
        entries.append(entry)
    if st["stage"] == "tests":
        for entry in entries:
            _test_record(st, entry)
    else:
        proofs = [_proof(st, entry) for entry in entries]
        replaced = {(p["criterion"], p["repo"]) for p in proofs}
        st["evidence"] = [e for e in st["evidence"] if (e["criterion"], e["repo"]) not in replaced] + proofs
    state.save(st)
    return {"unproven": gate.unproven(st), "tests": sorted(st["tests"])}


def findings(d: Deps, ticket: str, items: list) -> dict:
    _, st = _working(ticket, "review")
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise Refused("Потрібен список JSON")
    for item in items:
        if item.get("severity") not in ("blocking", "minor") or not _text(item.get("id")) or not _text(item.get("text")):
            raise Refused("Зауваження потребує id, text і severity: blocking або minor")
    for name, box in st["repos"].items():
        if (box["role"] or {}).get("name") != "reviewer" or "done" not in box["role"]:
            raise Refused("У {} ще не працював reviewer".format(name), "role-begin --role reviewer")
    for box in st["repos"].values():
        box["reviewed"] = box["head_sha"]
    keys = ("id", "severity", "file", "line", "text", "how_to_verify")
    st["findings"] = [dict({k: item.get(k) for k in keys}, resolved=False) for item in items]
    state.save(st)
    return {"blocking": gate.open_findings(st)}


# --- moving between stages -----------------------------------------------------------------------

def _not_done(d: Deps, project: dict, st: dict) -> List[str]:
    """What still keeps the ticket at its current stage."""
    stage, repos = st["stage"], st["repos"]
    found = [
        "{}: не завершено роль {}".format(name, box["role"]["name"])
        for name, box in repos.items() if box["role"] and "before" in box["role"]
    ]
    if stage == "start":
        if not st["criteria"] or not repos or not all(box["baseline"] for box in repos.values()):
            found.append("план не виконано")
    elif stage == "tests":
        found += [
            "{} ({}): немає запису test-author".format(c["id"], repo)
            for c in st["criteria"] for repo in c["repos"] if repo not in st["tests"].get(c["id"], {})
        ]
    elif stage == "code":
        for name, box in repos.items():
            if d.gitops.dirty(box["worktree"]) or d.gitops.head(box["worktree"]) != box["head_sha"]:
                found.append(name + ": є незакомічені зміни")
            bad = gate.failed_checks(box, project["repos"][name]["checks"])
            if bad:
                found.append("{}: не пройшло для цього коміту: {}".format(name, ", ".join(bad)))
    elif stage == "verify":
        failed = {(e["criterion"], e["repo"]) for e in st["evidence"] if e["result"] == "FAIL"}
        for pair in gate.missing(st):
            if pair in failed or not gate.is_manual(st, *pair):
                found.append("{} ({}): немає PASS для поточного коміту".format(*pair))
    elif stage == "review":
        found += ["{}: критичне зауваження".format(f) for f in gate.open_findings(st)]
        found += [name + ": немає рев'ю поточного коміту" for name, box in repos.items() if box["reviewed"] != box["head_sha"]]
    elif stage == "draft_pr":
        for name, box in repos.items():
            pr = d.github.find_pr(project["github_org"], name, box["branch"]) if box["pr"] else None
            if not pr or pr["head"] != box["head_sha"]:
                found.append(name + ": немає PR з поточним комітом")
    elif stage == "ci":
        found.append("до ready переходить лише команда ready")
    return found


def advance(d: Deps, ticket: str, to: str) -> dict:
    project, st = _working(ticket)
    found = _not_done(d, project, st)
    if found:
        raise Refused("Крок {} не завершено: {}".format(st["stage"], "; ".join(found)), NEXT[st["stage"]])
    state.advance(st, to)
    st["clarification"] = None
    _save(d, st)
    return _summary(st)


def fix(d: Deps, ticket: str, to: str, reason: str) -> dict:
    _, st = _working(ticket)
    if to not in ("tests", "code") or state.STAGES.index(to) > state.STAGES.index(st["stage"]):
        raise Refused("Виправлення повертає лише назад, на tests або code")
    if st["fix_cycles"] >= st["fix_allowance"]:
        _block(d, st, "fix_limit", "після {} виправлень: {}".format(st["fix_cycles"], reason))
        return _summary(st)
    st["fix_cycles"] += 1
    if to != st["stage"]:
        state.back(st, to)
    _save(d, st)
    return _summary(st)


def allow_more_fixes(d: Deps, ticket: str) -> dict:
    """Only a person runs it, from the launcher; a hook keeps Claude away from it."""
    project, st = _load(ticket)
    if (st["blocked"] or {}).get("kind") != "fix_limit":
        raise Refused("Ліміт виправлень не вичерпано")
    st["fix_allowance"] += project["fix_limit"]
    state.resume(st, st["session"])
    state.save(st)
    return _summary(st)


def block(d: Deps, ticket: str, reason: str) -> dict:
    _, st = _working(ticket)
    if not _text(reason):
        raise Refused("Потрібна причина")
    _block(d, st, "other", reason.strip())
    return _summary(st)


def cancel(d: Deps, ticket: str) -> dict:
    _, st = _load(ticket)
    state.finish(st, "cancelled")
    _save(d, st, "cancelled")
    return _summary(st)


def status(d: Deps, ticket: str) -> dict:
    return _summary(_load(ticket)[1])


# --- pull requests and CI ------------------------------------------------------------------------

def _loaded(st: dict, skill: str) -> None:
    if skills.full(skill) not in skills.loaded(st):
        raise Refused("Скіл {} ще не завантажено".format(skills.full(skill)), "завантаж його через Skill, онови текст за ним і повтори")


def _test_plan_path(st: dict) -> Path:
    return config.ticket_dir(st["project"], st["ticket"]) / TEST_PLAN_FILE


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|").replace("@", "@<!-- -->")


def _body(st: dict, own: str, name: str) -> str:
    rows = ["| | Criterion | Result | Proof |", "|---|---|---|---|"]
    unproven = gate.unproven(st)
    for criterion in st["criteria"]:
        proofs = [
            "{} — {} ({} `{}`)".format(_cell(e["check"]), _cell(e["outcome"]), e["repo"], e["sha"][:7])
            for e in st["evidence"] if e["criterion"] == criterion["id"] and criterion["id"] not in unproven
        ]
        result = "✅ Verified" if proofs else "👀 Needs a manual check"
        rows.append("| {} | {} | {} | {} |".format(criterion["id"], _cell(criterion["text"]), result, "<br>".join(proofs)))
    parts = [own.strip(), "## Acceptance criteria\n\n" + "\n".join(rows)]
    if st["old_criteria"]:
        parts.append("## Criteria changed during the work\n\n" + "\n".join(
            "- {} ({}), before: {}".format(c["id"], "removed" if c["removed"] else "reworded", _cell(c["text"]))
            for c in st["old_criteria"]
        ))
    if len(st["repos"]) > 1:
        related = ["- {}: {}".format(r, st["repos"][r]["pr"]["url"]) for r in st["merge_order"] if r != name and st["repos"][r]["pr"]]
        parts.append("## Related pull requests\n\n{}\n\nMerge order: {}".format("\n".join(related), " → ".join(st["merge_order"])))
    return "\n\n".join(parts) + "\n"


def publish(d: Deps, ticket: str, bodies: Path) -> dict:
    project, st = _working(ticket, "draft_pr")
    _loaded(st, skills.PULL_REQUEST)
    org, own = project["github_org"], {}
    for name, box in st["repos"].items():
        path = Path(bodies) / (name + ".md")
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            raise Refused("Немає опису PR: {}".format(path))
        own[name] = path.read_text(encoding="utf-8")
        if box["head_sha"] == box["base_sha"]:
            raise Refused("У {} немає жодного коміту, PR не потрібен".format(name), "прибери репозиторій через plan")
        if d.gitops.dirty(box["worktree"]) or d.gitops.head(box["worktree"]) != box["head_sha"]:
            raise Refused("У {} є незакомічені зміни".format(name))
    _same_requirements(d.jira(project), st)
    login = d.github.login()
    folder = config.ticket_dir(st["project"], ticket) / "bodies"
    folder.mkdir(parents=True, exist_ok=True)

    def write(name: str) -> str:
        target = folder / (name + ".final.md")
        target.write_text(_body(st, own[name], name), encoding="utf-8")
        return str(target)

    for name in st["merge_order"]:
        box = st["repos"][name]
        d.gitops.push(box["worktree"], box["branch"], project["base"], ticket)
        title = "{}: {}".format(ticket, st["title"])
        pr = d.github.ensure_draft(org, name, box["branch"], project["base"], title, write(name))
        if pr["author"] != login:
            raise Refused("PR {} створила інша людина: {}".format(pr["url"], pr["author"]))
        box["pr"] = {"number": pr["number"], "url": pr["url"]}
        state.save(st)
        if not pr["draft"]:
            d.github.to_draft(org, name, pr["number"])
    for name in st["merge_order"]:
        d.github.update_body(org, name, st["repos"][name]["pr"]["number"], write(name))
    if _test_plan_path(st).exists():  # it describes the code before this publication
        _test_plan_path(st).unlink()
    return _summary(st)


def ci(d: Deps, ticket: str, retry_infra: bool = False) -> dict:
    project, st = _working(ticket, "ci")
    org = project["github_org"]
    if retry_infra:
        if st["infra_retries"] >= project["infra_retry_limit"]:
            reason = "CI не працює навіть після {} повторів".format(st["infra_retries"])
            _block(d, st, "infra", reason)
            raise Refused(reason, NEXT["blocked"])
        st["infra_retries"] += 1
        state.save(st)
        for name, box in st["repos"].items():
            d.github.rerun_failed(org, name, box["head_sha"])
        d.sleep(POLL_SECONDS)
    errors, seen = 0, {}  # type: int, Dict[str, Dict[str, str]]
    for _ in range(project["ci_timeout_min"] * 60 // POLL_SECONDS):
        try:
            seen = {}
            for name, box in st["repos"].items():
                current = d.github.checks(org, name, box["pr"]["number"])
                seen[name] = {check: current.get(check, "missing") for check in project["repos"][name]["ci"]}
            conflicts = [
                name for name, checks in seen.items()
                if "missing" in checks.values() and d.github.conflicting(org, name, st["repos"][name]["pr"]["number"])
            ]
            errors = 0
        except GithubError:
            errors += 1
            if errors == 5:
                raise
        else:
            results = [result for checks in seen.values() for result in checks.values()]
            if conflicts:
                return {"passed": False, "timeout": False, "checks": seen, "conflicts": conflicts,
                        "next": "PR конфліктує з {}, тому CI не запускається: sync".format(project["base"])}
            if "fail" in results:
                return {"passed": False, "timeout": False, "checks": seen,
                        "next": "причина в коді чи тестах — fix; збій мережі або GitHub — ci --retry-infra"}
            if all(result == "pass" for result in results):
                return {"passed": True, "timeout": False, "checks": seen, "next": "ready"}
        d.sleep(POLL_SECONDS)
    return {"passed": False, "timeout": True, "checks": seen, "next": "ci --retry-infra або block"}


def _test_plan(st: dict) -> dict:
    _loaded(st, skills.TEST_PLAN)
    path = _test_plan_path(st)
    text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    if not text:
        raise Refused("Немає плану для тестувальника: {}".format(path), "напиши його за скілом {} і повтори ready".format(skills.full(skills.TEST_PLAN)))
    document = markdown.to_adf(text)
    size = len(json.dumps(document, ensure_ascii=False, separators=(",", ":")))
    if size > COMMENT_LIMIT:
        raise Refused("План для тестувальника завеликий для коментаря Jira: {} з {}".format(size, COMMENT_LIMIT), "скороти його й повтори ready")
    return document


def ready(d: Deps, ticket: str) -> dict:
    project, st = _load(ticket)
    jira = d.jira(project)
    if st["stage"] == "ready" and not st["jira_synced"]:
        return _sync_jira(st, jira, _test_plan(st))
    project, st = _working(ticket, "ci")
    _same_requirements(jira, st)
    org, live, prs = project["github_org"], {}, {}
    for name, box in st["repos"].items():
        prs[name] = d.github.find_pr(org, name, box["branch"])
        live[name] = {
            "pr_head": prs[name]["head"] if prs[name] else None,
            "worktree_head": d.gitops.head(box["worktree"]),
            "dirty": d.gitops.dirty(box["worktree"]),
            "ci": d.github.checks(org, name, prs[name]["number"]) if prs[name] else {},
        }
    found = gate.problems(st, project, live)
    if found:
        raise Refused("Ще не готово: " + "; ".join(found), "усунь кожну причину; критерій на око — clarify --kind manual_check")
    test_plan = _test_plan(st)
    for name, pr in prs.items():
        if pr["draft"]:
            d.github.mark_ready(org, name, pr["number"])
    state.advance(st, "ready")
    st["jira_synced"] = False
    _save(d, st, "ready")
    return _sync_jira(st, jira, test_plan)


def _sync_jira(st: dict, jira: Any, test_plan: dict) -> dict:
    urls = [st["repos"][name]["pr"]["url"] for name in st["merge_order"]]
    lines = ["Ready for review:"] + ["- " + url for url in urls]
    if len(urls) > 1:
        lines.append("\nMerge in this order.")
    digest = hashlib.sha256("\n".join(urls).encode("utf-8")).hexdigest()[:6]
    try:
        if not jira.issue(st["ticket"])["done"]:
            jira.transition(st["ticket"], "in_review")
        st["ready_comment"] = jira.comment(st["ticket"], "\n".join(lines), tag="ready-" + digest)
        plan_comment = jira.comment(st["ticket"], test_plan, tag="qa-test-plan-" + digest)
    except JiraError as error:
        raise Refused("PR готові, але Jira не оновлено: {}".format(error), "виконай ready ще раз; якщо знову ні — скажи про це у звіті")
    st["jira_synced"] = True
    state.save(st)
    return dict(_summary(st), test_plan="{}?focusedCommentId={}".format(st["url"], plan_comment))


# --- questions to people -------------------------------------------------------------------------

CLARIFY_STAGES = {"question": state.STAGES[:-1], "criteria": ("start",), "manual_check": ("ci",)}


def clarify(d: Deps, ticket: str, kind: str, text: str) -> dict:
    project, st = _load(ticket)
    if kind not in CLARIFY_STAGES or not _text(text):
        raise Refused("Потрібні текст і вид питання: " + ", ".join(CLARIFY_STAGES))
    asked = st["clarification"]
    if st["stage"] == "needs_clarification":
        if (asked["kind"], asked["text"]) != (kind, text.strip()):
            raise Refused("Уже чекаємо на відповідь", NEXT["needs_clarification"])
        return dict(_summary(st), comment_id=asked["comment_id"])
    project, st = _working(ticket, *CLARIFY_STAGES[kind])
    # A question interrupted halfway is finished with its first wording, so people never see it twice.
    if not asked or asked["kind"] != kind:
        st["clarification"] = asked = {"kind": kind, "text": text.strip(), "comment_id": None}
        state.save(st)
    jira = d.jira(project)
    digest = hashlib.sha256(asked["text"].encode("utf-8")).hexdigest()[:6]
    tag = "{}-{}-{}".format(kind, st["clarify_round"] + 1, digest)
    comment_id = jira.comment(ticket, asked["text"], mention=jira.issue(ticket)["reporter"], tag=tag)
    for name, box in st["repos"].items():
        pr = d.github.find_pr(project["github_org"], name, box["branch"]) if box["pr"] else None
        if pr and not pr["draft"]:
            d.github.to_draft(project["github_org"], name, pr["number"])
    asked["comment_id"] = comment_id
    state.finish(st, "needs_clarification")
    _save(d, st, "question", asked["text"][:300])
    return dict(_summary(st), comment_id=comment_id)


def _asked(ticket: str) -> Tuple[dict, dict]:
    project, st = _load(ticket)
    if st["stage"] != "needs_clarification":
        raise Refused("Зараз немає питання до людини", NEXT[st["stage"]])
    return project, st


def answers(d: Deps, ticket: str) -> dict:
    project, st = _asked(ticket)
    return {"answers": d.jira(project).replies(ticket, st["clarification"]["comment_id"])}


def resolve(d: Deps, ticket: str, data: dict) -> dict:
    """Records what a person decided: {"source": "jira"|"terminal", "comment_ids", "answer", "confirmed"}."""
    project, st = _asked(ticket)
    asked = st["clarification"]
    if not isinstance(data, dict) or not _text(data.get("answer")) or data.get("source") not in ("jira", "terminal"):
        raise Refused("Потрібні answer і source: jira або terminal")
    ids = data.get("comment_ids") or []
    if data["source"] == "terminal" and not asked.get("heard"):
        raise Refused("Після питання людина ще нічого не написала в термінал", NEXT["needs_clarification"])
    if data["source"] == "jira":
        real = {r["id"] for r in d.jira(project).replies(ticket, asked["comment_id"])}
        if not ids or not set(ids) <= real:
            raise Refused("Такої відповіді в Jira немає", "answers")
    confirmed = []  # type: List[Tuple[str, str]]
    for name in data.get("confirmed") or []:
        places = [repo for repo in st["tests"].get(name, {}) if gate.is_manual(st, name, repo)]
        if asked["kind"] != "manual_check" or not places:
            raise Refused("{}: людина підтверджує лише критерії manual після manual_check".format(name))
        confirmed += [(name, repo) for repo in places]
    st["evidence"] = [e for e in st["evidence"] if (e["criterion"], e["repo"]) not in confirmed] + [
        {"criterion": name, "repo": repo, "result": "PASS", "by": "human", "check": "manual check",
         "outcome": data["answer"].strip(), "sha": st["repos"][repo]["head_sha"], "limitation": ""}
        for name, repo in confirmed
    ]
    st["decisions"].append({
        "kind": asked["kind"], "question": asked["text"], "answer": data["answer"].strip(),
        "source": data["source"], "comment_ids": list(ids),
    })
    st["clarification"] = None
    st["clarify_round"] += 1
    state.resume(st, st["session"])
    _save(d, st)
    _reconcile(d, project, st)
    return _summary(st)
