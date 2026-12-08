"""The only way to "ready": every criterion is proven for exactly the commits in the pull requests."""
from typing import Dict, List


def unproven(st: dict) -> List[str]:
    """Criteria without a valid proof for the current commits."""
    missing = []
    for criterion in st["criteria"]:
        proofs = [e for e in st["evidence"] if e["criterion"] == criterion["id"]]
        valid = [
            e["result"] == "PASS" and e["sha"] == (st["repos"].get(e["repo"]) or {}).get("head_sha")
            for e in proofs
        ]
        if not proofs or not all(valid):
            missing.append(criterion["id"])
    return missing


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
