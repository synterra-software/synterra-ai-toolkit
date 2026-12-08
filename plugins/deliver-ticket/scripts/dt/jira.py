"""Jira Cloud client limited to what the plugin may do: read, assign, two transitions, comment."""
import base64
import json
import re
import urllib.error
import urllib.request
from typing import Callable, Dict, List, Optional, Tuple, Union

MARKER = "[deliver-ticket]"
TIMEOUT = 30
FIELDS = "summary,description,issuetype,updated,status,assignee,reporter,parent"

Send = Callable[[str, str, Dict[str, str], Optional[dict]], Tuple[int, dict]]


class JiraError(Exception):
    pass


# --- Atlassian Document Format -------------------------------------------------------------------

def _inline(node: dict) -> str:
    kind, attrs = node.get("type"), node.get("attrs") or {}
    if kind == "text":
        value = node.get("text", "")
        for mark in node.get("marks") or []:
            href = (mark.get("attrs") or {}).get("href")
            if mark.get("type") == "link" and href and href != value:
                value = "{} ({})".format(value, href)
        if any(mark.get("type") == "strike" for mark in node.get("marks") or []):
            value = "~~{}~~".format(value)  # crossed out, so no longer a requirement
        return value
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "emoji", "status", "date"):
        return str(attrs.get("text") or attrs.get("shortName") or attrs.get("timestamp") or "")
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return str(attrs.get("url") or "")
    if kind in ("media", "mediaInline"):
        return "[вкладення]"
    return "".join(_inline(child) for child in node.get("content") or [])


def _blocks(nodes: List[dict]) -> List[str]:
    lines = []  # type: List[str]
    for node in nodes:
        kind, children = node.get("type"), node.get("content") or []
        if kind in ("bulletList", "orderedList", "taskList", "decisionList"):
            first = (node.get("attrs") or {}).get("order") or 1
            for number, item in enumerate(children, first):
                mark = "{}. ".format(number) if kind == "orderedList" else "- "
                inner = item.get("content") or []
                is_inline = kind in ("taskList", "decisionList") and item.get("type") != "taskList"
                body = _inline(item).split("\n") if is_inline else _blocks(inner)
                for index, line in enumerate(body):
                    lines.append((mark if index == 0 else "  ") + line)
        elif kind == "table":
            for row in children:
                cells = [" ".join(_blocks(cell.get("content") or [])) for cell in row.get("content") or []]
                lines.append(" | ".join(cells))
        elif kind == "heading":
            lines.append("#" * ((node.get("attrs") or {}).get("level") or 1) + " " + _inline(node))
        elif kind == "rule":
            lines.append("---")
        elif any(child.get("type") in BLOCKS for child in children):
            lines += _blocks(children)
        else:
            value = _inline(node)
            if value:
                lines += value.split("\n")
    return lines


BLOCKS = {
    "paragraph", "heading", "bulletList", "orderedList", "taskList", "decisionList", "table", "codeBlock",
    "blockquote", "panel", "expand", "nestedExpand", "rule", "mediaSingle", "mediaGroup", "blockCard",
    "embedCard", "layoutSection", "layoutColumn", "bodiedExtension",
}


def adf_to_text(doc: Optional[dict]) -> str:
    return "\n".join(line.rstrip() for line in _blocks((doc or {}).get("content") or []))


def _linked(line: str) -> List[dict]:
    nodes = []
    for part in re.split(r"(https?://[^\s<>()]+)", line):
        if part.startswith(("http://", "https://")):
            nodes.append({"type": "text", "text": part, "marks": [{"type": "link", "attrs": {"href": part}}]})
        elif part:
            nodes.append({"type": "text", "text": part})
    return nodes


def text_to_adf(text: str, mention: Optional[dict] = None) -> dict:
    """Blank lines split paragraphs; lines that start with "- " become a bullet list."""
    content = []  # type: List[dict]
    for chunk in re.split(r"\n\s*\n", text.strip()):
        group = []  # type: List[dict]
        items = []  # type: List[dict]

        def close() -> None:
            if group:
                content.append({"type": "paragraph", "content": list(group)})
                group.clear()
            if items:
                content.append({"type": "bulletList", "content": list(items)})
                items.clear()

        for line in chunk.split("\n"):
            if line.startswith("- "):
                if group:
                    close()
                paragraph = {"type": "paragraph", "content": _linked(line[2:].strip())}
                items.append({"type": "listItem", "content": [paragraph]})
            elif line.strip():
                if items:
                    close()
                if group:
                    group.append({"type": "hardBreak"})
                group += _linked(line.strip())
        close()
    if mention:
        node = {"type": "mention", "attrs": {"id": mention["id"], "text": "@" + mention["name"]}}
        if content and content[0]["type"] == "paragraph":
            content[0]["content"][:0] = [node, {"type": "text", "text": " "}]
        else:
            content.insert(0, {"type": "paragraph", "content": [node]})
    return {"type": "doc", "version": 1, "content": content}


