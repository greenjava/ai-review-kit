"""Provider-agnostic AI pull request reviewer.

The review runs as one bounded tool-calling loop over BASE...HEAD. The model may
read files at the PR head, read the test output artifact, and submit a typed
verdict. It never pushes and never approves. Any model/provider supported by
LiteLLM can be used (OpenAI, Anthropic, Mistral, Gemini, DeepSeek, OpenRouter,
Ollama, ...), selected through LLM_MODEL and the optional LLM_API_KEY,
LLM_API_BASE and LLM_REASONING_EFFORT environment variables.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Literal

import litellm
from pydantic import BaseModel, ValidationError

DEFAULT_INSTRUCTIONS = (
    "You review pull requests. Read each file the diff changes with read_file. "
    "When the diff changes code or tests, read the test results with test_results. "
    "Then submit your verdict with submit_review, with one comment per finding "
    "that names the file and the function."
)

MAX_STEPS = int(os.environ.get("REVIEW_MAX_STEPS", "12"))
TIMEOUT_SECONDS = int(os.environ.get("REVIEW_TIMEOUT", "900"))
STEP_TIMEOUT_SECONDS = int(os.environ.get("REVIEW_STEP_TIMEOUT", "120"))
MAX_TOOL_CHARS = int(os.environ.get("REVIEW_MAX_TOOL_CHARS", "20000"))


class Review(BaseModel):
    verdict: Literal["approve", "request_changes"]
    comments: list[str]


TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file of the repository at the PR's head.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repository-relative path."}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "test_results",
            "description": "The output of the PR's tests, from the run that ran them.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_review",
            "description": "Submit the final review of the pull request.",
            "parameters": {
                "type": "object",
                "properties": {
                    "verdict": {
                        "type": "string",
                        "enum": ["approve", "request_changes"],
                    },
                    "comments": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "One comment per finding, naming the file and function.",
                    },
                },
                "required": ["verdict", "comments"],
            },
        },
    },
]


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


def read_file(path: str) -> str:
    shown = subprocess.run(
        ["git", "show", f"{os.environ.get('HEAD', 'HEAD')}:{path}"],
        capture_output=True,
        text=True,
    )
    if shown.returncode:
        raise RuntimeError(shown.stderr.strip() or f"cannot read {path}")
    content = shown.stdout
    if len(content) > MAX_TOOL_CHARS:
        content = content[:MAX_TOOL_CHARS] + f"\n[truncated at {MAX_TOOL_CHARS} characters]"
    return content


def format_review(review: Review) -> str:
    return "\n".join(
        [f"Verdict: {review.verdict}", *(f"- {comment}" for comment in review.comments)]
    )


def _execute_tool(name: str, arguments: dict[str, Any]) -> tuple[str, str | None]:
    """Return (tool output, early stop message)."""
    if name == "read_file":
        path = arguments.get("path")
        if not isinstance(path, str) or not path:
            return "Error: read_file requires a string path.", None
        try:
            return read_file(path), None
        except Exception as exc:
            return f"Error: {exc}", None
    if name == "test_results":
        path = test_results_file()
        if not path.exists():
            return "", f"Stopped: No test results: write them to {path}."
        return path.read_text(errors="replace")[-3000:], None
    return f"Denied: tool {name} is not allowed in CI.", None


def _assistant_message(message: Any, tool_calls: list[Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": getattr(message, "content", None) or "",
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments or "{}",
                },
            }
            for call in tool_calls
        ],
    }


def _completion_kwargs(messages: list[dict[str, Any]]) -> dict[str, Any]:
    model = os.environ.get("LLM_MODEL", "").strip()
    if not model:
        raise ValueError("LLM_MODEL is not set")
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": TOOLS,
        "tool_choice": "auto",
        "timeout": STEP_TIMEOUT_SECONDS,
    }
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if api_key:
        kwargs["api_key"] = api_key
    api_base = os.environ.get("LLM_API_BASE", "").strip()
    if api_base:
        kwargs["base_url"] = api_base
    effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
    if effort:
        kwargs["reasoning_effort"] = effort
    return kwargs


def review_diff(
    diff: str, completion_fn: Any = litellm.completion
) -> str:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": instructions()},
        {
            "role": "user",
            "content": f"Review this pull request diff.\n\n```diff\n{diff}\n```",
        },
    ]
    deadline = time.monotonic() + TIMEOUT_SECONDS
    for _ in range(MAX_STEPS):
        if time.monotonic() > deadline:
            return "Stopped: the review took more than 15 minutes."
        try:
            response = completion_fn(**_completion_kwargs(messages))
        except Exception as exc:
            return f"Failed: {exc}"
        message = response.choices[0].message
        tool_calls = getattr(message, "tool_calls", None) or []
        if not tool_calls:
            content = getattr(message, "content", None)
            return f"Invalid review: expected submit_review, got: {content!r}"
        messages.append(_assistant_message(message, tool_calls))
        for call in tool_calls:
            name = call.function.name
            raw_arguments = call.function.arguments or "{}"
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError:
                arguments = None
            if name == "submit_review":
                if not isinstance(arguments, dict):
                    return f"Invalid review: invalid JSON arguments: {raw_arguments!r}"
                try:
                    return format_review(Review.model_validate(arguments))
                except ValidationError as exc:
                    return f"Invalid review: {exc}"
            if not isinstance(arguments, dict):
                output, stop = f"Error: invalid JSON arguments: {raw_arguments!r}", None
            else:
                output, stop = _execute_tool(name, arguments)
            if stop:
                return stop
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": name,
                    "content": output,
                }
            )
    return "Stopped: the review ended without a final verdict."


def post(body: str) -> None:
    number = os.environ.get("PR_NUMBER")
    if not number:
        print(body)
        return
    subprocess.run(
        ["gh", "pr", "review", number, "--comment", "--body", body], check=True
    )


def main() -> None:
    base = os.environ.get("BASE", "origin/main")
    head = os.environ.get("HEAD", "HEAD")
    diff = git("diff", f"{base}...{head}")
    post(review_diff(diff))


if __name__ == "__main__":
    main()
