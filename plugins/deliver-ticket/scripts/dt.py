#!/usr/bin/env python3
"""Entry point: prints JSON; exit code 0 is success, 2 is a refusal with "error" and "next"."""
import sys

if __name__ == "__main__" and sys.argv[1:2] == ["hook"]:
    # Hooks run on every tool call of every session, so they skip everything below.
    from dt import hooks

    sys.exit(hooks.main(sys.argv[2:]))

import argparse
import json
import time
import traceback
from pathlib import Path

from dt import config, discord, flow, github, gitops, jira, proc, secrets, state

EXPECTED = (
    flow.Refused, state.StateError, config.ConfigError, jira.JiraError, github.GithubError, gitops.GitError,
)
READ_ONLY = ("status", "answers")


def _jira(project: dict) -> jira.Jira:
    credentials = secrets.jira_credentials()
    if not credentials:
        raise flow.Refused("Немає доступу до Jira: потрібен запис jira-api-token у Keychain або JIRA_EMAIL і JIRA_API_TOKEN")
    return jira.Jira(project, *credentials)


def _input(path: str):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise flow.Refused("Не вдалося прочитати JSON з {}: {}".format(path, error))


def _text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise flow.Refused("Не вдалося прочитати {}: {}".format(path, error))


COMMANDS = {
    "start": (["--session"], lambda d, a: flow.start(d, a.ticket, a.session)),
    "plan": (["--file"], lambda d, a: flow.plan(d, a.ticket, _input(a.file))),
    "role-begin": (["--role", "--repo"], lambda d, a: flow.role_begin(d, a.ticket, a.role, a.repo)),
    "role-end": (["--role", "--repo"], lambda d, a: flow.role_end(d, a.ticket, a.role, a.repo)),
    "commit": (["--repo", "--message"], lambda d, a: flow.commit(d, a.ticket, a.repo, a.message)),
    "check": (["--repo", "[--e2e]"], lambda d, a: flow.check(d, a.ticket, a.repo, a.e2e)),
    "evidence": (["--file"], lambda d, a: flow.evidence(d, a.ticket, _input(a.file))),
    "findings": (["--file"], lambda d, a: flow.findings(d, a.ticket, _input(a.file))),
    "sync": ([], lambda d, a: flow.sync(d, a.ticket)),
    "advance": (["--to"], lambda d, a: flow.advance(d, a.ticket, a.to)),
    "fix": (["--to", "--reason"], lambda d, a: flow.fix(d, a.ticket, a.to, a.reason)),
    "publish": (["--bodies"], lambda d, a: flow.publish(d, a.ticket, Path(a.bodies))),
    "ci": (["[--retry-infra]"], lambda d, a: flow.ci(d, a.ticket, a.retry_infra)),
    "ready": ([], lambda d, a: flow.ready(d, a.ticket)),
    "clarify": (["--kind", "--file"], lambda d, a: flow.clarify(d, a.ticket, a.kind, _text(a.file))),
    "answers": ([], lambda d, a: flow.answers(d, a.ticket)),
    "resolve": (["--file"], lambda d, a: flow.resolve(d, a.ticket, _input(a.file))),
    "block": (["--reason"], lambda d, a: flow.block(d, a.ticket, a.reason)),
    "cancel": ([], lambda d, a: flow.cancel(d, a.ticket)),
    "allow-more-fixes": ([], lambda d, a: flow.allow_more_fixes(d, a.ticket)),
    "status": ([], lambda d, a: flow.status(d, a.ticket)),
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dt.py")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, (options, _) in COMMANDS.items():
        command = commands.add_parser(name)
        command.add_argument("ticket")
        for option in options:
            if option.startswith("["):
                command.add_argument(option.strip("[]"), action="store_true")
            else:
                command.add_argument(option, required=True)
    commands.add_parser("preflight").add_argument("--project", default="taplo")
    return parser


def _by_a_person(ticket: str) -> None:
    run = config.launched_for()
    if not run or ticket not in ("", run):
        raise flow.Refused(
            "Роботу запускає лише людина, у терміналі: deliver " + (ticket or "TAPLO-100"),
            "передай людині цю команду й зупинися; не запускай її замість людини",
        )


def _run(args: argparse.Namespace) -> dict:
    deps = flow.Deps(
        jira=_jira, github=github, gitops=gitops, notify=discord.notify, run=proc.run, sleep=time.sleep
    )
    if args.command == "preflight":
        _by_a_person("")
        return flow.preflight(deps, args.project)
    action = COMMANDS[args.command][1]
    if args.command in READ_ONLY:
        return action(deps, args)
    _by_a_person(args.ticket)
    with state.lock(config.project_for(args.ticket)["name"], args.ticket):
        return action(deps, args)


def main() -> int:
    args = _parser().parse_args()
    try:
        out, code = dict(_run(args), ok=True), 0
    except EXPECTED as error:
        out, code = {"ok": False, "error": str(error), "next": getattr(error, "next", "")}, 2
    except Exception as error:  # the message may hold an address or a token, so only the type is shown
        frame = traceback.extract_tb(error.__traceback__)[-1]
        place = "{} у {}:{}".format(type(error).__name__, Path(frame.filename).name, frame.lineno)
        out, code = {"ok": False, "error": "Неочікувана помилка: " + place, "next": "block"}, 2
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return code


if __name__ == "__main__":
    sys.exit(main())
