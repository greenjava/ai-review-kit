# ai-review-kit

Reusable AI pull request reviewer for GitHub with pluggable backends:

- **`litellm`** (default): provider-agnostic model layer based on
  [LiteLLM](https://docs.litellm.ai/). Any provider and model LiteLLM supports
  can be used, such as OpenAI, Anthropic, Mistral, Google Gemini, DeepSeek,
  OpenRouter or Ollama.
- **`mistral-agents`**: optional backend for Mistral models using the
  [Mistral Agents SDK](https://docs.mistral.ai/studio/agents/), with its native
  harness, tool approval policy, structured output and session handling.

Packaged as two reusable workflows so any repository can enable it with two
small stub workflows, a backend/model choice and an API key secret.

## Features

- One typed review per pull request: a Markdown comment with verdict header
  (`✅ Approved` / `⚠️ Changes requested`), summary, and findings grouped by
  severity (`blocking`, `warning`, `suggestion`). Findings tied to a changed
  line are posted as inline review comments with the diff context; the rest
  stay in the summary.
- The agent can read files at the PR head (in line ranges for large files),
  search the repository at the PR head for usages, read the test output, and
  submit its verdict; any other tool call and pushes are denied.
- Tests run in a separate workflow without secrets, and the review runs from the
  default branch via `workflow_run`, so pull requests from forks are reviewed
  without exposing the API key to pull request code.
- Backend, provider and model are chosen per repository through workflow inputs;
  the kit defaults to no provider.
- Repository-specific review rules in `.github/ai-review.md` on the default
  branch.

## Quick start

1. Store your provider API key as a repository (or organization) secret, for
   example `LLM_API_KEY` or your provider's own secret name.
2. Copy the two workflows from
   [`examples/minimal/.github/workflows/`](examples/minimal/.github/workflows/)
   into `.github/workflows/`, set `model` and the secret mapping, and adjust
   `test_command` and toolchain versions. For Mistral with the Agents SDK, see
   [`examples/atrium/.github/workflows/`](examples/atrium/.github/workflows/).
3. Add `.github/ai-review.md` on the default branch with your review rules
   (optional; see [`examples/minimal/.github/ai-review.md`](examples/minimal/.github/ai-review.md)).

The examples pin the reusable workflows to the `v0.6.1` tag; prefer pinning to
a full commit SHA if you need immutability. The review workflow checks out its
own Python code at the exact workflow commit (`job.workflow_sha`), so no
version needs to be repeated inside the kit.

The tests workflow triggers on pull requests and runs your test command with no
secrets, uploading `test-results`. The review workflow triggers on completion of
the tests workflow and calls the reusable review workflow. The `workflows` value
in the review workflow (`["AI review tests"]`) must match the `name` of your
tests workflow.

GitHub only triggers a `workflow_run` workflow present on the repository's
default branch. Land the workflows on the default branch before expecting
reviews on pull requests; when the default branch is different from the target
branch (for example `dev`), merge the workflow files there first.

## Backends

### `litellm` (default)

The `model` input is a LiteLLM model ID. Examples:

| Provider | Model ID pattern | Key / endpoint |
|---|---|---|
| Anthropic | `anthropic/<model>` | `LLM_API_KEY` |
| Google Gemini | `gemini/<model>` | `LLM_API_KEY` |
| Mistral | `mistral/<model>` | `LLM_API_KEY` |
| Ollama | `ollama/<model>` | `LLM_API_BASE`, no key |
| OpenAI | `openai/<model>` | `LLM_API_KEY` |
| OpenRouter | `openrouter/<provider>/<model>` | `LLM_API_KEY` |
| Any OpenAI-compatible endpoint | `openai/<model>` | `LLM_API_KEY` and `LLM_API_BASE` |

```yaml
with:
  backend: litellm
  model: openai/<model>
  reasoning_effort: high   # optional, provider-dependent
secrets:
  LLM_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

For providers requiring cloud credentials or additional parameters (Bedrock,
Vertex, Azure, ...), route through an OpenAI-compatible gateway using `api_base`
or extend the workflow environment.

### `mistral-agents`

Uses the Mistral Agents SDK: native harness with automatic retries, tool
approval policy, typed `output_type` structured output, session lifecycle with
timeouts and cancellation, and scripted-model testing. Models are Mistral model
IDs (no provider prefix) and the key is read from `MISTRAL_API_KEY` (mapped from
`LLM_API_KEY` by the workflow).

```yaml
with:
  backend: mistral-agents
  model: mistral-5-flash
  reasoning_effort: high   # optional
secrets:
  LLM_API_KEY: ${{ secrets.MISTRAL_API_KEY }}
```

The SDK is a public preview and pinned to `mistralai-agents>=1.2.1,<1.3` in the
workflow.

### Workflow inputs

#### `tests.yml`

| Input | Required | Default | Description |
|---|---|---|---|
| `test_command` | yes | — | Shell command that runs the tests. Its output (last 3000 chars) is given to the reviewer. |
| `setup_command` | no | `''` | Shell command run before the tests, in `working_directory`. |
| `working_directory` | no | `.` | Directory the commands run in. |
| `go_version` | no | `''` | Install Go via `actions/setup-go` when set. |
| `node_version` | no | `''` | Install Node.js via `actions/setup-node` when set. |
| `python_version` | no | `''` | Install Python via `actions/setup-python` when set. |

#### `review.yml`

| Input | Required | Default | Description |
|---|---|---|---|
| `backend` | no | `litellm` | `litellm` or `mistral-agents`. |
| `model` | yes | — | Model ID for the chosen backend. |
| `api_base` | no | `''` | Optional OpenAI-compatible API base URL (LiteLLM backend). |
| `reasoning_effort` | no | `''` | Optional reasoning effort passed to the backend. |
| `instructions_path` | no | `.github/ai-review.md` | Instructions file read from the default branch. |
| `allowed_authors` | no | `''` | Comma-separated GitHub logins always allowed to trigger a review. |
| `allowed_associations` | no | `OWNER,MEMBER,COLLABORATOR` | Comma-separated `authorAssociation` values allowed automatically. |
| `opt_in_label` | no | `ai-review` | Label that authorizes a review when present. |
| `block_on` | no | `blocking` | Merge-gate threshold: `blocking`, `request_changes` or `never`. |
| `status_context` | no | `review / review` | Commit status context posted on the PR head for branch protection. |
| `app_id` | no | `''` | Optional GitHub App ID to post as `<app-name>[bot]` instead of `github-actions[bot]`. |

Secrets: `LLM_API_KEY` (optional for providers without API key, such as local
Ollama) and `APP_PRIVATE_KEY` (optional, only with `app_id`).

## Custom bot identity (GitHub App)

Reviews and commit statuses posted with the workflow `GITHUB_TOKEN` appear as
`github-actions[bot]`; that name cannot be changed. To show a custom bot name
such as `atrium-reviewer[bot]`, create a GitHub App and pass its ID and private
key:

1. Create a GitHub App (for example `atrium-reviewer`), disable its webhook and
   grant repository permissions: Contents read, Pull requests read and write,
   Commit statuses read and write.
2. Install the app on the repositories that use the reviewer and note its App
   ID.
3. Store the private key as an `APP_PRIVATE_KEY` repository or organization
   secret.
4. Pass `app_id` to the reusable workflow and map the secret:

```yaml
with:
  model: mistral/mistral-5-flash
  app_id: '123456'
secrets:
  LLM_API_KEY: ${{ secrets.MISTRAL_API_KEY }}
  APP_PRIVATE_KEY: ${{ secrets.APP_PRIVATE_KEY }}
```

The review job uses `actions/create-github-app-token` to mint a short-lived
installation token for reviews, comments and statuses; artifacts and checkout
still use the workflow token.

## Who can trigger a review

On public repositories, automatic reviews are constrained before any model call
or secret is used:

- The pull request author association is in `allowed_associations`
  (`OWNER,MEMBER,COLLABORATOR` by default).
- Or the author login is in `allowed_authors`.
- Or the pull request has the `opt_in_label` label (default `ai-review`). Only
  users with triage/write permission can add labels, so this is an explicit
  maintainer opt-in for a contributor pull request. Adding the label triggers
  the tests workflow (`labeled` event) and then the review; removing the label
  revokes automatic reviews on later pushes.

If none of these match, the review job validates the artifact, logs a message
in the job log and step summary, and skips the reviewer installation and model
call. The API key is never passed to the skipped step.

Customize in the caller workflow:

```yaml
with:
  model: openai/<model>
  allowed_authors: alice,greenjava
  allowed_associations: OWNER,MEMBER,COLLABORATOR
  opt_in_label: ai-review
secrets:
  LLM_API_KEY: ${{ secrets.OPENAI_API_KEY }}
```

## Blocking pull requests

Findings are reported with a severity:

- `blocking`: critical/high issue that should prevent merging;
- `warning`: issue to fix, not blocking by default;
- `suggestion`: optional improvement.

The review job posts its comment, then reports a **commit status** on the PR head
SHA (context `review / review` by default, configurable with `status_context`).
Authorized attempts first report `pending`, then `failure` when the threshold is
reached (`block_on`, default `blocking`), when setup/execution fails, or when the
job is cancelled before completion, and `success` otherwise. The caller job
needs `statuses: write` permission. Unauthorized reviews post a successful
status with "AI review skipped: not authorized" and do not call the model.

To turn this into an actual merge block, require the status check in the
repository's branch protection or ruleset for the target branch (for example
`dev`):

1. Settings → Rules → Rulesets (or Branches) on the target branch;
2. enable "Require status checks to pass";
3. add the AI review status context (`review / review` by default).

Modes:

| `block_on` | Fails the check when |
|---|---|
| `blocking` (default) | at least one finding has `severity: blocking` |
| `request_changes` | verdict is `request_changes`, regardless of severity |
| `never` | never (advisory only, the job always succeeds) |

The check failure blocks merge until a new push gets a passing review, unless a
maintainer bypasses the rule. The job posts a comment and never submits a GitHub
approval, so the built-in token restriction on approvals does not apply.

## Security model

- Pull request code never runs with secrets. `tests.yml` runs on `pull_request`
  with `contents: read` and no secrets.
- `review.yml` runs from the default branch on `workflow_run`, with
  `actions: read`, `contents: read`, `pull-requests: write`, `statuses: write`
  only.
- The downloaded artifact is untrusted: the pull request number must be numeric
  and must still point at the tested head SHA, otherwise the job stops.
- The reviewer is read-only: `read_file` uses `git show` on the PR head,
  `test_results` is allowed only if the artifact file exists, unknown tools are
  denied. The job posts a review comment, never an approval.
- The pull request author controls the diff and test output and can influence
  the review text. Treat findings as suggestions, not as a merge gate.
- Protect tags in this repository and prefer pinning reusable workflows to a
  full commit SHA if you need immutability.

## Cost

You pay only model tokens at your provider's rates plus GitHub Actions minutes
(free on public repositories). Cost per review depends on the chosen model, the
diff size and how many files the reviewer reads.

## Releasing

1. Move the `Unreleased` entries in [`CHANGELOG.md`](CHANGELOG.md) into a
   `## [X.Y.Z] - YYYY-MM-DD` section on `main`.
2. Push `main`, then create and push an annotated tag `vX.Y.Z` on that commit.
3. The `Release` workflow validates the tag format, checks that the commit is
   on the default branch, extracts the matching changelog section and creates
   the GitHub release with those notes. It refuses to run if a release already
   exists or if the changelog section is missing.

The changelog itself is maintained manually; for automatic changelog generation
from commit history, a tool such as release-please can be added later.

## Local development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install litellm "mistralai-agents>=1.2.1,<1.3" pydantic pytest
pytest
```

Tests use scripted models for both backends and need no API key.

## Roadmap

- GitLab CI/CD component sharing the same reviewer logic.
- Optional inline comments per finding.
