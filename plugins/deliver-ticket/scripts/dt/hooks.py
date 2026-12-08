"""Claude Code hooks: keep the run going, keep it inside its limits, report pauses.

They act only in a session whose id is written in a ticket's state; in all others they only keep the roles from
starting. They guard against mistakes of the
agent, not against an attacker: reading a command as text cannot be complete.
"""
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, List, Optional

from dt import config, roles, skills, state

RETURNS = 3
PREFIX = "deliver-ticket:"
# One of them can cost money, post comments or change files, depending on its arguments.
REVIEWS = (skills.CODE_REVIEW, "review", "ultrareview")

# --- what a shell command may not do -------------------------------------------------------------

GIT = re.compile(
    r"""\bgit(?:\s+(?:-[Cc]\s+(?:"[^"]*"|'[^']*'|\S+)|--(?:git-dir|work-tree|namespace)(?:=|\s+)\S+|-{1,2}[\w-]+(?:=\S+)?))*\s+([a-z][a-z-]*)"""
)
GIT_DENIED = {
    "push", "commit", "merge", "rebase", "cherry-pick", "revert", "am", "pull", "reset", "tag", "switch",
    "update-ref", "worktree", "remote", "config", "filter-branch", "send-pack",
}
GH = re.compile(r"\bgh(?:\s+(?:-R|--repo)(?:=|\s+)\S+|\s+-{1,2}[\w-]+)*\s+([a-z][a-z-]*)(?:\s+([a-z][a-z-]*))?([^;&|\n]*)")
GH_ALLOWED = {
    "pr": {"view", "list", "diff", "checks", "status"},
    "run": {"view", "list", "watch"},
    "issue": {"view", "list"},
    "repo": {"view", "list"},
    "workflow": {"view", "list"},
    "auth": {"status"},
}
GH_API_WRITES = re.compile(r"(\s-X|\s--method|\s-f|\s-F|\s--field|\s--raw-field|\s--input)|graphql")
# The place in a command line where a program name stands.
PROGRAM = r"(?:^|[;&|(`\n])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:sudo|exec|nohup|time|npx|command|xargs|env|caffeinate)(?:\s+-\S+)*\s+)*(?:[^\s;&|]*/)?"
DENIED = [
    (re.compile(PROGRAM + r"claude(?=\s|$)"), "інший запуск Claude може коштувати грошей"),
    (re.compile(PROGRAM + r"deliver(?=\s|$)"), "deliver запускає лише людина"),
    (re.compile(PROGRAM + r"security(?=\s|$)"), "Keychain читають лише скрипти плагіна"),
    (
        re.compile(PROGRAM + r"(?:eas(?:-cli(?:@\S+)?)?|vercel|netlify|flyctl|fly|railway|heroku|gcloud|aws|kubectl)(?=\s|$)"),
        "викладає на сервери лише людина",
    ),
    (
        re.compile(PROGRAM + r"(?:supabase\s+(?:db\s+push|functions\s+deploy|link|secrets|config\s+push)|npm\s+publish|docker\s+push)\b"),
        "викладає на сервери лише людина",
    ),
    (re.compile(r"\.env\.prod"), "файли продакшну чіпати не можна"),
    (re.compile(r"state\.json"), "стан змінює лише dt.py; прочитати його — dt.py status"),
    (re.compile(r"allow-more-fixes"), "дозволити нові виправлення може лише людина"),
    (re.compile(r"\bDELIVER_[A-Z_]+="), "налаштування запуску змінювати не можна"),
    (re.compile(r"\b(?:from|import)\s+dt\b"), "користуйся командами dt.py"),
    (
        re.compile(r"\b(?:curl|wget|python3?|node|ruby|perl)\b[\s\S]*(?:atlassian\.net|discord(?:app)?\.com/api)"),
        "Jira і Discord — лише через dt.py",
    ),
]
MCP_WRITES = re.compile(
    r"(?:^|[_-])(?:create|update|edit|add|delete|remove|transition|merge|push|send|post|publish|write|upload|assign"
    r"|close|move|trash|share|schedule|resolve|reply|use)",
    re.IGNORECASE,
)
SERVER = re.compile(
    r"\b(?:npm|yarn|pnpm)\s+(?:run\s+)?(?:start|dev|serve|preview)\b|\bnest start\b|\bexpo start\b|\bvite\b"
    r"|\bdocker[ -]compose\b.*\bup\b|\bsupabase start\b"
)


