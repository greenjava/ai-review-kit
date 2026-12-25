"""AI pull request reviewer entry point.

REVIEW_BACKEND selects the implementation:
- "litellm" (default): any provider/model supported by LiteLLM.
- "mistral-agents": the Mistral Agents SDK (Mistral models).

Both backends run one bounded review over BASE...HEAD, may read changed files
and the test output artifact, and post a typed verdict with one comment per
finding as a pull request review comment. They never approve and never push.
"""

from __future__ import annotations

import os

from . import common


def review_diff(diff: str) -> common.ReviewOutcome:
    backend = os.environ.get("REVIEW_BACKEND", "litellm").strip().lower() or "litellm"
    if backend == "litellm":
        from . import litellm_backend

        return litellm_backend.review_diff(diff)
    if backend == "mistral-agents":
        from . import mistral_agents_backend

        return mistral_agents_backend.review_diff(diff)
    return common.ReviewOutcome(
        body=f"Failed: unknown REVIEW_BACKEND {backend!r} (expected litellm or mistral-agents)"
    )


def should_block(outcome: common.ReviewOutcome, mode: str) -> bool:
    if mode == "never":
        return False
    if mode == "blocking":
        return outcome.blocking
    if mode == "request_changes":
        return outcome.blocking or outcome.verdict == "request_changes"
    raise ValueError(
        f"Unknown REVIEW_BLOCK_ON {mode!r} (expected blocking, request_changes or never)"
    )


def main() -> None:
    base = os.environ.get("BASE", "origin/main")
    head = os.environ.get("HEAD", "HEAD")
    diff = common.git("diff", f"{base}...{head}")
    outcome = review_diff(diff)
    common.post_review(outcome, diff)
    mode = os.environ.get("REVIEW_BLOCK_ON", "blocking").strip().lower() or "blocking"
    try:
        block = should_block(outcome, mode)
    except ValueError as exc:
        common.set_status("failure", "Invalid AI review configuration")
        print(f"::error::{exc}")
        raise SystemExit(1) from exc
    failed = outcome.verdict is None and mode != "never"
    if block or failed:
        description = (
            "Blocking AI review findings" if block else "AI review did not complete"
        )
        common.set_status("failure", description)
        message = (
            "Blocking AI review findings were found"
            if block
            else "The AI review did not complete"
        )
        print(f"::error::{message}; failing the review check.")
        raise SystemExit(1)
    common.set_status("success", "AI review passed")


if __name__ == "__main__":
    main()
