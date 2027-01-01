# Changelog

All notable changes to `ai-review-kit` are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.6.4] - 2027-01-01

### Fixed

- Stream the fallback review comment body through `gh pr review --body-file -`
  instead of passing it as a command-line argument, so large reviews no longer
  fail with `OSError: [Errno 7] Argument list too long: 'gh'`.

## [0.6.3] - 2027-01-01

### Fixed

- Raise the LiteLLM review step budget from 12 to 30 and force the
  `submit_review` tool on the final step, so large pull requests that need more
  file reads still return a verdict instead of stopping without one.

## [0.6.2] - 2027-01-01

### Fixed

- Replay the assistant `reasoning_content` across tool-call iterations in the
  LiteLLM backend. Reasoning models such as DeepSeek V4.1 Flash on OpenRouter
  require their previous reasoning back when tools are present; dropping it lost
  their plan and made them repeat tool calls until the step limit without a
  final verdict.

## [0.6.1] - 2026-12-25

### Fixed

- Validate inline comment line numbers against the PR diff before calling the
  GitHub reviews API. Findings on unchanged files or lines outside diff hunks
  stay in the review summary with `file:line`, so one invalid inline location no
  longer rejects the whole review and loses all inline comments.
- Clarify prompt guidance that inline line numbers must belong to diff hunks.

## [0.6.0] - 2026-12-24

### Added

- `read_file` accepts optional `start_line`/`end_line` ranges with line numbers
  and continuation notes; the default read cap rises to 100000 characters so
  large files can be reviewed in full chunks.
- `search_code` tool runs a literal `git grep` at the PR head so the reviewer can
  verify usages, callers and related error fields across the repository.
- Stronger review instructions: read changed files completely in chunks, search
  cross-file usages, check error propagation, partial failures, stale async
  state, misleading unavailable values, Kubernetes/Rust semantics, and report
  failing format/lint/build/tests as blocking findings.

## [0.5.1] - 2026-12-24

### Fixed

- Authorized review attempts now post a `pending` commit status before setup
  and model work, and record `failure` if setup, execution or cancellation
  prevents completion, so an earlier skipped success cannot mask a failed
  review attempt.
- Review status posting writes a marker used to avoid overwriting a blocking
  failure status with a generic failure.

## [0.5.0] - 2026-12-24

### Added

- Inline pull request review comments with diff context for findings that
  include a new-file line number; findings without a line stay in the review
  summary, and posting falls back to a single review comment if GitHub rejects
  an inline location.
- Optional GitHub App bot identity via the `app_id` input and
  `APP_PRIVATE_KEY` secret using `actions/create-github-app-token`, so reviews
  appear under `<app-name>[bot]` instead of `github-actions[bot]`.
- `line` field on findings and prompt guidance to report changed-line numbers.

## [0.4.2] - 2026-12-24

### Fixed

- Pass the pull request head SHA as `HEAD` to the review step so the reviewer
  diffs and reads files at the PR head instead of the default branch checkout.

## [0.4.1] - 2026-12-24

### Added

- The review workflow posts a commit status on the PR head (`review / review`
  by default, configurable with `status_context`) so branch protection can
  require it; unauthorized reviews report a successful skipped status.
- Caller examples grant `statuses: write` for the review job.

### Fixed

- Read PR metadata through the REST API in the authorization step because
  `gh pr view --json` does not expose `authorAssociation`.
- Pass `GH_TOKEN` to the review step so the reviewer can post comments and
  commit statuses.

## [0.4.0] - 2026-12-24

### Added

- Merge-gate threshold input `block_on` (`blocking` by default,
  `request_changes` or `never`). The review check fails after posting its comment
  when findings reach the threshold, so requiring the check in branch protection
  or rulesets blocks merging.
- Review outcomes now carry the verdict and whether blocking findings were
  reported.

## [0.3.0] - 2026-12-24

### Added

- Tag-driven `Release` workflow: validates the tag format and that the tag is
  on the default branch, extracts the matching `CHANGELOG.md` section and
  creates the GitHub release with it.
- Readable Markdown review comments grouped by severity, with a verdict header,
  summary, file locations and an advisory footer.

### Changed

- Typed review schema now includes a `summary` and findings with `severity`
  (`blocking`, `warning`, `suggestion`), `file` and `comment` for both backends.
- Reviewer prompt asks for actionable findings only, one per issue, and skips
  style nitpicks.

## [0.2.0] - 2026-12-24

Initial public release.

### Added

- Two reusable GitHub workflows:
  - `tests.yml` runs repository tests on `pull_request` without secrets and
    uploads the test output artifact.
  - `review.yml` reviews pull requests from the default branch via
    `workflow_run`, validates the artifact PR number and tested head SHA, and
    posts a review comment.
- Provider-agnostic `litellm` backend supporting any LiteLLM model/provider
  (`openai/<model>`, `anthropic/<model>`, `mistral/<model>`, `gemini/<model>`,
  `openrouter/<provider>/<model>`, `ollama/<model>`, OpenAI-compatible
  endpoints via `api_base`).
- Optional `mistral-agents` backend using the Mistral Agents SDK: native harness,
  tool approval policy, typed structured output, session timeout and
  cancellation, configurable reasoning effort.
- Repository-specific review instructions read from `.github/ai-review.md` on
  the default branch.
- Authorization gate before any model call or secret use:
  - `allowed_associations` defaults to `OWNER,MEMBER,COLLABORATOR`;
  - `allowed_authors` lists extra logins;
  - `opt_in_label` (default `ai-review`) allows maintainers to opt in a
    contributor pull request.
- Scripted tests for both backends (no API key required) and examples for a
  minimal repository and Atrium.

### Security

- Pull request code never runs with secrets; tests and review run in separate
  workflows.
- Least-privilege permissions: `contents: read` for tests; `actions: read`,
  `contents: read`, `pull-requests: write` for review.
- Reviewer tools are read-only (`read_file` at PR head, `test_results` when the
  artifact exists); unknown tools are denied; reviews are posted as comments,
  never approvals.
- API keys are only passed to the authorized review step; unauthorized reviews
  skip dependency installation and model calls.
