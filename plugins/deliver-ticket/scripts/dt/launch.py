"""`deliver TICKET`: picks the model, refuses anything billed outside the subscription, starts Claude Code."""
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from dt import config, discord, flow, proc, secrets, skills, state

FABLE_VERSION = (2, 1, 321)
DAY = 24 * 60 * 60
PAID = re.compile(r"(ANTHROPIC_.*|CLAUDE_CODE_USE_.*)\Z")
# These would override the model and effort fixed for the roles.
ROLE_OVERRIDES = ("CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_EFFORT_LEVEL")
MARK = "installed by deliver-ticket"
USAGE = "Запуск: deliver TAPLO-100 [--allow-more-fixes] | deliver --test-discord | deliver --install"
WRAPPER = '''#!/usr/bin/env python3
# {mark}
import json, os, sys

root = {root!r}
try:
    folder = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    with open(os.path.join(folder, "plugins", "installed_plugins.json")) as file:
        for key, entries in json.load(file)["plugins"].items():
            if key.startswith("deliver-ticket@"):
                root = entries[0]["installPath"]
except Exception:
    pass
script = os.path.join(root, "scripts", "deliver")
os.execv(sys.executable, [sys.executable, script] + sys.argv[1:])
'''

Version = Optional[Tuple[int, ...]]


class Problem(Exception):
    pass


def choose_model(plan: Optional[str], version: Version, fable_limited: bool, allow_fable: bool) -> str:
    """Fable only where the plan includes it; Opus everywhere else."""
    plan = (plan or "").lower()
    included = plan.startswith(("max", "ultra")) or (plan.startswith("team") and allow_fable)
    return "fable" if included and version and version >= FABLE_VERSION and not fable_limited else "opus"


def billing_problems(auth: dict, settings: dict) -> List[str]:
    found = []
    if not auth.get("loggedIn") or auth.get("authMethod") != "claude.ai":
        found.append("Увійдіть у Claude Code через підписку: запустіть claude, далі /login")
    paid = [name for name in settings.get("env") or {} if PAID.match(name)]
    if settings.get("apiKeyHelper"):
        paid.append("apiKeyHelper")
    if paid:
        found.append("У налаштуваннях Claude Code є оплата поза підпискою: " + ", ".join(paid))
    return found


def clean_env(env: Dict[str, str]) -> Dict[str, str]:
    kept = {k: v for k, v in env.items() if not PAID.match(k) and k not in ROLE_OVERRIDES}
    kept["CLAUDE_CODE_DISABLE_FAST_MODE"] = "1"
    return kept


def command(model: str, ticket: str, plugin_dir: Optional[str] = None) -> List[str]:
    out = ["caffeinate", "-i", "claude", "--model", model]
    if model != "opus":
        out += ["--fallback-model", "opus"]
    out += ["--permission-mode", "auto"]
    if plugin_dir:
        out += ["--plugin-dir", plugin_dir]
    return out + ["/deliver-ticket " + ticket]


def _config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _json_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise Problem("Не вдалося прочитати {}".format(path))


def _claude(*args: str) -> str:
    result = proc.run(["claude"] + list(args), timeout=60, env=clean_env(dict(os.environ)))
    if result.code == 127:
        raise Problem("Не знайдено Claude Code (команда claude)")
    return result.out


def _auth() -> dict:
    try:
        return json.loads(_claude("auth", "status"))
    except ValueError:
        return {}


def _version() -> Version:
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", _claude("--version"))
    return tuple(int(part) for part in match.groups()) if match else None


def _fable_limited() -> bool:
    return time.time() - _json_file(config.home() / "fable-limit.json").get("at", 0) < DAY


def _model() -> str:
    auth = _auth()
    problems = billing_problems(auth, _json_file(_config_dir() / "settings.json"))
    if problems:
        raise Problem("\n".join(problems))
    personal, version = config.personal(), _version()
    plan = auth.get("subscriptionType") or personal.get("plan")
    allow = bool(personal.get("allow_fable"))
    model = choose_model(plan, version, _fable_limited(), allow)
    print("Оркестратор: {} (план: {})".format(model.capitalize(), plan or "невідомий"))
    if model == "opus" and choose_model(plan, FABLE_VERSION, _fable_limited(), allow) == "fable":
        print("План включає Fable, але потрібна новіша версія: claude update")
    return model


def _check_skills(project: dict) -> None:
    absent = skills.absent(project)
    if absent:
        raise Problem(
            "Не вистачає скілів Synterra: {}. Виконайте ці команди й запустіть deliver ще раз:\n"
            "claude plugin marketplace update synterra-marketplace\n"
            "claude plugin install synterra-dev@synterra-marketplace\n"
            "claude plugin update synterra-dev@synterra-marketplace\n"
            "claude plugin enable synterra-dev@synterra-marketplace".format(", ".join(absent))
        )


def _at_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def run(ticket: str, more_fixes: bool) -> int:
    settings = config.project_for(ticket)
    if os.environ.get("CLAUDECODE") or not _at_terminal():
        raise Problem("Роботу запускає лише людина. Введіть у терміналі самі: deliver " + ticket)
    project = settings["name"]
    folder = config.ticket_dir(project, ticket)
    folder.mkdir(parents=True, exist_ok=True)
    with open(str(folder / ".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("{} уже виконується на цьому комп'ютері".format(ticket))
        model = _model()
        _check_skills(settings)
        if more_fixes:
            with state.lock(project, ticket):
                flow.allow_more_fixes(None, ticket)
        installed = _json_file(_config_dir() / "plugins" / "installed_plugins.json").get("plugins", {})
        known = any(key.startswith("deliver-ticket@") for key in installed)
        args = command(model, ticket, None if known else str(config.PLUGIN_ROOT))
        if not shutil.which("caffeinate"):
            args = args[2:]
        env = dict(clean_env(dict(os.environ)), DELIVER_RUN=ticket, DELIVER_MODEL=model)
        # Ctrl+C belongs to Claude; a handler (unlike SIG_IGN) is not inherited by it.
        previous = signal.signal(signal.SIGINT, lambda *_: None)
        try:
            return subprocess.call(args, cwd=str(folder.parent), env=env)
        finally:
            signal.signal(signal.SIGINT, previous)


def test_discord(send: Optional[discord.Send] = None) -> Optional[str]:
    """Returns the reason of a failure, or None."""
    webhook = secrets.discord_webhook()
    if not webhook:
        return "Discord: немає адреси webhook"
    return discord.say(webhook, "deliver-ticket: тестове повідомлення", send)


def install() -> str:
    target = Path.home() / ".local" / "bin" / "deliver"
    if target.exists() and MARK not in target.read_text(encoding="utf-8", errors="replace"):
        raise Problem("{} уже існує і належить іншій програмі".format(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(WRAPPER.format(mark=MARK, root=str(config.PLUGIN_ROOT)), encoding="utf-8")
    target.chmod(0o755)
    note = "" if str(target.parent) in os.environ.get("PATH", "").split(os.pathsep) else "\nДодайте {} у PATH".format(target.parent)
    return "Встановлено: {}{}".format(target, note)


def main(argv: List[str]) -> int:
    try:
        if argv == ["--install"]:
            print(install())
            return 0
        if argv == ["--test-discord"]:
            problem = test_discord()
            print(problem or "Повідомлення надіслано")
            return 2 if problem else 0
        if not argv or argv[1:] not in ([], ["--allow-more-fixes"]):
            raise Problem(USAGE)
        return run(argv[0], len(argv) > 1)
    except (Problem, config.ConfigError, flow.Refused, state.StateError) as error:
        print(error)
        return 2
