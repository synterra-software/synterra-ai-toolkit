"""Own clones, one worktree per ticket and repository, commits, and a push that can only reach the ticket branch."""
import hashlib
import os
import re
import shutil
from pathlib import Path
from typing import Dict, List, Union

from dt import config, proc

NETWORK_TIMEOUT = 900
# The GitHub account is always the one logged in to gh, whatever other Git credentials exist.
GH_LOGIN = ["-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]

PathLike = Union[str, Path]


class GitError(Exception):
    pass


def _git(cwd: PathLike, *args: str, network: bool = False) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    command = ["git"] + (GH_LOGIN if network else []) + list(args)
    result = proc.run(command, cwd=str(cwd), timeout=NETWORK_TIMEOUT if network else 120, env=env)
    if result.code:
        raise GitError("git {}: {}".format(args[0], (result.err or result.out).strip()[-600:]))
    return result.out


def _has_ref(cwd: PathLike, ref: str) -> bool:
    return proc.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=str(cwd)).code == 0


def _ancestor(cwd: PathLike, older: str, newer: str) -> bool:
    return proc.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=str(cwd)).code == 0


def ensure_clone(project: dict, repo: str) -> Path:
    path = config.home() / project["name"] / ".repos" / repo
    if not (path / ".git").is_dir():
        path.parent.mkdir(parents=True, exist_ok=True)
        unfinished = path.with_name(repo + ".part")
        shutil.rmtree(str(unfinished), ignore_errors=True)
        url = "https://github.com/{}/{}.git".format(project["github_org"], repo)
        _git(path.parent, "clone", "-q", url, unfinished.name, network=True)
        with open(str(unfinished / ".git" / "info" / "exclude"), "a") as file:
            file.write("\n.env\n")
        unfinished.rename(path)
    else:
        _git(path, "fetch", "-q", "--prune", "origin", network=True)
    _git(path, "checkout", "-q", "--detach", "origin/" + project["base"])
    return path


def ensure_worktree(project: dict, ticket: str, repo: str, branch: str) -> dict:
    """The ticket's folder with everything people have pushed to its branch."""
    clone = ensure_clone(project, repo)
    path = config.ticket_dir(project["name"], ticket) / "worktrees" / repo
    base, published = "origin/" + project["base"], "refs/remotes/origin/" + branch
    created = not path.exists()
    if created:
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(clone, "worktree", "prune")
        if _has_ref(clone, "refs/heads/" + branch):
            _git(clone, "worktree", "add", "-q", str(path), branch)
        else:
            start = published if _has_ref(clone, published) else base
            _git(clone, "worktree", "add", "-q", "--no-track", "-b", branch, str(path), start)
    else:
        current = _git(path, "branch", "--show-current").strip()
        if current != branch:
            raise GitError("У {} відкрито гілку {}, а не {}".format(path, current or "(жодної)", branch))
        if not dirty(path) and _ancestor(path, "HEAD", base):
            _git(path, "merge", "-q", "--ff-only", base)  # nothing of ours yet, so start from the newest main
    if _has_ref(path, published) and not _ancestor(path, published, "HEAD") and _ancestor(path, "HEAD", published):
        if dirty(path):
            _git(path, "stash", "push", "-q", "-u", "-m", "deliver-ticket")  # half-done work of an interrupted role
        _git(path, "merge", "-q", "--ff-only", published)
    _copy_env(project, repo, path)
    base_sha = _git(path, "merge-base", "HEAD", base).strip()
    return {"worktree": str(path), "base_sha": base_sha, "head_sha": head(path), "created": created}


def merge(worktree: PathLike, ref: str, message: str) -> List[str]:
    """Merges a ref if it has anything new. On a conflict changes nothing and returns the conflicting files."""
    if not _has_ref(worktree, ref) or _ancestor(worktree, ref, "HEAD"):
        return []
    result = proc.run(["git", "merge", "-q", "-m", message, ref], cwd=str(worktree))
    if result.code == 0:
        return []
    files = [p for p in _git(worktree, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p]
    proc.run(["git", "merge", "--abort"], cwd=str(worktree))
    if not files:
        raise GitError("git merge: " + (result.err or result.out).strip()[-600:])
    return files


def _copy_env(project: dict, repo: str, path: Path) -> None:
    target = path / ".env"
    if target.exists():
        return
    prepared = config.home() / project["name"] / "env" / (repo + ".env")
    for source in (prepared, path / ".env.example"):
        if source.is_file():
            shutil.copyfile(str(source), str(target))
            target.chmod(0o600)
            return


def head(worktree: PathLike) -> str:
    return _git(worktree, "rev-parse", "HEAD").strip()


def dirty(worktree: PathLike) -> bool:
    return bool(_git(worktree, "status", "--porcelain").strip())


def restore(worktree: PathLike) -> None:
    """Throws uncommitted changes away."""
    _git(worktree, "reset", "-q", "--hard")
    _git(worktree, "clean", "-fdq")


def changed(worktree: PathLike, since_sha: str) -> List[str]:
    tracked = _git(worktree, "diff", "--name-only", "--no-renames", "-z", since_sha)
    untracked = _git(worktree, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted(p for p in set((tracked + untracked).split("\0")) if p)


def fingerprint(worktree: PathLike) -> Dict[str, str]:
    """Uncommitted changes as {path: digest}, plus the current commit under ":head"."""
    found = {":head": head(worktree)}
    for rel in changed(worktree, "HEAD"):
        path = Path(worktree) / rel
        if path.is_symlink():
            found[rel] = "link:" + os.readlink(str(path))
        elif path.is_file():
            mode = "x" if os.access(str(path), os.X_OK) else "-"
            found[rel] = mode + hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            found[rel] = "deleted"
    return found


def commit(worktree: PathLike, message: str) -> str:
    _git(worktree, "add", "-A")
    if dirty(worktree):
        _git(worktree, "commit", "-q", "-m", message)
    return head(worktree)


def push(worktree: PathLike, branch: str, base: str, ticket: str) -> None:
    allowed = re.compile(r"[a-z]+/{}(-[a-z0-9]+)+\Z".format(re.escape(ticket)))
    if branch == base or not allowed.match(branch):
        raise GitError("Можна відправити лише гілку тікета {}, а не {}".format(ticket, branch))
    current = _git(worktree, "branch", "--show-current").strip()
    if current != branch:
        raise GitError("Відкрито гілку {}, а не {}".format(current or "(жодної)", branch))
    _git(worktree, "push", "-q", "origin", "refs/heads/{0}:refs/heads/{0}".format(branch), network=True)
