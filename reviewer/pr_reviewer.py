"""AI pull request reviewer.

Adapted from the Mistral Studio Agents "PR reviewer as a GitHub Action" example:
https://docs.mistral.ai/studio/agents/examples/pr-reviewer

The review runs as one agent turn over BASE...HEAD, may read changed files and
the test output artifact, and posts a typed verdict with one comment per finding
as a pull request review comment. It never approves and never pushes.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path
from typing import Literal

from mistralai import agents
from pydantic import BaseModel

DEFAULT_INSTRUCTIONS = (
    "You review pull requests. Read each file the diff changes with read_file. "
    "When the diff changes code or tests, read the test results with test_results. "
    "Then give your verdict, and one comment per finding that names the file and "
    "the function."
)


class Review(BaseModel):
    verdict: Literal["approve", "request_changes"]
    comments: list[str]


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout


def test_results_file() -> Path:
    return Path(os.environ.get("TEST_RESULTS", "test-results.txt"))


def instructions() -> str:
    text = DEFAULT_INSTRUCTIONS
    path = Path(os.environ.get("REVIEW_INSTRUCTIONS", ".github/ai-review.md"))
    if path.is_file():
        text += "\n\nRepository-specific instructions:\n\n" + path.read_text()
    return text


@agents.tool(
    annotations=agents.ToolAnnotations(read_only_hint=True, destructive_hint=False)
)
def read_file(path: str) -> str:
    """Read a file of the repository at the PR's head."""
    shown = subprocess.run(
        ["git", "show", f"{os.environ.get('HEAD', 'HEAD')}:{path}"],
        capture_output=True,
        text=True,
    )
    if shown.returncode:
        raise agents.ToolError(shown.stderr.strip())
    return shown.stdout


@agents.tool
def test_results() -> str:
    """The output of the PR's tests, from the run that ran them."""
    return test_results_file().read_text(errors="replace")[-3000:]


reviewer = agents.Agent(
    model=os.environ.get("REVIEW_MODEL", "mistral-5-flash"),
    name="pr-reviewer",
    instructions=instructions(),
    tools=[read_file, test_results],
    output_type=Review,
    permission_mode="ask",
)


def ci_policy(
    ctx: agents.ApprovalCallbackContext, request: agents.ApprovalRequest
) -> agents.AllowApproval | agents.DenyApproval | agents.KeepCallbackOpen:
    if request.tool.annotations.read_only_hint:
        return agents.AllowApproval()
    if request.tool.id == "client.test_results":
        if test_results_file().exists():
            return agents.AllowApproval()
        return agents.KeepCallbackOpen()
    return agents.DenyApproval()


async def review_pr(agent: agents.Agent, diff: str) -> str:
    session = await agent.start_session(on_approval=ci_policy)
    try:
        state = await session.run(diff, timeout=900)
    finally:
        await session.cancel()
    match state:
        case agents.Completed(output=agents.InvalidOutput(error=error)):
            return f"Invalid review: {error}"
        case agents.Completed(output=Review() as review):
            return "\n".join(
                [f"Verdict: {review.verdict}", *(f"- {comment}" for comment in review.comments)]
            )
        case agents.Blocked(callbacks=callbacks):
            asked = ", ".join(callback.title for callback in callbacks)
            return f"Stopped: {asked} No test results: write them to {test_results_file()}."
        case agents.Running():
            return "Stopped: the review took more than 15 minutes."
        case agents.Failed(error=error):
            return f"Failed: {error.message}"
        case other:
            return f"No review: the turn ended as {type(other).__name__}."


def post(body: str) -> None:
    number = os.environ.get("PR_NUMBER")
    if not number:
        print(body)
        return
    subprocess.run(
        ["gh", "pr", "review", number, "--comment", "--body", body], check=True
    )


async def main() -> None:
    base = os.environ.get("BASE", "origin/main")
    head = os.environ.get("HEAD", "HEAD")
    diff = git("diff", f"{base}...{head}")
    post(await review_pr(reviewer, diff))


if __name__ == "__main__":
    asyncio.run(main())
