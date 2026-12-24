# Contributing

Thanks for helping. A few rules keep the project safe and useful for everyone.

## Ground rules

- **No store-specific code and no personal data in this repository.** The plugin ships no store adapter; each user's
  adapters are learned on their own computer. Tests use made-up store names. Do not commit profiles, receipts,
  addresses, cookies, tokens, run folders or screenshots of an account.
- **Never check out, pay or choose a delivery window.** Reading windows is fine; selecting one is not.
- **Money is exact.** Use `Decimal` in scripts; the model never adds prices up.
- **Standard library only** for the scripts (Python 3.9+). New report text goes through `T("...")` so it can be
  translated.

## Development

```bash
python3 -m pip install pytest ruff
python3 -m pytest plugins/basket-compare/tests
ruff check --select E9,F63,F7,F82,F401,F811,F841 plugins
```

CI runs the same on Linux and macOS (Python 3.9, 3.11, 3.13), plus CodeQL. Add a test for a bug you fix; the existing
tests show how to build a small run (`tests/test_shop_cartcheck.py`) or a candidate list (`tests/test_fastshop.py`)
without a browser.

## Pull requests

- Keep a change focused; describe what was wrong and how you saw it.
- Update `CHANGELOG.md` for anything a user would notice.
- Skill files (`SKILL.md`) are instructions to a model: keep them short and concrete, and say what to do when a step
  fails.

## Before you push

Turn on the pre-push check once per clone:

```bash
git config core.hooksPath .githooks
```

It stops a push whose new commits hold a local path, an email address, one of your private words or a store adapter, or whose tests,
lint or manifest checks fail. Put your private words (city, street, phone), one per line, in
`~/.basket-compare/private-words.txt`. It does not scan images, and it runs the tests on your Python version only.

## Releases (maintainers)

Work happens on a development branch; a release copies the tracked files into this repository as one commit and tags
it `vX.Y.Z`, which creates the GitHub release from the matching `CHANGELOG.md` section. The plugin version lives in
`plugins/basket-compare/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`; CI checks that they agree.
