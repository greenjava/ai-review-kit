"""Shared reviewer configuration, tools inputs and GitHub posting."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_INSTRUCTIONS = (
    "You review pull requests. Read each file the diff changes with read_file. "
    "When the diff changes code or tests, read the test results with test_results. "
    "Then submit your verdict with submit_review: a short summary and one finding "
    "per issue, each with a severity (blocking, warning or suggestion), the file "
    "path, and a concise markdown comment naming the function when relevant. "
    "Only report actionable issues; skip style nitpicks."
)

TIMEOUT_SECONDS = int(os.environ.get("REVIEW_TIMEOUT", "900"))
MAX_TOOL_CHARS = int(os.environ.get("REVIEW_MAX_TOOL_CHARS", "20000"))

Severity = Literal["blocking", "warning", "suggestion"]


class Finding(BaseModel):
    severity: Severity
    file: str
    comment: str


class Review(BaseModel):
    verdict: Literal["approve", "request_changes"]
    summary: str = ""
    comments: list[Finding] = Field(default_factory=list)


@dataclass(frozen=True)
class ReviewOutcome:
    body: str
    blocking: bool = False
    verdict: str | None = None


def review_outcome(review: Review) -> ReviewOutcome:
    return ReviewOutcome(
        body=format_review(review),
        blocking=any(finding.severity == "blocking" for finding in review.comments),
        verdict=review.verdict,
    )


VERDICT_LABELS = {
    "approve": "✅ Approved",
    "request_changes": "⚠️ Changes requested",
}

SEVERITY_SECTIONS = [
    ("blocking", "🔴 Blocking"),
    ("warning", "🟡 Warning"),
    ("suggestion", "🔵 Suggestion"),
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
    lines = [
        f"## 🤖 AI code review — {VERDICT_LABELS[review.verdict]}",
        "",
    ]
    summary = review.summary.strip()
    if summary:
        lines += [summary, ""]
    if not review.comments:
        lines.append("_No findings._")
        return "\n".join(lines).rstrip()
    for severity, title in SEVERITY_SECTIONS:
        findings = [finding for finding in review.comments if finding.severity == severity]
        if not findings:
            continue
        lines += [f"### {title}", ""]
        for number, finding in enumerate(findings, start=1):
            path = finding.file.strip()
            location = f"`{path}`" if path else "_general_"
            comment = (
                finding.comment.strip().replace("\r\n", "\n").replace("\n", "\n   ")
            )
            lines += [f"{number}. **{location}** — {comment}", ""]
    lines += [
        "<sub>Advisory AI review — required CI checks and human review remain the merge gate.</sub>"
    ]
    return "\n".join(lines).rstrip()


def post(body: str) -> None:
    number = os.environ.get("PR_NUMBER")
    if not number:
        print(body)
        return
    subprocess.run(
        ["gh", "pr", "review", number, "--comment", "--body", body], check=True
    )


def set_status(state: str, description: str) -> None:
    sha = os.environ.get("REVIEW_STATUS_SHA", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not sha or not repo:
        return
    context = os.environ.get("REVIEW_STATUS_CONTEXT", "review / review").strip()
    subprocess.run(
        [
            "gh",
            "api",
            f"repos/{repo}/statuses/{sha}",
            "-f",
            f"state={state}",
            "-f",
            f"context={context or 'review / review'}",
            "-f",
            f"description={description[:140]}",
        ],
        check=True,
    )
