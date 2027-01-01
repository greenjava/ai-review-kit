"""Tests of the PR reviewer with scripted models (no API key)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from mistralai import agents

import ai_review_kit.common as common
import ai_review_kit.litellm_backend as litellm_backend
import ai_review_kit.mistral_agents_backend as mistral_agents_backend
import ai_review_kit.pr_reviewer as pr_reviewer


def tool_call(name: str, arguments: dict[str, object], call_id: str = "call_1"):
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )


def response(
    *tool_calls, content: str | None = None, reasoning_content: str | None = None
):
    message = SimpleNamespace(content=content, tool_calls=list(tool_calls))
    if reasoning_content is not None:
        message.reasoning_content = reasoning_content
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class ScriptedCompletion:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("unexpected model call")
        return self.responses.pop(0)


def init_git_repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    (tmp_path / "more.py").write_text("original\n")
    subprocess.run(["git", "add", "more.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=tmp_path, check=True)


def sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TEST_RESULTS", raising=False)
    monkeypatch.setenv("LLM_MODEL", "openai/test-model")
    monkeypatch.setenv("REVIEW_INSTRUCTIONS", str(tmp_path / "missing.md"))


# --- LiteLLM backend -------------------------------------------------------


def test_litellm_read_is_allowed_and_missing_test_results_stop_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    init_git_repo(tmp_path)
    completion = ScriptedCompletion(
        [
            response(tool_call("read_file", {"path": "more.py"})),
            response(tool_call("test_results", {}, "call_2")),
        ]
    )

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("Stopped: ")
    assert result.body.endswith("No test results: write them to test-results.txt.")
    tool_messages = [
        message
        for call in completion.calls
        for message in call["messages"]
        if message["role"] == "tool"
    ]
    assert tool_messages[0]["content"] == "original\n"


def test_litellm_with_test_results_submit_review_returns_the_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    (tmp_path / "test-results.txt").write_text("42 passed in 1.20s\n")
    completion = ScriptedCompletion(
        [
            response(tool_call("test_results", {})),
            response(
                tool_call(
                    "submit_review",
                    {"verdict": "approve", "summary": "All good.", "comments": [{"severity": "suggestion", "file": "more.py", "comment": "All tests pass."}]},
                    "call_2",
                )
            ),
        ]
    )

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("## 🤖 AI code review — ✅ Approved")
    assert "All good." in result.body
    assert "### 🔵 Suggestion" in result.body
    assert "1. **`more.py`** — All tests pass." in result.body
    assert result.blocking is False
    tool_messages = [
        message
        for call in completion.calls
        for message in call["messages"]
        if message["role"] == "tool"
    ]
    assert tool_messages[0]["content"] == "42 passed in 1.20s\n"


def test_litellm_answer_without_tool_call_is_an_invalid_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    completion = ScriptedCompletion([response(content="Looks good to me!")])

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("Invalid review: ")


def test_litellm_replays_reasoning_content_on_assistant_messages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    init_git_repo(tmp_path)
    completion = ScriptedCompletion(
        [
            response(
                tool_call("read_file", {"path": "more.py"}),
                reasoning_content="Read more.py first.",
            ),
            response(
                tool_call(
                    "submit_review",
                    {"verdict": "approve", "summary": "All good.", "comments": []},
                    "call_2",
                ),
                reasoning_content="Now submit.",
            ),
        ]
    )

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("## 🤖 AI code review — ✅ Approved")
    assistant_messages = [
        message
        for message in completion.calls[1]["messages"]
        if message["role"] == "assistant"
    ]
    assert assistant_messages[0]["reasoning_content"] == "Read more.py first."
    assert assistant_messages[0]["tool_calls"][0]["function"]["name"] == "read_file"


def test_litellm_last_step_forces_submit_review_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    init_git_repo(tmp_path)
    monkeypatch.setattr(litellm_backend, "MAX_STEPS", 2)
    completion = ScriptedCompletion(
        [
            response(tool_call("read_file", {"path": "more.py"})),
            response(
                tool_call(
                    "submit_review",
                    {"verdict": "approve", "summary": "All good.", "comments": []},
                    "call_2",
                )
            ),
        ]
    )

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("## 🤖 AI code review — ✅ Approved")
    assert completion.calls[0]["tool_choice"] == "auto"
    assert completion.calls[1]["tool_choice"] == {
        "type": "function",
        "function": {"name": "submit_review"},
    }


def test_litellm_unknown_tools_are_denied_and_the_review_can_continue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    completion = ScriptedCompletion(
        [
            response(tool_call("push_fix", {"path": "more.py", "content": "x"})),
            response(
                tool_call(
                    "submit_review",
                    {"verdict": "request_changes", "summary": "One issue.", "comments": [{"severity": "blocking", "file": "more.py", "comment": "more.py, f: bug."}]},
                    "call_2",
                )
            ),
        ]
    )

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body.startswith("## 🤖 AI code review — ⚠️ Changes requested")
    assert "One issue." in result.body
    assert "### 🔴 Blocking" in result.body
    assert "1. **`more.py`** — more.py, f: bug." in result.body
    assert result.blocking is True
    tool_messages = [
        message
        for call in completion.calls
        for message in call["messages"]
        if message["role"] == "tool"
    ]
    assert tool_messages[0]["content"].startswith("Denied:")


def test_litellm_provider_settings_are_passed_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    monkeypatch.setenv("LLM_MODEL", "openrouter/vendor/model")
    monkeypatch.setenv("LLM_API_KEY", "secret")
    monkeypatch.setenv("LLM_API_BASE", "https://example.invalid/v1")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "low")
    completion = ScriptedCompletion(
        [
            response(
                tool_call(
                    "submit_review",
                    {"verdict": "approve", "summary": "No issues.", "comments": []},
                )
            )
        ]
    )

    litellm_backend.review_diff("diff", completion_fn=completion)

    call = completion.calls[0]
    assert call["model"] == "openrouter/vendor/model"
    assert call["api_key"] == "secret"
    assert call["base_url"] == "https://example.invalid/v1"
    assert call["reasoning_effort"] == "low"


def test_litellm_missing_model_fails_cleanly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sandbox(monkeypatch, tmp_path)
    monkeypatch.delenv("LLM_MODEL")
    completion = ScriptedCompletion([])

    result = litellm_backend.review_diff("diff", completion_fn=completion)

    assert result.body == "Failed: LLM_MODEL is not set"


# --- Mistral Agents SDK backend -------------------------------------------


def sdk_tool(name: str, arguments: dict[str, str]) -> agents.testing.ToolCallStep:
    return agents.testing.run_typescript(
        f"return await tools.client.{name}({json.dumps(arguments)});"
    )


def sdk_review(verdict: str, comment: str) -> agents.testing.ReplyStep:
    return agents.testing.reply(json.dumps({"verdict": verdict, "summary": "Summary.", "comments": [{"severity": "warning", "file": "more.py", "comment": comment}]}))


def sdk_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TEST_RESULTS", raising=False)
    monkeypatch.setenv("LLM_MODEL", "mistral-5-flash")
    monkeypatch.setenv("REVIEW_INSTRUCTIONS", str(tmp_path / "missing.md"))


def test_mistral_agents_without_test_results_stops_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sdk_sandbox(monkeypatch, tmp_path)
    model = agents.testing.ScriptedModel([sdk_tool("test_results", {})])
    agent = mistral_agents_backend.build_agent().override(model=model)

    result = mistral_agents_backend.review_diff("diff", agent=agent)

    assert result.body.startswith("Stopped: ")
    assert result.body.endswith("No test results: write them to test-results.txt.")
    model.assert_consumed()


def test_mistral_agents_with_test_results_returns_a_typed_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sdk_sandbox(monkeypatch, tmp_path)
    (tmp_path / "test-results.txt").write_text("42 passed in 1.20s\n")
    model = agents.testing.ScriptedModel(
        [
            sdk_tool("test_results", {}),
            sdk_review("approve", "All tests pass."),
        ]
    )
    agent = mistral_agents_backend.build_agent().override(model=model)

    result = mistral_agents_backend.review_diff("diff", agent=agent)

    assert result.body.startswith("## 🤖 AI code review — ✅ Approved")
    assert "Summary." in result.body
    assert "1. **`more.py`** — All tests pass." in result.body
    model.assert_consumed()


def test_mistral_agents_invalid_answer_is_a_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sdk_sandbox(monkeypatch, tmp_path)
    model = agents.testing.ScriptedModel([agents.testing.reply("Looks good to me!")])
    agent = mistral_agents_backend.build_agent().override(model=model)

    result = mistral_agents_backend.review_diff("diff", agent=agent)

    assert result.body.startswith("Invalid review: ")


# --- Shared behavior and backend dispatch ----------------------------------


def test_repository_instructions_are_appended(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "instructions.md"
    path.write_text("Check tenant isolation.")
    monkeypatch.setenv("REVIEW_INSTRUCTIONS", str(path))

    text = common.instructions()

    assert common.DEFAULT_INSTRUCTIONS in text
    assert "Check tenant isolation." in text


def test_unknown_backend_fails_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_BACKEND", "unknown")

    result = pr_reviewer.review_diff("diff")

    assert result.body.startswith("Failed: unknown REVIEW_BACKEND")


def test_format_review_groups_findings_by_severity() -> None:
    review = common.Review(
        verdict="request_changes",
        summary="Two issues.",
        comments=[
            common.Finding(severity="suggestion", file="b.py", comment="nit"),
            common.Finding(
                severity="blocking", file="a.py", comment="first line\nsecond line"
            ),
            common.Finding(severity="warning", file="", comment="general warning"),
        ],
    )

    text = common.format_review(review)

    assert (
        text.index("### 🔴 Blocking")
        < text.index("### 🟡 Warning")
        < text.index("### 🔵 Suggestion")
    )
    assert "1. **`a.py`** — first line\n   second line" in text
    assert "1. **_general_** — general warning" in text
    assert "Advisory AI review" in text


def test_format_review_without_findings() -> None:
    text = common.format_review(common.Review(verdict="approve"))

    assert text.startswith("## 🤖 AI code review — ✅ Approved")
    assert "_No findings._" in text


def test_read_file_ranges_and_truncation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    init_git_repo(tmp_path)
    (tmp_path / "lines.txt").write_text("one\ntwo\nthree\n")
    subprocess.run(["git", "add", "lines.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "lines"], cwd=tmp_path, check=True)

    assert common.read_file("lines.txt", 2, 3) == "2: two\n3: three"
    monkeypatch.setattr(common, "MAX_TOOL_CHARS", 10)
    truncated = common.read_file("lines.txt")
    assert "one\ntwo" in truncated
    assert "start_line=3" in truncated


def test_search_code_finds_literal_usages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    init_git_repo(tmp_path)
    (tmp_path / "lines.txt").write_text("one\ntwo\nthree\n")
    subprocess.run(["git", "add", "lines.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "lines"], cwd=tmp_path, check=True)

    result = common.search_code("two")

    assert "lines.txt" in result
    assert "two" in result
    assert common.search_code("not-present-anywhere") == "No matches."


def test_format_review_can_exclude_inline_findings() -> None:
    review = common.Review(
        verdict="request_changes",
        summary="One inline, one general.",
        comments=[
            common.Finding(
                severity="blocking", file="src/lib.rs", line=12, comment="bug"
            ),
            common.Finding(severity="warning", file="", comment="general warning"),
        ],
    )

    text = common.format_review(review, exclude_inline=True)

    assert "### 🔴 Blocking" not in text
    assert "### 🟡 Warning" in text
    assert "general warning" in text
    assert "1 finding(s) posted as inline comments." in text


def test_post_review_posts_inline_comments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PR_NUMBER", "10")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("HEAD", "abc123")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(common.subprocess, "run", fake_run)
    outcome = common.review_outcome(
        common.Review(
            verdict="request_changes",
            summary="One inline, one general.",
            comments=[
                common.Finding(
                    severity="blocking", file="src/lib.rs", line=12, comment="bug"
                ),
                common.Finding(severity="warning", file="", comment="general warning"),
            ],
        )
    )

    common.post_review(outcome)

    args, kwargs = calls[0]
    assert args[:4] == ["gh", "api", "--method", "POST"]
    payload = json.loads(kwargs["input"])
    assert payload["commit_id"] == "abc123"
    assert payload["event"] == "COMMENT"
    assert payload["comments"] == [
        {
            "path": "src/lib.rs",
            "line": 12,
            "side": "RIGHT",
            "body": "**🔴 Blocking**\n\nbug",
        }
    ]
    assert "general warning" in payload["body"]
    assert "1 finding(s) posted as inline comments." in payload["body"]


def test_post_review_streams_large_fallback_body_via_stdin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PR_NUMBER", "10")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(common.subprocess, "run", fake_run)
    body = "x" * 200_000

    common.post(body)

    args, kwargs = calls[0]
    assert args == ["gh", "pr", "review", "10", "--comment", "--body-file", "-"]
    assert kwargs["input"] == body
    assert all(body not in arg for arg in args)


def test_post_review_validates_inline_lines_against_diff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PR_NUMBER", "10")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("HEAD", "abc123")
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(common.subprocess, "run", fake_run)
    diff = """diff --git a/app.rs b/app.rs
