"""Tests of the PR reviewer with a scripted model (no API key)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mistralai import agents

import reviewer.pr_reviewer as pr_reviewer


def review(verdict: str, comment: str) -> agents.testing.ReplyStep:
    return agents.testing.reply(json.dumps({"verdict": verdict, "comments": [comment]}))


def tool(name: str, arguments: dict[str, str]) -> agents.testing.ToolCallStep:
    return agents.testing.run_typescript(
        f"return await tools.client.{name}({json.dumps(arguments)});"
    )


def in_scratch_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> list[tuple[str, str]]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TEST_RESULTS", raising=False)
    answers = []
    policy = pr_reviewer.ci_policy

    def recording_policy(
        ctx: agents.ApprovalCallbackContext, request: agents.ApprovalRequest
    ) -> agents.AllowApproval | agents.DenyApproval | agents.KeepCallbackOpen:
        answer = policy(ctx, request)
        answers.append((request.tool.id, type(answer).__name__))
        return answer

    monkeypatch.setattr(pr_reviewer, "ci_policy", recording_policy)
    return answers


async def test_read_is_allowed_and_missing_test_results_stop_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answers = in_scratch_folder(monkeypatch, tmp_path)
    (tmp_path / "more.py").write_text("original\n")
    model = agents.testing.ScriptedModel(
        [
            tool("read_file", {"path": "more.py"}),
            tool("test_results", {}),
        ]
    )
    cancelled = []
    cancel = agents.Session.cancel

    async def record_cancel(session: agents.Session) -> None:
        cancelled.append(session.id)
        await cancel(session)

    monkeypatch.setattr(agents.Session, "cancel", record_cancel)

    result = await pr_reviewer.review_pr(pr_reviewer.reviewer.override(model=model), "diff")

    assert result.startswith("Stopped: ")
    assert result.endswith("No test results: write them to test-results.txt.")
    assert answers == [
        ("client.read_file", "AllowApproval"),
        ("client.test_results", "KeepCallbackOpen"),
    ]
    assert len(cancelled) == 1


async def test_with_test_results_the_agent_reads_them_and_returns_a_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answers = in_scratch_folder(monkeypatch, tmp_path)
    (tmp_path / "test-results.txt").write_text("42 passed in 1.20s\n")
    model = agents.testing.ScriptedModel(
        [
            tool("test_results", {}),
            review("approve", "All tests pass."),
        ]
    )

    result = await pr_reviewer.review_pr(pr_reviewer.reviewer.override(model=model), "diff")

    assert result == "Verdict: approve\n- All tests pass."
    assert answers == [("client.test_results", "AllowApproval")]


async def test_an_answer_that_is_not_a_review_is_a_value() -> None:
    model = agents.testing.ScriptedModel([agents.testing.reply("Looks good to me!")])

    result = await pr_reviewer.review_pr(pr_reviewer.reviewer.override(model=model), "diff")

    assert result.startswith("Invalid review: ")


def test_repository_instructions_are_appended(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "instructions.md"
    path.write_text("Check tenant isolation.")
    monkeypatch.setenv("REVIEW_INSTRUCTIONS", str(path))

    text = pr_reviewer.instructions()

    assert pr_reviewer.DEFAULT_INSTRUCTIONS in text
    assert "Check tenant isolation." in text