# --- REST client ---------------------------------------------------------------------------------

def _http(method: str, url: str, headers: Dict[str, str], body: Optional[dict]) -> Tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


class Jira:
    def __init__(self, project: dict, email: str, token: str, send: Optional[Send] = None):
        self._site = project["jira"]["site"]
        self._transitions = project["jira"]["transitions"]
        self._token = token
        self._send = send or _http
        basic = base64.b64encode("{}:{}".format(email, token).encode("utf-8")).decode("ascii")
        self._headers = {
            "Authorization": "Basic " + basic,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _call(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        try:
            status, parsed = self._send(method, self._site + "/rest/api/3" + path, self._headers, body)
        except Exception as error:
            raise JiraError("Jira недоступна: " + type(error).__name__) from None
        if not 200 <= status < 300:
            details = list(parsed.get("errorMessages") or []) + list((parsed.get("errors") or {}).values())
            text = "; ".join(str(d) for d in details).replace(self._token, "***")
            raise JiraError("Jira відповіла {} на {} {}{}".format(status, method, path, ": " + text if text else ""))
        return parsed

    @staticmethod
    def _person(raw: Optional[dict]) -> Optional[dict]:
        return {"id": raw["accountId"], "name": raw.get("displayName", "")} if raw else None

    def me(self) -> dict:
        raw = self._call("GET", "/myself")
        if "accountId" not in raw:
            raise JiraError("Jira не повернула акаунт")
        return self._person(raw)

    def issue(self, key: str) -> dict:
        raw = self._call("GET", "/issue/{}?fields={}".format(key, FIELDS))
        try:
            fields = raw["fields"]
            status = fields["status"]
            return {
                "key": raw["key"],
                "title": fields["summary"],
                "type": fields["issuetype"]["name"],
                "text": adf_to_text(fields.get("description")),
                "updated": fields["updated"],
                "status": status["id"],
                "status_name": status.get("name", ""),
                "done": (status.get("statusCategory") or {}).get("key") == "done",
                "assignee": self._person(fields.get("assignee")),
                "reporter": self._person(fields.get("reporter")),
                "parent": (fields.get("parent") or {}).get("key"),
                "url": "{}/browse/{}".format(self._site, raw["key"]),
            }
        except (KeyError, TypeError):
            raise JiraError("Jira повернула неповний тікет " + key) from None

    def _status(self, key: str) -> Optional[str]:
        fields = self._call("GET", "/issue/{}?fields=status".format(key)).get("fields") or {}
        return (fields.get("status") or {}).get("id")

    def assign(self, key: str, account_id: str) -> None:
        self._call("PUT", "/issue/{}/assignee".format(key), {"accountId": account_id})

    def transition(self, key: str, name: str) -> None:
        target = self._transitions[name]
        if self._status(key) == target["status"]:
            return
        failure = None
        try:
            self._call("POST", "/issue/{}/transitions".format(key), {"transition": {"id": target["id"]}})
        except JiraError as error:  # the answer may be lost although the move happened
            failure = error
        if self._status(key) != target["status"]:
            raise failure or JiraError("Jira не змінила статус {} на {}".format(key, name))

    def _comments(self, key: str) -> List[dict]:
        found = []  # type: List[dict]
        while True:
            page = self._call(
                "GET", "/issue/{}/comment?startAt={}&maxResults=100&orderBy=created".format(key, len(found))
            )
            items = page.get("comments") or []
            for item in items:
                found.append({
                    "id": item["id"],
                    "author": (item.get("author") or {}).get("displayName", ""),
                    "text": adf_to_text(item.get("body")),
                })
            if not items or len(found) >= page.get("total", 0):
                return found

    def comment(self, key: str, body: Union[str, dict], mention: Optional[dict] = None, tag: str = "") -> str:
        """Body is plain text or an ADF document. An existing comment with the same tag is returned instead."""
        first_line = (MARKER + " " + tag).strip()
        if tag:
            for existing in self._comments(key):
                if existing["text"].split("\n")[0] == first_line:
                    return existing["id"]
        document = body if isinstance(body, dict) else text_to_adf(body, mention)
        marker = {"type": "paragraph", "content": [{"type": "text", "text": first_line}]}
        posted = dict(document, content=[marker] + document["content"])
        created = self._call("POST", "/issue/{}/comment".format(key), {"body": posted})
        if "id" not in created:
            raise JiraError("Jira не повернула id коментаря")
        return created["id"]

    def replies(self, key: str, after_id: str) -> List[dict]:
        """Comments of people newer than after_id; the plugin's own comments carry the marker."""
        return [
            c for c in self._comments(key) if int(c["id"]) > int(after_id) and not c["text"].startswith(MARKER)
        ]
