# AGENTS.md

## Current State

- `clfly` is a Python CLI repository currently at the initial scaffold stage (branch `feat/cli-scaffold`).
- No package manifest, source code, tests, or CI configuration exist yet. Update this file once tooling, entrypoints, and dev/test commands are added.

## OpenCode Permissions & Secrets

- `opencode.jsonc` (currently untracked) denies reading `*.env` and `.env.*`, allows `git status *` and `git diff *`, and asks before accessing external directories.
- `.gitignore` ignores `.env` and `.env.*`.
