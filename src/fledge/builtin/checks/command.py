"""A check that runs a command in the repository."""

import shlex
import subprocess

from fledge.checks import Feedback, FeedbackItem, Passed, check
from fledge.core import Repo, StepContext

OUTPUT_TAIL_LINES = 100


@check
def command(ctx: StepContext, argv: list[str], repo: Repo) -> Passed | Feedback:
    """Passes when `argv` exits with status 0 in the repository."""
    ctx.log(f"running {shlex.join(argv)} in {repo.path}")
    result = subprocess.run(  # noqa: S603 - argv comes from workflow code and runs without a shell
        argv,
        cwd=repo.path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode == 0:
        return Passed()
    tail = "\n".join(result.stdout.splitlines()[-OUTPUT_TAIL_LINES:])
    body = (
        f"`{shlex.join(argv)}` exited with status {result.returncode}.\n\n"
        f"End of its output:\n{tail}"
    )
    return Feedback([FeedbackItem(argv[0], body)])