def _bash(command: str, role: Optional[str], project: dict) -> Optional[str]:
    for match in GIT.finditer(command):
        if match.group(1) in GIT_DENIED:
            return "git {} заборонено: коміт і публікація лише через dt.py commit та dt.py publish".format(match.group(1))
    for match in GH.finditer(command):
        group, action, rest = match.group(1), match.group(2) or "", match.group(3)
        reading = action in GH_ALLOWED.get(group, ()) or group in ("search", "version", "help")
        if group == "api":
            reading = not GH_API_WRITES.search(" {}{}".format(action, rest))
        if not reading:
            return "gh {} {} заборонено: PR і CI лише через dt.py".format(group, action)
    for pattern, reason in DENIED:
        if pattern.search(command):
            return reason
    for script in project.get("forbidden_scripts", []):
        if script in command:
            return "«{}» може коштувати грошей".format(script)
    if role is not None and "dt.py" in command:
        return "dt.py виконує лише оркестратор"
    return None


# --- which files may be written ------------------------------------------------------------------

def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + os.sep)


def _write(raw: str, role: Optional[str], st: dict, project: dict) -> Optional[str]:
    path = os.path.realpath(raw)
    ticket_dir = os.path.realpath(str(config.ticket_dir(st["project"], st["ticket"])))
    for name, repo in st["repos"].items():
        worktree = os.path.realpath(repo["worktree"])
        if _inside(path, worktree):
            rel = os.path.relpath(path, worktree)
            if role is None:
                return "оркестратор не пише код: це робота test-author або implementer"
            if rel.split(os.sep)[0] == ".git":
                return "службові файли Git чіпати не можна"
            if not roles.may_write(role, rel, project["repos"][name]["tests"]):
                return "роль {} не може змінювати {}".format(role, rel)
            return None
    if role is None:
        if _inside(path, ticket_dir) and not _inside(path, os.path.join(ticket_dir, "worktrees")):
            name = os.path.basename(path)
            return "стан змінює лише dt.py" if name.startswith(("state.json", ".state", ".lock")) else None
        return "оркестратор пише лише в папку тікета: " + ticket_dir
    home = os.path.realpath(str(config.home()))
    if not _inside(path, home) and _inside(path, os.path.realpath(tempfile.gettempdir())):
        return None
    return "роль пише лише в робочу папку свого репозиторію"


# --- skills --------------------------------------------------------------------------------------

def _not_loaded(agent: str, role: str, st: dict, project: dict) -> List[str]:
    """Skills the agent still has to load. Which of several open repositories is its own, only its skills tell."""
    have = skills.loaded(st, agent)
    left = [
        [name for name in skills.for_role(project, role, repo) if name not in have]
        for repo, box in st["repos"].items() if (box.get("role") or {}).get("name") == role and "before" in box["role"]
    ]
    return min(left, key=len) if left else []


def _skill(given: dict, who: str, role: Optional[str], st: dict) -> Optional[str]:
    name = (given.get("skill") or "").strip().lstrip("/")
    if name.rpartition(":")[2] not in REVIEWS:
        skills.remember(st, who, name)
        return None
    args = (given.get("args") or "").split()
    for repo in st["repos"] if role is None and name == skills.CODE_REVIEW else ():
        call = skills.code_review(st, repo)
        if args == call["args"].split():
            skills.remember(st, who, call["mark"])
            return None
    return "code-review запускає лише оркестратор на кроці review, точно з тими args, які дає dt.py status"


# --- handlers ------------------------------------------------------------------------------------

def _deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "deliver-ticket: " + reason,
        }
    }


def _judge(payload: dict, st: dict) -> Optional[str]:
    project = config.load_project(st["project"])
    tool, given = payload["tool_name"], payload.get("tool_input") or {}
    role = None  # the orchestrator
    if payload.get("agent_id") or payload.get("agent_type"):
        agent = payload.get("agent_type") or ""
        role = agent[len(PREFIX):] if agent.startswith(PREFIX) else ""  # any other agent only reads
    who = payload.get("agent_id") or payload.get("agent_type") or ""
    if tool == "Skill":
        return _skill(given, who, role, st)
    if role in roles.ROLES and tool in ("Bash", "Edit", "Write", "NotebookEdit"):
        missing = _not_loaded(who, role, st, project)
        if missing:
            return "спершу завантаж через Skill: " + ", ".join(missing)
    if tool == "Bash":
        return _bash(given["command"], role, project)
    if tool == "Read":
        return "файли продакшну читати не можна" if os.path.basename(given["file_path"]).startswith(".env.prod") else None
    if tool in ("Edit", "Write", "NotebookEdit"):
        raw = given.get("file_path") or given["notebook_path"]
        return _write(os.path.join(payload.get("cwd") or os.sep, raw), role, st, project)
    if tool == "AskUserQuestion":
        return "питання про продукт — dt.py clarify; людина відповідає в Jira або звичайним повідомленням у терміналі"
    if tool == "EnterPlanMode":
        return None if st["stage"] in state.TERMINAL else "робота йде без людини; питання про продукт — dt.py clarify"
    if tool.startswith("mcp__"):
        return "зовнішні дії лише через dt.py" if MCP_WRITES.search(tool.split("__")[-1]) else None
    return None


