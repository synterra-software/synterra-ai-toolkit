"""Secrets come from the environment or the macOS Keychain and are never printed."""
import os
import re
import subprocess
from typing import Optional, Tuple


def _keychain(*args: str) -> Optional[str]:
    try:
        result = subprocess.run(
            ["security", "find-generic-password"] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", "replace").strip() or None


def discord_webhook() -> Optional[str]:
    return os.environ.get("DISCORD_WEBHOOK_URL") or _keychain("-s", "deliver-ticket-discord", "-w")


def jira_credentials() -> Optional[Tuple[str, str]]:
    email, token = os.environ.get("JIRA_EMAIL"), os.environ.get("JIRA_API_TOKEN")
    if email and token:
        return email, token
    token = _keychain("-s", "jira-api-token", "-w")
    account = re.search(r'"acct"<blob>="([^"]+)"', _keychain("-s", "jira-api-token") or "")
    return (account.group(1), token) if token and account else None
