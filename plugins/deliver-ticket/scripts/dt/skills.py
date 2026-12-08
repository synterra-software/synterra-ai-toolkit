"""Skills of the synterra-dev plugin: which ones are needed, installed and really loaded. And one of Claude Code."""
import json
import os
import shlex
from pathlib import Path
from typing import Dict, List, Set

from dt import config

PLUGIN = "synterra-dev"
PULL_REQUEST, REVIEW, TEST_PLAN = "pr-description", "pr-review", "qa-test-plan"
CODE_REVIEW = "code-review"  # comes with Claude Code


def full(name: str) -> str:
    return PLUGIN + ":" + name


def for_role(project: dict, role: str, repo: str) -> List[str]:
    names = list(project["repos"][repo]["skills"])
    return [full(name) for name in names + ([REVIEW] if role == "reviewer" else [])]


def code_review(st: dict, repo: str) -> Dict[str, str]:
    """How to call Claude Code's own review of a repository's current commit, and where its report belongs."""
    box = st["repos"][repo]
    name = "{}-{}".format(repo, box["head_sha"])
    return {
        # Always with a level: without one Claude Code takes the last one a person typed.
        "args": "xhigh git -C {} diff {}..{}".format(shlex.quote(box["worktree"]), box["base_sha"], box["head_sha"]),
        "report": str(config.ticket_dir(st["project"], st["ticket"]) / CODE_REVIEW / (name + ".md")),
        "mark": CODE_REVIEW + ":" + name,
    }


# --- installed -----------------------------------------------------------------------------------

def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def absent(project: dict) -> List[str]:
    """Needed skills that a Claude Code session in the plugin's folder would not have."""
    folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    installed = _read(folder / "plugins" / "installed_plugins.json").get("plugins") or {}
    enabled = _read(folder / "settings.json").get("enabledPlugins") or {}
    roots = [
        Path(entry["installPath"]) / "skills"
        for key, entries in installed.items() if key.startswith(PLUGIN + "@") and enabled.get(key, True)
        for entry in entries if entry.get("scope") in ("user", "managed")
    ]
    needed = {name for repo in project["repos"].values() for name in repo["skills"]} | {PULL_REQUEST, REVIEW, TEST_PLAN}
    return sorted(name for name in needed if not any((root / name / "SKILL.md").is_file() for root in roots))


# --- loaded --------------------------------------------------------------------------------------

def _log(st: dict) -> Path:
    # One short line per call, because several hooks may write at once and must not wait for the state.
    return config.ticket_dir(st["project"], st["ticket"]) / ".state.skills"


def remember(st: dict, agent: str, skill: str) -> None:
    """Agent is the id of a subagent, or "" for the orchestrator."""
    name = "".join(skill.split()).lstrip("/")
    with open(str(_log(st)), "a", encoding="utf-8") as file:
        file.write("{}\t{}\n".format(agent, name if ":" in name else full(name)))


def loaded(st: dict, agent: str = "") -> Set[str]:
    try:
        lines = _log(st).read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {name for who, _, name in (line.partition("\t") for line in lines) if who == agent}
