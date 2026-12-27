# AGENTS.md

Guidelines for AI coding agents contributing to MoneyPrinterTurbo.

## Before editing

- Read the affected code, its callers, and nearby tests. Start with the [documentation index](docs/README.md), the [WebUI architecture](docs/development/webui-architecture.md) for UI changes, and the [Provider contribution guide](docs/development/provider-contribution-guide.md) for provider changes.
- Keep changes focused on the requested issue. Fix the root cause, reuse existing code, and leave unrelated cleanup out of the PR. Preserve existing work in the checkout.

## Implementation

- Keep `webui/Main.py` focused on coordinating the app. Put feature logic in the module that owns it.
- Preserve existing configuration formats, user workflows, and provider behavior unless the change explicitly calls for it. Respect each provider's API, data format, and supported features.
- Ask a maintainer before introducing a breaking change or a major redesign. Changes to paid flows must preserve explicit cost confirmation and prevent duplicate submissions on rerun or retry.

## Testing and safety

- Add a regression test for a bug fix. Test relevant failure paths, not just the happy path. For UI changes, run the app and verify the affected workflow in a browser.
- Follow the relevant commands in [CI](.github/workflows/ci.yml) and run `git diff --check`. Do not delete or skip tests, weaken assertions, or lower coverage thresholds to make CI pass.
- Keep automated tests offline by default. Use fixtures or mocks for external services. Do not make paid API calls without explicit approval.
- Never commit or log credentials or private configuration. Keep local `config.toml`, generated media, caches, and temporary test output out of commits. Use `config.example.toml` for public examples.

## Pull requests

- Review the full diff and affected call paths before handing off. Explain the problem, the fix, and any behavior or compatibility changes.
- List the checks actually run and their results. Distinguish mocked tests from live provider checks, and state what remains unverified.
- Do not push directly to `main`, rewrite shared history, merge a PR, or publish a release on your own.
