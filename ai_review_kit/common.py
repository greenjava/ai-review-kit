"""Shared reviewer configuration, tools inputs and GitHub posting."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_INSTRUCTIONS = (
    "You review pull requests like a careful senior engineer. Read each changed file "
    "at the PR head with read_file; for large files read it fully in chunks using "
    "start_line/end_line, and use search_code to check usages, callers and related "
    "errors across the repository. When tests are relevant, read the test results "
    "with test_results. Check correctness, error propagation, ignored fields or "
    "errors, partial failures, stale async state, edge cases, resource bounds, "
    "security and misleading UI values. Submit your verdict with submit_review: a "
    "short summary and one finding per issue with severity (blocking, warning or "
    "suggestion), file path, new-file line number when it applies to a line inside the "
    "diff (changed or context line in a hunk; omit for file-wide or unchanged-file "
    "findings), and a concise markdown comment naming the function when relevant. Use blocking "
    "for real bugs, panics, data loss, security issues, wrong or unavailable data "
    "shown as valid, and failing format/lint/build/tests; report CI failures from "
    "test_results as blocking findings. Only report actionable issues; skip style "
    "nitpicks. Request changes whenever you report a blocking finding."
)

TIMEOUT_SECONDS = int(os.environ.get("REVIEW_TIMEOUT", "900"))
MAX_TOOL_CHARS = int(os.environ.get("REVIEW_MAX_TOOL_CHARS", "100000"))
MAX_SEARCH_CHARS = int(os.environ.get("REVIEW_MAX_SEARCH_CHARS", "20000"))

Severity = Literal["blocking", "warning", "suggestion"]


class Finding(BaseModel):
    severity: Severity
    file: str
    line: int | None = None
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
    review: Review | None = None


def is_inline(finding: Finding) -> bool:
    return bool(finding.file.strip()) and (
        isinstance(finding.line, int) and finding.line > 0
    )


def review_outcome(review: Review) -> ReviewOutcome:
    return ReviewOutcome(
        body=format_review(review),
        blocking=any(finding.severity == "blocking" for finding in review.comments),
        verdict=review.verdict,
        review=review,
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


def read_file(
    path: str, start_line: int | None = None, end_line: int | None = None
) -> str:
    shown = subprocess.run(
        ["git", "show", f"{os.environ.get('HEAD', 'HEAD')}:{path}"],
        capture_output=True,
        text=True,
    )
    if shown.returncode:
        raise RuntimeError(shown.stderr.strip() or f"cannot read {path}")
    content = shown.stdout
    lines = content.splitlines()
    total = len(lines)
    if start_line is not None or end_line is not None:
        start = max(start_line or 1, 1)
        end = min(end_line or total, total)
        if start > total:
            return f"[no lines: {path} has {total} lines]"
        output: list[str] = []
        size = 0
        for number, line in enumerate(lines[start - 1 : end], start=start):
            rendered = f"{number}: {line}"
            if output and size + len(rendered) + 1 > MAX_TOOL_CHARS:
                output.append(
                    f"[truncated at line {number - 1}; call read_file with start_line={number}]"
                )
                return "\n".join(output)
            output.append(rendered)
            size += len(rendered) + 1
        return "\n".join(output)
    if len(content) <= MAX_TOOL_CHARS:
        return content
    output = []
    size = 0
    for number, line in enumerate(lines, start=1):
        if output and size + len(line) + 1 > MAX_TOOL_CHARS:
            output.append(
                f"[truncated: showing lines 1-{number - 1} of {total}; "
                f"call read_file with start_line={number} to continue]"
            )
            break
        output.append(line)
        size += len(line) + 1
    return "\n".join(output)


def search_code(query: str) -> str:
    result = subprocess.run(
        [
            "git",
            "grep",
            "-n",
            "-I",
            "-F",
            "-e",
            query,
            os.environ.get("HEAD", "HEAD"),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode == 1:
        return "No matches."
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git grep failed")
    text = result.stdout
    if len(text) > MAX_SEARCH_CHARS:
        text = (
            text[:MAX_SEARCH_CHARS]
            + f"\n[truncated at {MAX_SEARCH_CHARS} characters]"
        )
    return text


def format_review(
    review: Review,
    exclude_inline: bool = False,
    exclude_ids: set[int] | None = None,
    inline_count: int | None = None,
) -> str:
    excluded = exclude_ids or set()
    if inline_count is None:
        inline_count = (
            sum(1 for finding in review.comments if is_inline(finding))
            if exclude_inline
            else 0
        )
    comments = [
        finding
        for finding in review.comments
        if id(finding) not in excluded
        and not (exclude_inline and is_inline(finding))
    ]
    lines = [
        f"## 🤖 AI code review — {VERDICT_LABELS[review.verdict]}",
        "",
    ]
    summary = review.summary.strip()
    if summary:
        lines += [summary, ""]
    if not comments:
        if inline_count:
            lines.append(f"_{inline_count} finding(s) posted as inline comments._")
        else:
            lines.append("_No findings._")
        return "\n".join(lines).rstrip()
    for severity, title in SEVERITY_SECTIONS:
        findings = [finding for finding in comments if finding.severity == severity]
        if not findings:
            continue
        lines += [f"### {title}", ""]
        for number, finding in enumerate(findings, start=1):
            path = finding.file.strip()
            if path and finding.line and finding.line > 0:
                location = f"`{path}:{finding.line}`"
            else:
                location = f"`{path}`" if path else "_general_"
            comment = (
                finding.comment.strip().replace("\r\n", "\n").replace("\n", "\n   ")
            )
            lines += [f"{number}. **{location}** — {comment}", ""]
    if inline_count:
        lines += ["", f"_{inline_count} finding(s) posted as inline comments._"]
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
        ["gh", "pr", "review", number, "--comment", "--body-file", "-"],
        input=body,
        text=True,
        check=True,
    )


def diff_valid_lines(diff: str) -> dict[str, set[int]]:
    """Map new-file paths to new-file line numbers present in diff hunks."""
    files: dict[str, set[int]] = {}
    current: str | None = None
    new_line: int | None = None
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            current = None
            new_line = None
            continue
        if raw.startswith("+++ b/"):
            current = raw[6:].strip().removeprefix("./")
            files.setdefault(current, set())
            continue
        if raw.startswith("+++ ") or raw.startswith("--- "):
            continue
        if raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            new_line = int(match.group(1)) if match and current else None
            continue
        if current is None or new_line is None:
            continue
        if raw.startswith("+"):
            files[current].add(new_line)
            new_line += 1
        elif raw.startswith(" "):
            files[current].add(new_line)
            new_line += 1
        elif raw.startswith("-") or raw.startswith("\\"):
            continue
    return files


def post_review(outcome: ReviewOutcome, diff: str = "") -> None:
    number = os.environ.get("PR_NUMBER")
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    review = outcome.review
    valid_lines = diff_valid_lines(diff) if diff else None
    inline = []
    if review is not None:
        for finding in review.comments:
            if not is_inline(finding):
                continue
            if valid_lines is not None:
                path = finding.file.strip().removeprefix("./")
                if finding.line not in valid_lines.get(path, set()):
                    continue
            inline.append(finding)
    if not number or not repo or not inline or review is None:
        post(outcome.body)
        return
    payload: dict[str, object] = {
        "event": "COMMENT",
        "body": format_review(
            review,
            exclude_ids={id(finding) for finding in inline},
            inline_count=len(inline),
        ),
        "comments": [
            {
                "path": finding.file.strip(),
                "line": finding.line,
                "side": "RIGHT",
                "body": f"**{dict(SEVERITY_SECTIONS)[finding.severity]}**\n\n"
                + finding.comment.strip(),
            }
            for finding in inline
        ],
    }
    head = os.environ.get("HEAD", "").strip()
    if head:
        payload["commit_id"] = head
    result = subprocess.run(
        [
            "gh",
            "api",
            "--method",
            "POST",
            f"repos/{repo}/pulls/{number}/reviews",
            "--input",
            "-",
        ],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        print(
            "::warning::Failed to post inline comments "
            f"({result.stderr.strip()}); falling back to a single review comment."
        )
        post(outcome.body)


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
    marker = os.environ.get("REVIEW_STATUS_MARKER", "").strip()
    if marker:
        Path(marker).write_text("posted\n")
