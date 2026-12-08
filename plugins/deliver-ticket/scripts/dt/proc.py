"""Runs other programs. Never raises: a missing program is code 127, a timeout is code 124."""
import os
import signal
import subprocess
from typing import Dict, List, NamedTuple, Optional


class Result(NamedTuple):
    code: int
    out: str
    err: str


def run(
    args: List[str],
    cwd: Optional[str] = None,
    timeout: Optional[float] = None,
    env: Optional[Dict[str, str]] = None,
) -> Result:
    try:
        process = subprocess.Popen(
            args,
            cwd=None if cwd is None else str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        return Result(127, "", "{}: {}".format(args[0], error.strerror))
    try:
        out, err = process.communicate(timeout=timeout)
        code = process.returncode
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        out, err = process.communicate()
        code = 124
    return Result(code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))
