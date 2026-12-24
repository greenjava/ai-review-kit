"""Shared reviewer configuration, tools inputs and GitHub posting."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

DEFAULT_INSTRUCTIONS = (
    "You review pull requests. Read each file the diff changes with read_file. "
    "When the diff changes code or tests, read the test results with test_results. "
    "Then submit your verdict, with one comment per finding that names the file "
    "and the function."
)

TIMEOUT_SECONDS = int(os.environ.get("REVIEW_TIMEOUT", "900"))
MAX_TOOL_CHARS = int(os.environ.get("REVIEW_MAX_TOOL_CHARS", "20000"))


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


def post(body: str) -> None:
    number = os.environ.get("PR_NUMBER")
    if not number:
        print(body)
        return
    subprocess.run(
        ["gh", "pr", "review", number, "--comment", "--body", body], check=True
    )
