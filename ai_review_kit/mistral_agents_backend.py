"""Mistral Agents SDK backend.

Optional backend for Mistral models, adapted from the Mistral Studio Agents
"PR reviewer as a GitHub Action" example:
https://docs.mistral.ai/studio/agents/examples/pr-reviewer

Uses the SDK's native agent harness: tool approvals with a read-only policy,
typed structured output with InvalidOutput handling, bounded turns with
cancellation, and scripted-model testing. Configured through LLM_MODEL (a
Mistral model ID such as mistral-5-flash) and MISTRAL_API_KEY.
"""

from __future__ import annotations

import asyncio
import os

from mistralai import agents

from .common import (
    TIMEOUT_SECONDS,
    Review,
    ReviewOutcome,
    instructions,
    read_file as read_file_at_head,
    review_outcome,
    search_code as search_code_at_head,
    test_results_file,
)


@agents.tool(
    annotations=agents.ToolAnnotations(read_only_hint=True, destructive_hint=False)
)
def read_file(
    path: str, start_line: int | None = None, end_line: int | None = None
) -> str:
    """Read a file of the repository at the PR's head, optionally a line range for large files."""
    try:
        return read_file_at_head(path, start_line, end_line)
    except Exception as exc:
        raise agents.ToolError(str(exc)) from exc


@agents.tool(
    annotations=agents.ToolAnnotations(read_only_hint=True, destructive_hint=False)
)
def search_code(query: str) -> str:
    """Search tracked files at the PR's head for a literal string."""
    try:
        return search_code_at_head(query)
    except Exception as exc:
        raise agents.ToolError(str(exc)) from exc


@agents.tool
def test_results() -> str:
    """The output of the PR's tests, from the run that ran them."""
    return test_results_file().read_text(errors="replace")[-3000:]


def build_agent() -> agents.Agent:
    model = os.environ.get("LLM_MODEL", "").strip()
    if not model:
        raise ValueError("LLM_MODEL is not set")
    kwargs: dict[str, object] = {
        "model": model,
        "name": "pr-reviewer",
        "instructions": instructions(),
        "tools": [read_file, search_code, test_results],
        "output_type": Review,
        "permission_mode": "ask",
    }
    effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
    if effort:
        kwargs["reasoning_effort"] = effort
    return agents.Agent(**kwargs)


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


async def review_pr(agent: agents.Agent, diff: str) -> ReviewOutcome:
    session = await agent.start_session(on_approval=ci_policy)
    try:
        state = await session.run(diff, timeout=TIMEOUT_SECONDS)
    finally:
        await session.cancel()
    match state:
        case agents.Completed(output=agents.InvalidOutput(error=error)):
            return ReviewOutcome(body=f"Invalid review: {error}")
        case agents.Completed(output=Review() as review):
            return review_outcome(review)
        case agents.Blocked(callbacks=callbacks):
            asked = ", ".join(callback.title for callback in callbacks)
            return ReviewOutcome(body=f"Stopped: {asked} No test results: write them to {test_results_file()}.")
        case agents.Running():
            return ReviewOutcome(body="Stopped: the review took more than 15 minutes.")
        case agents.Failed(error=error):
            return ReviewOutcome(body=f"Failed: {error.message}")
        case other:
            return ReviewOutcome(body=f"No review: the turn ended as {type(other).__name__}.")


def review_diff(diff: str, agent: agents.Agent | None = None) -> ReviewOutcome:
    if agent is None:
        try:
            agent = build_agent()
        except ValueError as exc:
            return ReviewOutcome(body=f"Failed: {exc}")
    return asyncio.run(review_pr(agent, diff))
