"""Ticket state: one JSON file, replaced atomically, with the previous copy as a backup."""
import contextlib
import fcntl
import json
import os
import time
from pathlib import Path
from typing import Iterator, Optional

from dt import config

STAGES = ("start", "tests", "code", "verify", "review", "draft_pr", "ci", "ready")
TERMINAL = frozenset({"ready", "needs_clarification", "blocked", "cancelled"})
VERSION = 1
# What the orchestrator does at each stage; also the reminder of the stop guard.
NEXT = {
    "start": "визнач критерії та репозиторії й виконай plan; якщо критеріїв немає — clarify --kind criteria; далі advance --to tests",
    "tests": "test-author пише тести, які падають; role-end, commit, evidence, потім advance --to code",
    "code": "implementer пише код; role-end, commit, check, потім advance --to verify",
    "verify": "verifier доводить кожен критерій; role-end, evidence, потім advance --to review (або fix)",
    "review": "у кожному репозиторії code-review, потім reviewer з його звітом; role-end, findings, потім advance --to draft_pr (або fix)",
    "draft_pr": "завантаж скіл synterra-dev:pr-description, напиши опис PR для кожного репозиторію, publish, потім advance --to ci",
    "ci": "ci; коли все зелене — план для тестувальника за скілом synterra-dev:qa-test-plan і ready (критерій на око — спершу clarify --kind manual_check)",
    "ready": "роботу завершено: дай фінальний звіт",
    "needs_clarification": "чекаємо на відповідь людини: якщо вона є — resolve, якщо ні — скажи про це й зупинися",
    "blocked": "роботу зупинено: поясни людині причину й зупинися",
    "cancelled": "роботу скасовано: зупинися",
}


class StateError(Exception):
    pass


def new(project: str, ticket: str, title: str, url: str, session: str, runner: str) -> dict:
    return {
        "version": VERSION,
        "revision": 0,
        "project": project,
        "ticket": ticket,
        "title": title,
        "url": url,
        "stage": "start",
        "previous_stage": None,
        "session": session,
        "runner": runner,
        "updated": 0,
        "requirements": None,
        "criteria": [],
        "old_criteria": [],
        "tests": {},
        "repos": {},
        "merge_order": [],
        "evidence": [],
        "findings": [],
        "decisions": [],
        "fix_cycles": 0,
        "fix_allowance": 3,
        "infra_retries": 0,
        "clarification": None,
        "clarify_round": 0,
        "blocked": None,
        "discord": {"message_id": None, "error": None},
        "guard": {"revision": 0, "returns": 0},
        "jira_synced": True,
        "ready_comment": None,
    }


def advance(st: dict, to: str) -> None:
    if st["stage"] in TERMINAL:
        raise StateError("Тікет зупинено на кроці " + st["stage"])
    following = STAGES[STAGES.index(st["stage"]) + 1]
    if to != following:
        raise StateError("Після {} іде {}, а не {}".format(st["stage"], following, to))
    st["stage"] = to


def back(st: dict, to: str) -> None:
    if st["stage"] in TERMINAL:
        raise StateError("Тікет зупинено на кроці " + st["stage"])
    if to not in STAGES or STAGES.index(to) >= STAGES.index(st["stage"]):
        raise StateError("З кроку {} не можна повернутися на {}".format(st["stage"], to))
    st["stage"] = to


def finish(st: dict, terminal: str) -> None:
    if terminal not in TERMINAL or terminal == "ready":
        raise StateError("Це не зупинка: " + terminal)
    if st["stage"] == "ready":
        raise StateError("Тікет уже готовий")
    if st["stage"] not in TERMINAL:
        st["previous_stage"] = st["stage"]
    st["stage"] = terminal


def resume(st: dict, session: str) -> None:
    if st["stage"] == "ready":
        raise StateError("Тікет уже готовий")
    if st["stage"] in TERMINAL:
        st["stage"] = st["previous_stage"]
    st["previous_stage"] = None
    st["blocked"] = None
    st["session"] = session


def _path(project: str, ticket: str) -> Path:
    return config.ticket_dir(project, ticket) / "state.json"


def _read(path: Path) -> Optional[dict]:
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) and st.get("version") == VERSION else None


def _write(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)


def load(project: str, ticket: str) -> Optional[dict]:
    path = _path(project, ticket)
    backup = path.with_name("state.json.bak")
    if not path.exists() and not backup.exists():
        return None
    st = _read(path) or _read(backup)
    if st is None:
        raise StateError("Файл стану пошкоджено, резервної копії немає: {}".format(path))
    return st


def save(st: dict) -> None:
    path = _path(st["project"], st["ticket"])
    path.parent.mkdir(parents=True, exist_ok=True)
    if _read(path) is not None:
        _write(path.with_name("state.json.bak"), path.read_text(encoding="utf-8"))
    st["revision"] += 1
    st["updated"] = int(time.time())
    _write(path, json.dumps(st, ensure_ascii=False, indent=2))


def find_by_session(session: str) -> Optional[dict]:
    if not session:
        return None
    for path in config.home().glob("*/*/state.json"):
        try:
            st = load(path.parent.parent.name, path.parent.name)
        except StateError:
            continue
        if st and st["session"] == session:
            return st
    return None


@contextlib.contextmanager
def lock(project: str, ticket: str) -> Iterator[None]:
    """Held by one changing command at a time, so a long one never saves over another's result."""
    path = config.ticket_dir(project, ticket) / ".state.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise StateError("Інша команда dt для {} ще працює".format(ticket))
        yield
