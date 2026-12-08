"""The only way to "ready": every criterion is proven for exactly the commits in the pull requests."""
from typing import Dict, List, Tuple


def is_manual(st: dict, criterion: str, repo: str) -> bool:
    return (st["tests"].get(criterion, {}).get(repo) or {}).get("kind") == "manual"


def missing(st: dict) -> List[Tuple[str, str]]:
    """Criteria and their repositories without a valid proof for the current commit."""
    found = []
    for criterion in st["criteria"]:
        for repo in criterion["repos"]:
            pair = (criterion["id"], repo)
            head = (st["repos"].get(repo) or {}).get("head_sha")
            by_person = is_manual(st, *pair)
            proofs = [e for e in st["evidence"] if (e["criterion"], e["repo"]) == pair]
            valid = [
                e["result"] == "PASS" and e["sha"] == head and (e.get("by") == "human" or not by_person) for e in proofs
            ]
            if not proofs or not all(valid):
                found.append(pair)
    return found


def unproven(st: dict) -> List[str]:
    """Criteria that are not fully proven for the current commits."""
    names = [name for name, _ in missing(st)]
    return [c["id"] for c in st["criteria"] if c["id"] in names]


def open_findings(st: dict) -> List[str]:
    return [f["id"] for f in st["findings"] if f["severity"] == "blocking" and not f.get("resolved")]


def failed_checks(repo: dict, commands: List[str]) -> List[str]:
    results = repo["checks"].get(repo["head_sha"], {})
    return [command for command in commands if results.get(command) != 0]


def problems(st: dict, project: dict, live: Dict[str, dict]) -> List[str]:
    found = []
    if not st["criteria"]:
        found.append("немає жодного критерію")
    if not st["repos"]:
        found.append("немає жодного репозиторію")
    found += ["{}: немає доказу для поточного коміту".format(c) for c in unproven(st)]
    found += ["{}: відкрите критичне зауваження".format(f) for f in open_findings(st)]
    for name, repo in st["repos"].items():
        settings = project["repos"][name]
        now = live.get(name) or {}
        sha = repo["head_sha"]
        bad = failed_checks(repo, settings["checks"])
        if bad:
            found.append("{}: локально не пройшло: {}".format(name, ", ".join(bad)))
        if repo.get("reviewed") != sha:
            found.append("{}: рев'ю не для поточного коміту".format(name))
        if not repo.get("pr"):
            found.append("{}: немає PR".format(name))
        elif now.get("pr_head") != sha:
            found.append("{}: PR показує інший коміт".format(name))
        if now.get("worktree_head") != sha:
            found.append("{}: у робочій папці інший коміт".format(name))
        if now.get("dirty", True):
            found.append("{}: є незакомічені зміни".format(name))
        ci = now.get("ci") or {}
        waiting = ["{} ({})".format(c, ci.get(c, "немає")) for c in settings["ci"] if ci.get(c) != "pass"]
        if waiting:
            found.append("{}: CI не зелений: {}".format(name, ", ".join(waiting)))
    return found
