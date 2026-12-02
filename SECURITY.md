# Security policy

## What this project does with your data

basket-compare runs on your own computer, inside your own Claude Code session. It has no server and no telemetry.
It drives the supermarket sites you chose, in browser windows with their own profiles, and writes its files to
`~/.basket-compare/`. It never checks out, pays or reserves a delivery window, and it never types passwords or codes:
you log in yourself. See the README ("Your data stays on your computer", "Safety").

## Reporting a vulnerability

Please report problems privately through
[GitHub's private vulnerability reporting](https://github.com/iair0007/basket-compare/security/advisories/new)
rather than a public issue. Include the plugin version, what you saw and how to reproduce it; do not include your
profile, cookies, tokens or account details.

Things worth reporting include: a way for page text from a store to make the plugin act outside its rules (prompt
injection), data leaving your computer to anywhere but the store's own site, a path that could check out or pay, and
files written outside `~/.basket-compare/` or the run folder.

You can expect an answer within a few days. Fixes ship as a new version with a note in `CHANGELOG.md`.

## Supported versions

Only the latest release is supported.
