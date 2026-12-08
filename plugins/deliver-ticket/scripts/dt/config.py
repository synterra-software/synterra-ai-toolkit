"""Project settings shipped with the plugin and the runner's own folder."""
import json
import os
import re
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
TICKET = re.compile(r"([A-Z][A-Z0-9]+)-[1-9][0-9]*\Z")


class ConfigError(Exception):
    pass


def home() -> Path:
    return Path(os.environ.get("DELIVER_HOME") or Path.home() / ".deliver-ticket")


def projects_dir() -> Path:
    return Path(os.environ.get("DELIVER_PROJECTS") or PLUGIN_ROOT / "projects")


def load_project(name: str) -> dict:
    path = projects_dir() / (name + ".json")
    if not path.is_file():
        raise ConfigError("Немає налаштувань проєкту: " + name)
    return json.loads(path.read_text(encoding="utf-8"))


def project_for(ticket: str) -> dict:
    match = TICKET.match(ticket)
    if not match:
        raise ConfigError("Це не ключ тікета: " + repr(ticket))
    for path in sorted(projects_dir().glob("*.json")):
        project = load_project(path.stem)
        if project["jira"]["key"] == match.group(1):
            return project
    raise ConfigError("Немає налаштувань для проєкту Jira " + match.group(1))


def launched_for() -> str:
    """The ticket a person started with `deliver` in this very run, or "". Only then may anything be done."""
    return os.environ.get("DELIVER_RUN") or ""


def ticket_dir(project: str, ticket: str) -> Path:
    return home() / project / ticket


def personal() -> dict:
    path = home() / "config.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
