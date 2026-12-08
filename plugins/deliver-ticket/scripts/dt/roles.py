"""Which files each role may change."""
import re
from typing import Dict, List

ROLES = ("test-author", "implementer", "verifier", "reviewer")


def _regex(glob: str) -> str:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:[^/]+/)*", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".+", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return out + r"\Z"


def is_test(rel_path: str, test_globs: List[str]) -> bool:
    return any(re.match(_regex(glob), rel_path) for glob in test_globs)


def may_write(role: str, rel_path: str, test_globs: List[str]) -> bool:
    if role == "test-author":
        return is_test(rel_path, test_globs)
    if role == "implementer":
        return not is_test(rel_path, test_globs)
    return False


def violations(role: str, before: Dict[str, str], after: Dict[str, str], test_globs: List[str]) -> List[str]:
    """Compares two gitops.fingerprint results taken around the work of one role."""
    if before.get(":head") != after.get(":head"):
        return ["роль зробила коміт або змінила гілку"]
    paths = sorted((set(before) | set(after)) - {":head"})
    return [p for p in paths if before.get(p) != after.get(p) and not may_write(role, p, test_globs)]
