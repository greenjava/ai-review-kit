# ai-review-kit

Reusable AI pull request reviewer for GitHub, powered by the Mistral API.
Adapted from Mistral's [PR reviewer as a GitHub Action](https://docs.mistral.ai/studio/agents/examples/pr-reviewer)
example, packaged as two reusable workflows so any repository can enable it with
two small stub workflows and a secret.

## Features

- One typed review per pull request: `approve` or `request_changes`, with one
  comment per finding naming the file and function.
- The agent can read files at the PR head and the test output, nothing else;
  all other tool calls and pushes are denied.
- Tests run in a separate workflow without secrets, and the review runs from the
  default branch via `workflow_run`, so pull requests from forks are reviewed
  without exposing `MISTRAL_API_KEY` to pull request code.
- Default model: `mistral-5-flash` (override with the `model` input).
- Repository-specific review rules in `.github/ai-review.md` on the default
  branch.

## Quick start

1. Add the API key as a repository (or organization) secret:

   ```bash
   gh secret set MISTRAL_API_KEY
   ```

2. Copy the two workflows from [`examples/minimal/.github/workflows/`](examples/minimal/.github/workflows/)
   into `.github/workflows/` and adjust `test_command` and versions.
3. Add `.github/ai-review.md` on the default branch with your review rules
   (optional; see [`examples/minimal/.github/ai-review.md`](examples/minimal/.github/ai-review.md)).

The tests workflow triggers on pull requests and runs your test command with no
secrets, uploading `test-results`. The review workflow triggers on completion of
the tests workflow and calls the reusable review workflow. The `workflows` value
in the review workflow (`["AI review tests"]`) must match the `name` of your
tests workflow.

## Inputs

### `tests.yml`

| Input | Required | Default | Description |
|---|---|---|---|
| `test_command` | yes | — | Shell command that runs the tests. Its output (last 3000 chars) is given to the reviewer. |
| `setup_command` | no | `''` | Shell command run before the tests, in `working_directory`. |
| `working_directory` | no | `.` | Directory the commands run in. |
| `go_version` | no | `''` | Install Go via `actions/setup-go` when set. |
| `node_version` | no | `''` | Install Node.js via `actions/setup-node` when set. |
| `python_version` | no | `''` | Install Python via `actions/setup-python` when set. |

### `review.yml`

| Input | Required | Default | Description |
|---|---|---|---|
| `model` | no | `mistral-5-flash` | Mistral model ID. |
| `instructions_path` | no | `.github/ai-review.md` | Instructions file read from the default branch. |

Secret: `MISTRAL_API_KEY` (required).

## Security model

- Pull request code never runs with secrets. `tests.yml` runs on `pull_request`
  with `contents: read` and no secrets.
- `review.yml` runs from the default branch on `workflow_run`, with
  `actions: read`, `contents: read`, `pull-requests: write` only.
- The downloaded artifact is untrusted: the pull request number must be numeric
  and must still point at the tested head SHA, otherwise the job stops.
- The reviewer is read-only: `read_file` uses `git show` on the PR head,
  `test_results` is allowed only if the artifact file exists, everything else is
  denied. The job posts a review comment, never an approval.
- The pull request author controls the diff and test output and can influence
  the review text. Treat findings as suggestions, not as a merge gate.
- Reusable workflows in this kit are pinned by the caller to a tag. Protect tags
  in this repository and prefer pinning to a full commit SHA if you need
  immutability.

## Cost

You pay only Mistral API tokens plus GitHub Actions minutes (free on public
repositories). With `mistral-5-flash` at $0.21/M input, $0.025/M cached input and
$0.60/M output, a typical review costs a few cents; see the
[Mistral pricing page](https://docs.mistral.ai/inference/pricing).

## Local development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install "mistralai-agents>=1.2.1,<1.3" pydantic pytest pytest-asyncio
pytest
```

Tests use a scripted model and need no API key.

## Roadmap

- GitLab CI/CD component sharing the same reviewer logic.
- Optional inline comments per finding.
- Configurable reasoning effort.
