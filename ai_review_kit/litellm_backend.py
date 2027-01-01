"""Provider-agnostic backend using LiteLLM.

Any model/provider supported by LiteLLM can be used (OpenAI, Anthropic,
Mistral, Gemini, DeepSeek, OpenRouter, Ollama, ...), selected through
LLM_MODEL and the optional LLM_API_KEY, LLM_API_BASE and LLM_REASONING_EFFORT
environment variables.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import litellm
from pydantic import ValidationError

from .common import (
    MAX_TOOL_CHARS,
    TIMEOUT_SECONDS,
    Review,
    ReviewOutcome,
    instructions,
    read_file as read_file_at_head,
    review_outcome,
    search_code as search_code_at_head,
    test_results_file,
)

MAX_STEPS = int(os.environ.get("REVIEW_MAX_STEPS", "30"))
STEP_TIMEOUT_SECONDS = int(os.environ.get("REVIEW_STEP_TIMEOUT", "120"))

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file of the repository at the PR's head; use start_line/end_line to read large files in full chunks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repository-relative path."},
                    "start_line": {
                        "type": "integer",
                        "description": "First line to read (1-based), optional.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Last line to read (inclusive), optional.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_code",
            "description": "Search tracked files at the PR head for a literal string and return matching file, line and text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Literal text to find in the repository.",
                    }
                },
                "required": ["query"],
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
                    "summary": {
                        "type": "string",
                        "description": "Short summary of the review.",
                    },
                    "comments": {
                        "type": "array",
                        "description": "One finding per issue, naming the file and function.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "severity": {
                                    "type": "string",
                                    "enum": ["blocking", "warning", "suggestion"],
                                },
                                "file": {
                                    "type": "string",
                                    "description": "Repository-relative path, or empty for a general finding.",
                                },
                                "line": {
                                    "type": "integer",
                                    "description": "New-file line number in the diff when the finding applies to a changed line; omit otherwise.",
                                },
                                "comment": {
                                    "type": "string",
                                    "description": "Concise markdown explanation of the issue.",
                                },
                            },
                            "required": ["severity", "file", "comment"],
                        },
                    },
                },
                "required": ["verdict", "summary", "comments"],
            },
        },
    },
]


def _execute_tool(name: str, arguments: dict[str, Any]) -> tuple[str, str | None]:
    """Return (tool output, early stop message)."""
    if name == "read_file":
        path = arguments.get("path")
        if not isinstance(path, str) or not path:
            return "Error: read_file requires a string path.", None
        start_line = arguments.get("start_line")
        end_line = arguments.get("end_line")
        if start_line is not None and not isinstance(start_line, int):
            return "Error: start_line must be an integer.", None
        if end_line is not None and not isinstance(end_line, int):
            return "Error: end_line must be an integer.", None
        try:
            return read_file_at_head(path, start_line, end_line), None
        except Exception as exc:
            return f"Error: {exc}", None
    if name == "search_code":
        query = arguments.get("query")
        if not isinstance(query, str) or not query:
            return "Error: search_code requires a non-empty string query.", None
        try:
            return search_code_at_head(query), None
        except Exception as exc:
            return f"Error: {exc}", None
    if name == "test_results":
        path = test_results_file()
        if not path.exists():
            return "", f"Stopped: No test results: write them to {path}."
        return path.read_text(errors="replace")[-3000:], None
    return f"Denied: tool {name} is not allowed in CI.", None


def _assistant_message(message: Any, tool_calls: list[Any]) -> dict[str, Any]:
    assistant = {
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
    # Reasoning models such as DeepSeek V4.1 require their reasoning back on
    # later requests when tools are present; dropping it loses their plan and
    # makes them repeat tool calls until the step limit.
    reasoning_content = getattr(message, "reasoning_content", None)
    if isinstance(reasoning_content, str) and reasoning_content:
        assistant["reasoning_content"] = reasoning_content
    return assistant


def _completion_kwargs(
    messages: list[dict[str, Any]], *, force_submit: bool = False
) -> dict[str, Any]:
    model = os.environ.get("LLM_MODEL", "").strip()
    if not model:
        raise ValueError("LLM_MODEL is not set")
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": TOOLS,
        "tool_choice": (
            {"type": "function", "function": {"name": "submit_review"}}
            if force_submit
            else "auto"
        ),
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


def review_diff(diff: str, completion_fn: Any = litellm.completion) -> ReviewOutcome:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": instructions()},
        {
            "role": "user",
            "content": f"Review this pull request diff.\n\n```diff\n{diff}\n```",
        },
    ]
    deadline = time.monotonic() + TIMEOUT_SECONDS
    for step in range(MAX_STEPS):
        if time.monotonic() > deadline:
            return ReviewOutcome(body="Stopped: the review took more than 15 minutes.")
        try:
            response = completion_fn(
                **_completion_kwargs(
                    messages, force_submit=step == MAX_STEPS - 1
                )
            )
        except Exception as exc:
            return ReviewOutcome(body=f"Failed: {exc}")
        message = response.choices[0].message
        tool_calls = getattr(message, "tool_calls", None) or []
        if not tool_calls:
            content = getattr(message, "content", None)
            return ReviewOutcome(body=f"Invalid review: expected submit_review, got: {content!r}")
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
                    return ReviewOutcome(body=f"Invalid review: invalid JSON arguments: {raw_arguments!r}")
                try:
                    return review_outcome(Review.model_validate(arguments))
                except ValidationError as exc:
                    return ReviewOutcome(body=f"Invalid review: {exc}")
            if not isinstance(arguments, dict):
                output, stop = f"Error: invalid JSON arguments: {raw_arguments!r}", None
            else:
                output, stop = _execute_tool(name, arguments)
            if stop:
                return ReviewOutcome(body=stop)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": name,
                    "content": output,
                }
            )
    return ReviewOutcome(body="Stopped: the review ended without a final verdict.")


__all__ = ["MAX_TOOL_CHARS", "TOOLS", "review_diff"]
