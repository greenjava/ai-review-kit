# ai-review-kit

Reusable AI pull request reviewer for GitHub with a provider-agnostic model
layer based on [LiteLLM](https://docs.litellm.ai/). Any provider and model
LiteLLM supports can be used, such as OpenAI, Anthropic, Mistral, Google Gemini,
DeepSeek, OpenRouter or Ollama.

Packaged as two reusable workflows so any repository can enable it with two
small stub workflows, a model ID and an API key secret.

## Features

- One typed review per pull request: `approve` or `request_changes`, with one
  comment per finding naming the file and function.
- The agent can read files at the PR head, read the test output, and submit its
  verdict; any other tool call and pushes are denied.
- Tests run in a separate workflow without secrets, and the review runs from the
  default branch via `workflow_run`, so pull requests from forks are reviewed
  without exposing the API key to pull request code.
- Provider and model are chosen per repository through workflow inputs; the
  kit defaults to no provider.
- Repository-specific review rules in `.github/ai-review.md` on the default
  branch.

## Quick start

1. Store your provider API key as a repository (or organization) secret, for
   example `LLM_API_KEY` or your provider's own secret name.
2. Copy the two workflows from
   [`examples/minimal/.github/workflows/`](examples/minimal/.github/workflows/)
   into `.github/workflows/`, set `model` and the secret mapping, and adjust
   `test_command` and toolchain versions.
3. Add `.github/ai-review.md` on the default branch with your review rules
   (optional; see [`examples/minimal/.github/ai-review.md`](examples/minimal/.github/ai-review.md)).

The examples reference the kit at `@main` while it is being validated; pin the
reusable workflows to a tag or full commit SHA for production use. The review
workflow checks out its own Python code at the exact workflow commit
(`job.workflow_sha`), so no version needs to be repeated inside the kit.

The tests workflow triggers on pull requests and runs your test command with no
secrets, uploading `test-results`. The review workflow triggers on completion of
the tests workflow and calls the reusable review workflow. The `workflows` value
in the review workflow (`["AI review tests"]`) must match the `name` of your
tests workflow.

## Provider and model configuration

The `model` input is a LiteLLM model ID. Examples:

| Provider | Model ID pattern | Key / endpoint |
|---|---|---|
| Mistral | `mistral/<model>` | `LLM_API_KEY` |
| OpenAI | `openai/<model>` | `LLM_API_KEY` |
| Anthropic | `anthropic/<model>` | `LLM_API_KEY` |
| Google Gemini | `gemini/<model>` | `LLM_API_KEY` |
| OpenRouter | `openrouter/<provider>/<model>` | `LLM_API_KEY` |
| Ollama | `ollama/<model>` | `LLM_API_BASE`, no key |
| Any OpenAI-compatible endpoint | `openai/<model>` | `LLM_API_KEY` and `LLM_API_BASE` |

Map your provider-specific secret name in the caller workflow:

```yaml
with:
  model: mistral/mistral-5-flash
  reasoning_effort: high   # optional, provider-dependent
secrets:
  LLM_API_KEY: ${{ secrets.MISTRAL_API_KEY }}
```

For providers requiring cloud credentials or additional parameters (Bedrock,
Vertex, Azure, ...), add the required environment variables to the workflow or
route through an OpenAI-compatible gateway using `api_base`.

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
| `model` | yes | — | LiteLLM model ID. |
| `api_base` | no | `''` | Optional OpenAI-compatible API base URL. |
| `reasoning_effort` | no | `''` | Optional reasoning effort passed to LiteLLM. |
| `instructions_path` | no | `.github/ai-review.md` | Instructions file read from the default branch. |

Secret: `LLM_API_KEY` (optional for providers without API key, such as local
Ollama).

## Security model

- Pull request code never runs with secrets. `tests.yml` runs on `pull_request`
  with `contents: read` and no secrets.
- `review.yml` runs from the default branch on `workflow_run`, with
  `actions: read`, `contents: read`, `pull-requests: write` only.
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

## Local development

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install litellm pydantic pytest
pytest
```

Tests use a scripted completion function and need no API key.

## Roadmap

- GitLab CI/CD component sharing the same reviewer logic.
- Optional inline comments per finding.
