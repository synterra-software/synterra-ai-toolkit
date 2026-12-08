"""Discord updates: one status message per ticket that is edited, plus new messages for important events."""
import json
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Optional, Tuple

from dt import secrets
from dt.state import STAGES

ATTEMPTS = 3
LONGEST_WAIT = 30
LIMIT = 1900
COLUMNS = (("tests", "Тести"), ("code", "Код"), ("verify", "Перевірка"), ("review", "Рев'ю"), ("ci", "CI"))
STOP_SIGNS = {"needs_clarification": "❓", "blocked": "🛑", "cancelled": "🛑"}
EVENTS = {
    "question": ("❓", "потрібна відповідь"),
    "pause_limit": ("⏸", "пауза, вичерпано ліміт Claude"),
    "pause_permission": ("⏸", "Claude чекає на дозвіл у терміналі"),
    "pause_error": ("⏸", "пауза, помилка Claude"),
    "blocked": ("🛑", "зупинено"),
    "cancelled": ("🛑", "скасовано"),
    "ready": ("🎉", "PR готовий до рев'ю"),
}

Answer = Tuple[int, dict, dict]
Send = Callable[[str, str, dict], Answer]


class _Failed(Exception):
    def __init__(self, reason: str, status: int = 0):
        super().__init__(reason)
        self.status = status


def _plain(text: str) -> str:
    return re.sub(r"([\\`*_~|\[\]<])", r"\\\1", " ".join(text.split()))


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _short(repo: str, project: str) -> str:
    prefix = project + "-"
    return repo[len(prefix):] if repo.startswith(prefix) else repo


def status_text(st: dict) -> str:
    stopped = STOP_SIGNS.get(st["stage"])
    position = STAGES.index(st["previous_stage"] or "start" if stopped else st["stage"])
    signs, current_shown = [], False
    for stage, name in COLUMNS:
        if STAGES.index(stage) < position:
            sign = "✅"
        elif not current_shown:
            sign, current_shown = stopped or "⏳", True
        else:
            sign = "▫️"
        signs.append("{} {}".format(sign, name))
    details = [", ".join(_short(repo, st["project"]) for repo in st["repos"])] if st["repos"] else []
    details.append("виправлень: {} з {}".format(st["fix_cycles"], st["fix_allowance"]))
    details.append("оновлено <t:{}:R>".format(st["updated"]))
    details.append(_plain(st["runner"]))
    return "\n".join([
        "{} · {}".format(st["ticket"], _cut(_plain(st["title"]), 200)),
        "   ".join(signs),
        " · ".join(details),
        "<{}>".format(st["url"]),
    ])


def event_text(st: dict, event: str, detail: str = "") -> str:
    sign, text = EVENTS[event]
    lines = ["{} {}: {}".format(sign, st["ticket"], text)]
    if detail:
        lines.append(_cut(detail, 1000))
    lines += ["<{}>".format(repo["pr"]["url"]) for repo in st["repos"].values() if repo.get("pr")]
    lines.append("<{}>".format(st["url"]))
    return "\n".join(lines)


def _http(method: str, url: str, body: dict) -> Answer:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method=method,
        headers={"Content-Type": "application/json", "User-Agent": "deliver-ticket/0.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status, headers, raw = response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        status, headers, raw = error.code, dict(error.headers), error.read()
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}, headers


def _request(send: Send, sleep: Callable[[float], None], method: str, url: str, text: str) -> dict:
    body = {"content": _cut(text, LIMIT), "allowed_mentions": {"parse": []}}
    for attempt in range(1, ATTEMPTS + 1):
        wait, status = 1.0, 0
        try:
            status, parsed, headers = send(method, url, body)
        except Exception as error:  # the address may be inside the message, so only the type is kept
            reason = "Discord недоступний: " + type(error).__name__
        else:
            if 200 <= status < 300:
                return parsed
            reason = "Discord відповів {}".format(status)
            if status == 429:
                wait = float(parsed.get("retry_after") or headers.get("Retry-After") or 1)
            elif status < 500:
                raise _Failed(reason, status)
        if attempt == ATTEMPTS or wait > LONGEST_WAIT:
            raise _Failed(reason, status)
        sleep(wait)
    raise AssertionError("unreachable")


def _url(webhook: str, path: str = "", query: str = "") -> str:
    base, _, own_query = webhook.partition("?")
    joined = "&".join(part for part in (own_query, query) if part)
    return base + path + ("?" + joined if joined else "")


def notify(
    st: dict,
    event: Optional[str] = None,
    detail: str = "",
    send: Optional[Send] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Changes only st["discord"] and never raises: the ticket goes on without Discord."""
    box = st["discord"]
    if box.get("disabled"):
        return
    send = send or _http
    try:
        webhook = secrets.discord_webhook()
    except Exception:
        webhook = None
    if not webhook:
        box["error"] = "Discord: немає адреси webhook"
        return

    def post(text: str) -> str:
        return _request(send, sleep, "POST", _url(webhook, query="wait=true"), text)["id"]

    def show_status() -> None:
        text = status_text(st)
        if box["message_id"]:
            try:
                _request(send, sleep, "PATCH", _url(webhook, "/messages/" + box["message_id"]), text)
                return
            except _Failed as error:
                if error.status != 404:
                    raise
        box["message_id"] = post(text)

    box["error"] = None
    steps = [show_status]
    if event:
        steps.append(lambda: post(event_text(st, event, detail)))
    for step in steps:
        try:
            step()
        except _Failed as error:
            box["error"] = str(error)
            if error.status in (401, 403, 404):
                box["disabled"] = True
                return
        except Exception as error:
            box["error"] = "Discord: " + type(error).__name__


def say(webhook: str, text: str, send: Optional[Send] = None) -> Optional[str]:
    """Posts one separate message; returns the reason of a failure, or None."""
    try:
        _request(send or _http, time.sleep, "POST", _url(webhook, query="wait=true"), text)
    except _Failed as error:
        return str(error)
    except Exception as error:
        return "Discord: " + type(error).__name__
    return None
