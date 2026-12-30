# Python

Packaging and invocation rules (uv only, no bare `python`) live in the house rules (the `house-rules` skill).

## Project setup

- Manage every project with uv: `pyproject.toml`, a committed `uv.lock`, and a committed `.python-version`.
- Set `requires-python` to a floor the project is tested on.
  New projects start at the newest stable minor minus one.
  Standalone scripts carry PEP 723 metadata with `requires-python = ">=3.11"`.
- Set the dependency cool-down in `pyproject.toml`:

  ```toml
  [tool.uv]
  exclude-newer = "3 days"
  ```

- Outside a project nothing sets the cool-down, so pass it on the command line:
  `uvx --exclude-newer "3 days" <tool>`, and the same flag on `uv tool install`,
  `uv run --with <package>`, and `uv pip install`.
  A standalone script with dependencies carries it in its PEP 723 metadata:

  ```python
  # /// script
  # requires-python = ">=3.11"
  # dependencies = ["httpx"]
  #
  # [tool.uv]
  # exclude-newer = "3 days"
  # ///
  ```

- Do not set `exclude-newer` at user level (`~/.config/uv/uv.toml` or `UV_EXCLUDE_NEWER`).
  It would also apply to every project that lacks its own setting,
  fail `uv lock --check` there, and rewrite that project's `uv.lock`.

- A repo with several Python projects keeps one `pyproject.toml` and lock per project
  and shares one `ruff.toml` at the repo root.

## Lint and format

- Ruff does both: `uv run ruff check .` and `uv run ruff format --check .`.
- Do not add black, isort, flake8, or bandit; where they exist, replace them with ruff.
  Ruff's `S` rule set is bandit's checks, run by the lint command the repo already has.
- Start from `assets/ruff.toml`: line length 100, and the rule sets
  `E`, `W`, `F`, `I`, `B`, `UP`, `S`, `SIM`, `C4`, `RUF`, `ANN`, `DTZ`, `PTH`, `PERF`, `PLE`, `PLW`.
- The last five catch likely bugs rather than style:
  naive datetimes (`DTZ`), string path handling where `pathlib` is clearer (`PTH`),
  needless work in loops (`PERF`), and pylint's errors and warnings (`PLE`, `PLW`),
  such as `subprocess.run` without an explicit `check`.
- Do not add pylint's refactor and convention sets (`PLR`, `PLC`), `T20`, `TRY`, `ARG`, or `N`.
  Measured across the fleet on 2026-12-29 they fire mostly on deliberate code:
  `print` in scripts, literal numbers in tests, pytest fixture parameters, and argument counts.
- Set `target-version` to the `requires-python` floor.
  `scripts/scaffold.py` places both this and the cool-down above.
- Silence a rule with a per-file ignore or a `# noqa: CODE` that carries a reason, never a bare `# noqa`.

## Types

- Every function signature is fully type-hinted: each parameter and the return type.
  This covers all Python in a repo: packages, services, standalone scripts, hooks, and tests.
  A test function returns `None`, and its fixture parameters carry the fixture's type
  (`tmp_path: Path`, `monkeypatch: pytest.MonkeyPatch`, `capsys: pytest.CaptureFixture[str]`).
- Ruff's `ANN` rule set enforces this through the lint command, so no repo needs a separate check for it.
  `ANN401` is ignored: an explicit `Any` is allowed where the value really is dynamic,
  such as parsed JSON or pass-through `**kwargs`.
- Do not exempt a directory from `ANN`, tests included.
  Silence a single signature with a `# noqa: ANN...` that carries a reason, the same as any other rule.
- Ruff can add most missing return types itself:
  `uv run ruff check --select ANN --fix --unsafe-fixes .`, then read the diff.
  Parameter types are written by hand.
- Packages and services are also type-checked with ty: `uv run ty check <package>`.
  Ruff checks that a hint is present; ty checks that it is right.
  ty is the house type checker and Python language server:
  it replaces mypy, pyright, and basedpyright, so do not add any of them to a repo or an editor config.
- ty is a dev dependency (`uv add --dev ty`), so the lockfile fixes the version CI and every machine run.
- Configure it under `[tool.ty]` in `pyproject.toml`.
  Set `error-on-warning = true` under `[tool.ty.terminal]`, so a warning fails the check the same as an error.
- Silence a single finding with `# ty: ignore[<rule>]` and a reason, never a bare `# type: ignore`.
- Standalone scripts and tests need no ty run.
- When moving a repo off mypy or pyright, remove its configuration (`[tool.mypy]`, `[tool.pyright]`,
  `pyrightconfig.json`), its dependency, any `types-*` stub packages ty does not need,
  and the `ms-python.mypy-type-checker` extension in the same pull request.

## Tests

- pytest, run as `uv run pytest`, with tests in `tests/` beside the package.
- Mark slow suites (`integration`, `e2e`) and keep the default run fast.
- Services report coverage (`--cov`); there is no fixed threshold.
- Parsers and validators get Hypothesis property tests; `testing.md` says when, and when Atheris fits.

## CI

Run ruff check, ruff format check, ty (where required), pytest, and `pip-audit`, each as its own job
feeding the `CI Summary` job described in `repo-baseline`.
