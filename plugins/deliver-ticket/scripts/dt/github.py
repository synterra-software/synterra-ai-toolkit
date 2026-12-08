"""Pull requests and CI through the gh login of the person who started the run."""
import json
import re
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote

from dt import proc

TIMEOUT = 120
PR_FIELDS = "number,url,headRefOid,isDraft,author,state"
RANK = {"pass": 0, "pending": 1, "fail": 2}


class GithubError(Exception):
    pass


def _gh(*args: str) -> str:
    result = proc.run(["gh"] + list(args), timeout=TIMEOUT)
    if result.code:
        raise GithubError("gh {}: {}".format(" ".join(args[:2]), (result.err or result.out).strip()[-600:]))
    return result.out


def _json(*args: str) -> Any:
    try:
        return json.loads(_gh(*args))
    except ValueError:
        raise GithubError("gh {}: неочікувана відповідь".format(" ".join(args[:2]))) from None


def _pr(raw: dict) -> dict:
    return {
        "number": raw["number"],
        "url": raw["url"],
        "head": raw["headRefOid"],
        "draft": raw["isDraft"],
        "author": (raw.get("author") or {}).get("login", ""),
    }


def login() -> str:
    return _gh("api", "user", "--jq", ".login").strip()


def _prs(org: str, repo: str, branch: str) -> List[dict]:
    return _json(
        "pr", "list", "--repo", org + "/" + repo, "--head", branch, "--state", "all", "--json", PR_FIELDS
    )


def find_pr(org: str, repo: str, branch: str) -> Optional[dict]:
    for raw in _prs(org, repo, branch):
        if raw["state"] == "OPEN":
            return _pr(raw)
    return None


def ensure_draft(org: str, repo: str, branch: str, base: str, title: str, body_file: str) -> dict:
    """Returns the open pull request of the branch; creates a draft only when there has never been one."""
    existing = _prs(org, repo, branch)
    for raw in existing:
        if raw["state"] == "OPEN":
            return _pr(raw)
    if existing:
        raise GithubError("PR цієї гілки вже закрито: " + existing[0]["url"])
    try:
        created = _gh(
            "pr", "create", "--draft", "--head", branch, "--base", base,
            "--repo", org + "/" + repo, "--title", title, "--body-file", body_file,
        )
    except GithubError:  # the answer may be lost although the pull request exists
        found = find_pr(org, repo, branch)
        if found:
            return found
        raise
    return _pr(_json("pr", "view", created.strip().split()[-1], "--json", PR_FIELDS))


def update_body(org: str, repo: str, number: int, body_file: str) -> None:
    _gh("pr", "edit", str(number), "--repo", org + "/" + repo, "--body-file", body_file)


def mark_ready(org: str, repo: str, number: int) -> None:
    _gh("pr", "ready", str(number), "--repo", org + "/" + repo)


def to_draft(org: str, repo: str, number: int) -> None:
    _gh("pr", "ready", str(number), "--repo", org + "/" + repo, "--undo")


def checks(org: str, repo: str, number: int) -> Dict[str, str]:
    """Checks of the pull request's current commit; only a real success counts as a pass."""
    raw = _json("pr", "view", str(number), "--repo", org + "/" + repo, "--json", "statusCheckRollup")
    found = {}  # type: Dict[str, str]
    for item in raw.get("statusCheckRollup") or []:
        name = item.get("name") or item.get("context") or ""
        if item.get("__typename") == "StatusContext":
            outcome, finished = item.get("state"), item.get("state") not in ("PENDING", "EXPECTED")
        else:
            outcome, finished = item.get("conclusion"), item.get("status") == "COMPLETED"
        result = "pending" if not finished else "pass" if outcome == "SUCCESS" else "fail"
        if name not in found or RANK[result] > RANK[found[name]]:
            found[name] = result
    return found


def conflicting(org: str, repo: str, number: int) -> bool:
    """GitHub starts no CI while a pull request conflicts with its base."""
    return _json("pr", "view", str(number), "--repo", org + "/" + repo, "--json", "mergeable")["mergeable"] == "CONFLICTING"


def rerun_failed(org: str, repo: str, sha: str) -> int:
    target = org + "/" + repo
    runs = _json("run", "list", "--repo", target, "--commit", sha, "--json", "databaseId,conclusion")
    failed = [r for r in runs if r["conclusion"] and r["conclusion"] != "success"]
    for run in failed:
        _gh("run", "rerun", str(run["databaseId"]), "--failed", "--repo", target)
    return len(failed)


def foreign_work(org: str, repos: Iterable[str], ticket: str, login: str, own: Dict[str, dict]) -> List[str]:
    """Open pull requests and branches of this ticket that belong to somebody else; `own` is st["repos"]."""
    key = re.compile(r"(?<![A-Z0-9]){}(?![0-9])".format(re.escape(ticket)), re.IGNORECASE)
    found = []
    for repo in repos:
        target = org + "/" + repo
        reported = set()
        prs = _json(
            "pr", "list", "--repo", target, "--state", "open", "--limit", "200",
            "--json", "url,author,headRefName,title",
        )
        for pr in prs:
            author = (pr.get("author") or {}).get("login", "")
            if author != login and (key.search(pr["headRefName"]) or key.search(pr["title"])):
                found.append("PR {} ({})".format(pr["url"], author))
                reported.add(pr["headRefName"])
        names = _gh("api", "--paginate", "repos/{}/branches?per_page=100".format(target), "--jq", ".[].name")
        for branch in names.split():
            if branch in reported or not key.search(branch):
                continue
            sha, _, author = _gh(
                "api", "repos/{}/commits/{}".format(target, quote("heads/" + branch)),
                "--jq", '.sha + " " + (.author.login // "")',
            ).strip().partition(" ")
            # The email of our own commits may belong to another account or to none,
            # and people may help in a pull request of ours.
            ours = own.get(repo) or {}
            if author == login or (branch == ours.get("branch") and (ours["pr"] or sha == ours["head_sha"])):
                continue
            found.append("гілка {} у {} ({})".format(branch, repo, author or "автор невідомий"))
    return found
