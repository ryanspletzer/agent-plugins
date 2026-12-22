# Verification targets.
#
#   make check   run everything
#   make lint    ruff check and format check
#   make test    pytest suites under tests/
#   make docs    markdownlint

PYTEST = uv run --no-project --exclude-newer "3 days" --with pytest pytest
# Pinned so a new ruff release cannot change findings or formatting unasked.
RUFF = uvx --exclude-newer "3 days" ruff@0.17.6

.PHONY: check lint test docs

check: lint test docs

lint:
	$(RUFF) check .
	$(RUFF) format --check .

# importlib mode: test files in different plugins may share a basename.
test:
	$(PYTEST) --import-mode=importlib tests

docs:
	npx --yes markdownlint-cli2@0.24.2 "**/*.md" "#node_modules"
