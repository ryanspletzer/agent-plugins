# Verification targets.
#
#   make check   run everything
#   make lint    ruff check and format check
#   make test    pytest suites under tests/
#   make docs    markdownlint
#   make audit   zizmor over the workflows and dependabot.yml
#   make spell   typos
#   make secrets betterleaks over the git history
#   make validate      Claude Code's plugin validator
#   make validate-agy  Antigravity's plugin validator (not in check: CI has no agy)
#   make eval          skill evals against a model (not in check: CI has no model)

# hypothesis drives the property tests (tests/**/test_*_properties.py);
# pyyaml reads the frontmatter of skills and eval cases.
PYTEST = uv run --no-project --exclude-newer "3 days" --with pytest --with hypothesis --with pyyaml pytest
# Pinned so a new ruff release cannot change findings or formatting unasked.
RUFF = uvx --exclude-newer "3 days" ruff@0.17.8
# Pinned for the same reason; .npmrc holds the cool-down that npx applies.
CLAUDE = npx --yes @anthropic-ai/claude-code@2.1.358
# Pinned like ruff; each is installed from PyPI under the cool-down.
ZIZMOR = uvx --exclude-newer "3 days" zizmor@1.33.1
TYPOS = uvx --exclude-newer "3 days" typos@1.53.0
BETTERLEAKS = uvx --exclude-newer "3 days" --from betterleaks-cli@2.0.3 betterleaks

.PHONY: check lint test docs audit spell secrets validate validate-agy eval

check: lint test docs audit spell secrets validate

lint:
	$(RUFF) check .
	$(RUFF) format --check .

# importlib mode: test files in different plugins may share a basename.
test:
	$(PYTEST) --import-mode=importlib tests

docs:
	npx --yes markdownlint-cli2@0.25.0 "**/*.md" "#node_modules"

# Config is .github/zizmor.yml.
audit:
	$(ZIZMOR) .github/

# Config is .typos.toml.
spell:
	$(TYPOS)

# Every commit, not the working tree: a tree scan also reads ignored files.
secrets:
	$(BETTERLEAKS) git . --redact --no-banner

# A marketplace run does not open the listed plugins' skills, so each plugin
# directory is validated too. Warnings pass: the missing version is deliberate.
validate:
	$(CLAUDE) plugin validate .
	set -e; for dir in plugins/*/; do $(CLAUDE) plugin validate "$$dir"; done

# Without --strict: the root plugin.json is shadowed here on purpose.
validate-agy:
	set -e; for dir in plugins/*/; do agy plugin validate "$$dir"; done

# Whether each skill loads on the requests it should and stays out of the ones
# it should not. Every case runs several times against a model, on your own
# Claude login, so the result can differ between runs.
# The repo root is the target so that a suite can sit under tests/, outside the
# plugin it loads. One arm, because a must-load grader is scored only then.
# Every suite runs even after one fails.
eval:
	status=0; for dir in tests/*/evals; do \
		$(CLAUDE) plugin eval . --eval-dir "$$dir" --ablation none --concurrency 4 \
			--no-publish --trust-plugin || status=1; \
	done; exit $$status