--- a/app.rs
+++ b/app.rs
@@ -8,2 +8,3 @@
 context
+added
 tail
"""
    outcome = common.review_outcome(
        common.Review(
            verdict="request_changes",
            summary="Two findings.",
            comments=[
                common.Finding(
                    severity="blocking", file="app.rs", line=9, comment="changed line"
                ),
                common.Finding(
                    severity="warning", file="other.rs", line=12, comment="not in diff"
                ),
            ],
        )
    )

    common.post_review(outcome, diff)

    payload = json.loads(calls[0][1]["input"])
    assert payload["comments"] == [
        {
            "path": "app.rs",
            "line": 9,
            "side": "RIGHT",
            "body": "**🔴 Blocking**\n\nchanged line",
        }
    ]
    assert "`other.rs:12`" in payload["body"]
    assert "not in diff" in payload["body"]


def test_should_block_modes() -> None:
    blocking = common.ReviewOutcome(
        body="", blocking=True, verdict="request_changes"
    )
    warning = common.ReviewOutcome(
        body="", blocking=False, verdict="request_changes"
    )
    approved = common.ReviewOutcome(body="", blocking=False, verdict="approve")

    assert pr_reviewer.should_block(blocking, "blocking") is True
    assert pr_reviewer.should_block(warning, "blocking") is False
    assert pr_reviewer.should_block(warning, "request_changes") is True
    assert pr_reviewer.should_block(approved, "request_changes") is False
    assert pr_reviewer.should_block(blocking, "never") is False
    with pytest.raises(ValueError):
        pr_reviewer.should_block(blocking, "unknown")


def test_main_fails_when_blocking_findings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_BLOCK_ON", "blocking")
    monkeypatch.setattr(common, "git", lambda *args: "diff")
    posted: list[str] = []
    monkeypatch.setattr(common, "post", posted.append)
    monkeypatch.setattr(
        pr_reviewer,
        "review_diff",
        lambda diff: common.ReviewOutcome(
            body="body", blocking=True, verdict="request_changes"
        ),
    )

    with pytest.raises(SystemExit) as exc:
        pr_reviewer.main()

    assert exc.value.code == 1
    assert posted == ["body"]


def test_set_status_posts_commit_status(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setenv("REVIEW_STATUS_SHA", "abc123")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("REVIEW_STATUS_CONTEXT", "review / review")
    monkeypatch.setattr(
        common.subprocess,
        "run",
        lambda args, check: calls.append(args),
    )

    common.set_status("failure", "Blocking AI review findings")

    assert calls == [
        [
            "gh",
            "api",
            "repos/owner/repo/statuses/abc123",
            "-f",
            "state=failure",
            "-f",
            "context=review / review",
            "-f",
            "description=Blocking AI review findings",
        ]
    ]


def test_main_fails_when_review_did_not_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REVIEW_BLOCK_ON", "blocking")
    monkeypatch.setattr(common, "git", lambda *args: "diff")
    posted: list[str] = []
    monkeypatch.setattr(common, "post", posted.append)
    monkeypatch.setattr(common, "set_status", lambda *args: None)
    monkeypatch.setattr(
        pr_reviewer,
        "review_diff",
        lambda diff: common.ReviewOutcome(body="Failed: model error"),
    )

    with pytest.raises(SystemExit) as exc:
        pr_reviewer.main()

    assert exc.value.code == 1
    assert posted == ["Failed: model error"]


def test_main_succeeds_when_advisory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REVIEW_BLOCK_ON", "never")
    monkeypatch.setattr(common, "git", lambda *args: "diff")
    posted: list[str] = []
    monkeypatch.setattr(common, "post", posted.append)
    monkeypatch.setattr(
        pr_reviewer,
        "review_diff",
        lambda diff: common.ReviewOutcome(
            body="body", blocking=True, verdict="request_changes"
        ),
    )

    pr_reviewer.main()

    assert posted == ["body"]