def on_pretool(payload: dict) -> Optional[dict]:
    if str((payload.get("tool_input") or {}).get("subagent_type")).startswith(PREFIX) and not config.launched_for():
        return _deny("ролі працюють лише в deliver, а його запускає тільки людина в терміналі")
    st = state.find_by_session(payload.get("session_id", ""))
    if st is None:
        return None
    try:
        reason = _judge(payload, st)
    except Exception as error:
        reason = "не вдалося перевірити дію ({})".format(type(error).__name__)
    return _deny(reason) if reason else None


def _working(payload: dict) -> Optional[dict]:
    st = state.find_by_session(payload.get("session_id", ""))
    return st if st and st["stage"] not in state.TERMINAL else None


def _notify(st: dict, event: str, detail: str = "") -> None:
    from dt import discord

    discord.notify(st, event, detail)


def _waits(tasks: List[dict]) -> bool:
    for task in tasks:
        command = task.get("command") or ""
        if "dt.py" in command or not SERVER.search(command):
            return True
    return False


def on_prompt(payload: dict) -> None:
    """Remembers that a person really wrote something after the question."""
    prompt = (payload.get("prompt") or "").strip()
    automatic = prompt.startswith(("<", "/", "Another Claude session")) and not prompt.startswith("<pasted_content")
    st = state.find_by_session(payload.get("session_id", ""))
    if not prompt or automatic or st is None or st["stage"] != "needs_clarification":
        return
    for _ in range(50):
        try:
            with state.lock(st["project"], st["ticket"]):
                st = state.load(st["project"], st["ticket"])
                if st["stage"] == "needs_clarification":
                    st["clarification"]["heard"] = True
                    state.save(st)
                return
        except state.StateError:  # a dt command is finishing
            time.sleep(0.2)


def on_stop(payload: dict, notify: Callable[..., None] = _notify) -> Optional[dict]:
    st = _working(payload)
    if st is None or config.launched_for() != st["ticket"] or _waits(payload.get("background_tasks") or []):
        return None
    try:
        with state.lock(st["project"], st["ticket"]):
            guard = st["guard"]
            returns = guard["returns"] + 1 if guard["revision"] == st["revision"] else 1
            if returns > RETURNS:
                reason = "Claude {} рази зупинявся на кроці {} без поступу".format(RETURNS, st["stage"])
                st["blocked"] = {"kind": "stuck", "reason": reason}
                state.finish(st, "blocked")
                state.save(st)
                notify(st, "blocked", reason)
                state.save(st)
                return None
            st["guard"] = {"revision": st["revision"] + 1, "returns": returns}
            state.save(st)
    except state.StateError:
        return None  # a dt command is running, so the work goes on
    return {
        "decision": "block",
        "reason": "Тікет {} ще не завершено. Крок {}: {}. Якщо далі не можна без людини, виконай clarify або block.".format(
            st["ticket"], st["stage"], state.NEXT[st["stage"]]
        ),
    }


def on_stop_failure(payload: dict, notify: Callable[..., None] = _notify) -> None:
    st = _working(payload)
    if st is None:
        return
    error = payload.get("error") or "unknown"
    limit = error in ("rate_limit", "billing_error")
    if error == "rate_limit" and os.environ.get("DELIVER_MODEL") == "fable":
        (config.home() / "fable-limit.json").write_text(json.dumps({"at": int(time.time())}))
    event = "pause_limit" if limit else "pause_error"
    pause = st.get("pause") or {}
    if pause.get("event") == event and pause.get("revision") == st["revision"]:
        return
    notify(st, event, "" if limit else error)
    try:
        with state.lock(st["project"], st["ticket"]):
            st["pause"] = {"event": event, "revision": st["revision"] + 1}
            state.save(st)
    except state.StateError:
        pass  # a running dt command owns the state


def on_notification(payload: dict, notify: Callable[..., None] = _notify) -> None:
    st = _working(payload)
    if st is not None and payload.get("notification_type") == "permission_prompt":
        notify(st, "pause_permission")


HANDLERS = {
    "stop": on_stop, "pretool": on_pretool, "stopfailure": on_stop_failure, "notification": on_notification,
    "prompt": on_prompt,
}


def main(argv: List[str]) -> int:
    """A hook never breaks a session: on any failure it stays silent."""
    try:
        out = HANDLERS[argv[0]](json.loads(sys.stdin.buffer.read().decode("utf-8")))
        if out:
            sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
    except Exception:
        pass
    return 0
