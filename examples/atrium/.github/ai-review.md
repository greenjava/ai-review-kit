Focus on correctness, security, course/tenant isolation, SQLite/PostgreSQL
portability, error handling and missing tests. Skip style nitpicks handled by
gofmt, golangci-lint, Biome and TypeScript. Keep feedback concise.

- `internal/modules/**/*.go`: feature modules must never import another feature
  module or `internal/app`. Check organization scoping, course/group access
  checks, audit events for mutations, and parameterized SQL with `db.Rebind` for
  PostgreSQL/SQLite portability. New persisted state needs a migration and tests.
- `internal/platform/**/*.go`: platform packages must stay independent from
  feature modules and app. Check boundary validation, SSRF/path traversal
  protections, context cancellation, limits and failure recovery.
- `web/src/**/*.{ts,tsx}`: strict TypeScript, React hook dependencies,
  accessibility, error handling and translation key parity between `en.json`
  and `fr.json`. Never expose secrets or render untrusted HTML.
- `.github/**`: least-privilege permissions, secret handling, safe shell quoting,
  PR title/body handling and workflow injection risks. Release workflows must
  only publish from tags and keep write permissions limited to publish jobs.
- `web/src/locales/*.json`: verify `en.json` and `fr.json` stay in parity: same
  keys, placeholders and non-empty translations.
- `api/openapi.yaml`: endpoint, parameter, schema, error and authentication docs
  must match the Go handlers and tests.
- `cmd/atrium-tray/*.go`: server lifecycle and graceful shutdown, log/data
  directory permissions, opener argument safety and cross-platform behavior.
