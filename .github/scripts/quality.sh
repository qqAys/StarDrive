#!/usr/bin/env bash
set -euo pipefail

# actionlint 1.7.12, including ShellCheck
lint_image=rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667
docker run --rm --network none -v "$PWD:/repo:ro" -w /repo "$lint_image" .github/workflows/*.yml
docker run --rm --network none -v "$PWD:/repo:ro" -w /repo --entrypoint shellcheck "$lint_image" .github/scripts/*.sh
uv sync --locked --all-groups
uv run --locked black --check .
uv run --locked pytest -m 'not external'
uv run --locked pybabel compile -d app/locales
