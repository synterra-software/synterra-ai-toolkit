"""Markdown to Atlassian Document Format: headings, lists, tables, code, bold text and links."""
import re
from typing import List, Optional, Tuple

INLINE = re.compile(
    r"\\(?P<sign>[\\`*_|\[\]<>#-])"
    r"|`(?P<code>[^`]+)`"
    r"|\*\*(?P<bold>(?=\S).+?(?<=\S))\*\*"
    r"|!?\[(?P<label>[^\]]*)\]\((?P<target>https?://(?:[^\s()]|\([^\s()]*\))+)\)"
    r"|(?P<line><br\s*/?>|\n)"
    r"|(?P<url>https?://[^\s<>()|`*\"]*[^\s<>()|`*\".,;:!?»])"
)
HEADING = re.compile(r"(#{1,6})\s+(.+)")
ITEM = re.compile(r"(\s*)([-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)")
RULE = re.compile(r"-{3,}\Z|\*{3,}\Z")
DELIMITER = re.compile(r"\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\Z")
FENCE = "```"


# --- inside a line -------------------------------------------------------------------------------

def _link(url: str) -> dict:
    return {"type": "link", "attrs": {"href": url}}


def _inline(text: str, marks: Tuple[dict, ...] = ()) -> List[dict]:
    nodes = []  # type: List[dict]

    def add(value: str, own: Tuple[dict, ...]) -> None:
        if not value:
            return
        if any(mark["type"] == "code" for mark in own):  # Jira refuses code that is also bold
            own = tuple(mark for mark in own if mark["type"] != "strong")
        node = {"type": "text", "text": value}  # type: dict
        if own:
            node["marks"] = list(own)
        if nodes and nodes[-1]["type"] == "text" and nodes[-1].get("marks") == node.get("marks"):
            nodes[-1]["text"] += value
        else:
            nodes.append(node)

    linked = any(mark["type"] == "link" for mark in marks)
    end = 0
    for match in INLINE.finditer(text):
        add(text[end:match.start()], marks)
        end, found = match.end(), match.groupdict()
        if found["sign"]:
            add(found["sign"], marks)
        elif found["code"]:
            add(found["code"], marks + ({"type": "code"},))
        elif found["bold"]:
            nodes += _inline(found["bold"], marks + ({"type": "strong"},))
        elif found["line"]:
            nodes.append({"type": "hardBreak"})
        else:
            url = found["target"] or found["url"]
            own = marks if linked else marks + (_link(url),)
            if found["url"] or not found["label"]:
                add(url, own)
            else:
                nodes += _inline(found["label"], own)
    add(text[end:], marks)
    return nodes


def _paragraph(text: str) -> dict:
    return {"type": "paragraph", "content": _inline(text.strip())}


# --- blocks --------------------------------------------------------------------------------------

def _is_table(lines: List[str], at: int) -> bool:
    return lines[at].startswith("|") and at + 1 < len(lines) and bool(DELIMITER.match(lines[at + 1]))


def _cells(row: str) -> List[str]:
    return [cell.replace("\\|", "|").strip() for cell in re.split(r"(?<!\\)\|", re.sub(r"(?<!\\)\|\Z", "", row[1:]))]


def _table(lines: List[str], at: int) -> Tuple[dict, int]:
    head = _cells(lines[at])
    rows, at = [head], at + 2
    while at < len(lines) and lines[at].startswith("|"):
        cells = _cells(lines[at])
        extra = cells[len(head) - 1:]
        rows.append(cells[:len(head) - 1] + [" | ".join(extra)] if len(cells) > len(head) else cells + [""] * (len(head) - len(cells)))
        at += 1
    content = [
        {"type": "tableRow", "content": [
            {"type": "tableCell" if number else "tableHeader", "content": [_paragraph(cell)]} for cell in row
        ]}
        for number, row in enumerate(rows)
    ]
    return {"type": "table", "content": content}, at


def _item(line: str) -> Optional[Tuple[int, str, str]]:
    match = ITEM.match(line)
    return (len(match.group(1)), match.group(2), match.group(3)) if match else None


def _list(lines: List[str], at: int) -> Tuple[dict, int]:
    depth, mark, _ = _item(lines[at])
    ordered = mark[0].isdigit()
    items, texts = [], []  # type: List[List[dict]], List[str]
    while at < len(lines) and lines[at]:
        item = _item(lines[at])
        if item and items and item[0] > depth:
            child, at = _list(lines, at)
            items[-1].append(child)
            continue
        if item and item[0] == depth and item[1][0].isdigit() == ordered:
            items.append([])
            texts.append(item[2])
        elif not item and lines[at].startswith(" ") and not items[-1]:
            texts[-1] += " " + lines[at].strip()
        else:
            break
        at += 1
    node = {
        "type": "orderedList" if ordered else "bulletList",
        "content": [{"type": "listItem", "content": [_paragraph(text)] + more} for text, more in zip(texts, items)],
    }  # type: dict
    if ordered:
        node["attrs"] = {"order": int(mark[:-1])}
    return node, at


def _code(lines: List[str], at: int) -> Tuple[dict, int]:
    end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith(FENCE)), len(lines))
    text = "\n".join(lines[at + 1:end])
    node = {"type": "codeBlock"}  # type: dict
    if text:
        node["content"] = [{"type": "text", "text": text}]
    return node, end + 1


def to_adf(text: str) -> dict:
    lines = [line.rstrip().expandtabs(4) for line in text.splitlines()]
    content, plain, at = [], [], 0  # type: List[dict], List[str], int

    def close() -> None:
        if plain:
            content.append(_paragraph("\n".join(plain)))
            plain.clear()

    while at < len(lines):
        line, read = lines[at], None
        heading = HEADING.match(line)
        if line.startswith(FENCE):
            read = _code
        elif _is_table(lines, at):
            read = _table
        elif _item(line) and not RULE.match(line):
            read = _list
        if read:
            close()
            node, at = read(lines, at)
            content.append(node)
            continue
        if heading:
            close()
            content.append({"type": "heading", "attrs": {"level": len(heading.group(1))}, "content": _inline(heading.group(2))})
        elif RULE.match(line):
            close()
            content.append({"type": "rule"})
        elif line:
            plain.append(line.strip())
        else:
            close()
        at += 1
    close()
    return {"type": "doc", "version": 1, "content": content}
