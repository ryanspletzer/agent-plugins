"""Exit-code contract for the enforcement hooks in plugins/house-baseline/hooks.

Each hook runs as a real subprocess with the PreToolUse payload on stdin,
the contract Claude Code uses: exit 2 with a hint on stderr blocks the
tool call, exit 0 lets it through.
"""

import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins/house-baseline"
HOOKS_DIR = PLUGIN / "hooks"


def bash(command: str, cwd: Path | str | None = None) -> dict[str, object]:
    """Build the PreToolUse stdin payload for a Bash tool call."""
    payload: dict[str, object] = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd is not None:
        payload["cwd"] = str(cwd)
    return payload


def run_hook(hook: str, payload: Mapping[str, object]) -> subprocess.CompletedProcess[str]:
    """Run one hook script with the payload on stdin."""
    return subprocess.run(
        [sys.executable, str(HOOKS_DIR / hook)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )


BLOCKED = [
    ("check-pip-install.py", "pip install requests", "uv pip install"),
    ("check-pip-install.py", "pip3 install requests", "uv pip install"),
    ("check-pip-install.py", "pip3.12 install requests", "uv pip install"),
    ("check-pip-install.py", "cd x && pip install requests", "uv pip install"),
    ("check-pip-install.py", ".venv/bin/pip install requests", "uv pip install"),
    ("check-pip-install.py", "sudo -H pip install requests", "uv pip install"),
    ("check-pip-install.py", "python -m pip install requests", "uv pip install"),
    ("check-pip-install.py", "uv run pip install requests", "uv pip install"),
    ("check-pip-install.py", "for p in a b; do pip install $p; done", "uv pip install"),
    ("check-pip-install.py", "sudo -u bob pip install requests", "uv pip install"),
    ("check-pip-install.py", "env -u FOO pip install requests", "uv pip install"),
    ("check-pip-install.py", "{ pip install requests; }", "uv pip install"),
    ("check-pip-install.py", 'echo "$(pip install requests)"', "uv pip install"),
    ("check-pip-install.py", "x=`pip install requests`", "uv pip install"),
    ("check-pip-install.py", '"pip" install requests', "uv pip install"),
    ("check-pip-install.py", "\\pip install requests", "uv pip install"),
    ("check-pip-install.py", "pip \\\n  install requests", "uv pip install"),
    ("check-pip-install.py", "xargs pip install < requirements.txt", "uv pip install"),
    ("check-pip-install.py", """echo "it's" && pip install x && echo "it's\"""", "uv pip install"),
    ("check-pip-install.py", "cat <<EOF | pip install -r -\nrequests\nEOF", "uv pip install"),
    ("check-pipx.py", "pipx run black .", "uvx"),
    ("check-pipx.py", "FOO=1 pipx run black .", "uvx"),
    ("check-pipx.py", "cd x && pipx install poetry", "uv tool install"),
    ("check-pipx.py", "pipx install poetry", "uv tool install"),
    ("check-pipx.py", "pipx list", "pipx"),
    ("check-uv-venv.py", "python -m venv .venv", "uv venv"),
    ("check-uv-venv.py", "python3 -m venv .venv", "uv venv"),
    ("check-uv-venv.py", "python3.12 -m venv env", "uv venv"),
    ("check-uv-venv.py", "virtualenv env", "uv venv"),
    ("check-uv-venv.py", "cd x && python3 -m venv .venv", "uv venv"),
    ("check-uv-venv.py", "/usr/bin/python3 -m venv .venv", "uv venv"),
    ("check-uv-venv.py", "uv run python -m venv .venv", "uv venv"),
    ("check-uv-pytest.py", "pytest tests/", "uv run pytest"),
    ("check-uv-pytest.py", "timeout 30 pytest -x", "uv run pytest"),
    ("check-uv-pytest.py", "python -m pytest", "uv run pytest"),
    ("check-uv-pytest.py", "python3 -m pytest -q", "uv run pytest"),
    ("check-uv-pytest.py", "pytest", "uv run pytest"),
    ("check-uv-pytest.py", "cd x && pytest -q", "uv run pytest"),
    ("check-uv-pytest.py", "FOO=1 pytest", "uv run pytest"),
    ("check-uv-pytest.py", "for d in a b; do pytest $d; done", "uv run pytest"),
    ("check-uv-pytest.py", "uv add --dev pytest && pytest", "uv run pytest"),
    ("check-uv-cooldown.py", "uvx ruff check .", "uvx"),
    ("check-uv-cooldown.py", "uv run --no-project -w pytest pytest", "uv run --with"),
    ("check-uv-cooldown.py", "uv tool install ruff", "uv tool install"),
    ("check-uv-cooldown.py", "uv tool run ruff", "uv tool run"),
    ("check-uv-cooldown.py", "uv tool upgrade ruff", "uv tool upgrade"),
    ("check-uv-cooldown.py", "uv run --no-project --with pytest pytest", "uv run --with"),
    ("check-uv-cooldown.py", "uv run --with rich script.py", "uv run --with"),
    ("check-uv-cooldown.py", "uv pip install requests", "uv pip install"),
    ("check-uv-cooldown.py", "cd x && uvx ruff", "uvx"),
    ("check-uv-cooldown.py", "FOO=1 uvx ruff", "uvx"),
    ("check-uv-cooldown.py", "uvx ruff", '--exclude-newer "3 days"'),
    ("check-uv-cooldown.py", "uvx ruff", "house-rules"),
    ("check-python-script.py", "python script.py", "uv run --script"),
    ("check-python-script.py", "python3 tools/build.py --fast", "uv run --script"),
    ("check-python-script.py", "python3.12 -u -B run.py", "uv run --script"),
    ("check-python-script.py", "python3 -X dev -W error run.py", "uv run --script"),
    ("check-python-script.py", "/usr/bin/python3 run.py", "uv run --script"),
    ("check-python-script.py", "cd x && FOO=1 python3 run.py", "uv run --script"),
    ("check-python-script.py", 'python3 "my script.py"', "uv run --script"),
    ("check-python-script.py", "python3 $SCRIPT", "uv run --script"),
    ("check-python-script.py", "python3 -I run.py < data.json", "uv run --script"),
    ("check-git-bypass.py", "git commit --no-verify -m x", "--no-verify"),
    ("check-git-bypass.py", "git commit -m x --no-verify", "--no-verify"),
    ("check-git-bypass.py", "git commit --no-verif -m x", "--no-verify"),
    ("check-git-bypass.py", "git push --no-verify", "--no-verify"),
    ("check-git-bypass.py", "git merge --no-verify main", "--no-verify"),
    ("check-git-bypass.py", "git commit -n -m x", "git commit -n"),
    ("check-git-bypass.py", "git commit -nm x", "git commit -n"),
    ("check-git-bypass.py", "git commit -anm x", "git commit -n"),
    ("check-git-bypass.py", "git -C repo commit -n", "git commit -n"),
    ("check-git-bypass.py", "git commit --no-gpg-sign -m x", "--no-gpg-sign"),
    ("check-git-bypass.py", "git tag --no-gpg-sign v1", "--no-gpg-sign"),
    ("check-git-bypass.py", "git rebase --no-gpg-sign main", "--no-gpg-sign"),
    ("check-git-bypass.py", "git -c commit.gpgsign=false commit -m x", "commit.gpgsign=false"),
    ("check-git-bypass.py", "git -c commit.gpgSign=0 commit -m x", "commit.gpgSign=0"),
    ("check-git-bypass.py", "git -c tag.gpgsign=false tag v1", "tag.gpgsign=false"),
    ("check-git-bypass.py", "git -c core.hooksPath=/dev/null commit -m x", "core.hooksPath"),
    ("check-git-bypass.py", "git config commit.gpgsign false", "commit.gpgsign"),
    ("check-git-bypass.py", "git config --global commit.gpgsign false", "commit.gpgsign"),
    ("check-git-bypass.py", "git config --unset commit.gpgsign", "commit.gpgsign"),
    ("check-git-bypass.py", "git config unset tag.gpgsign", "tag.gpgsign"),
    ("check-git-bypass.py", "git config core.hooksPath /dev/null", "core.hooksPath"),
    ("check-git-bypass.py", "SKIP=ruff-check git commit -m x", "SKIP="),
    ("check-git-bypass.py", "cd x && PREK_SKIP=typos git commit -m x", "PREK_SKIP="),
    (
        "check-git-bypass.py",
        "git add a.py && git commit --no-verify -m x",
        "Fix what the hook reports",
    ),
    ("check-git-bypass.py", "FOO=1; git commit --no-verify -m x", "--no-verify"),
    ("check-git-bypass.py", "(git commit --no-verify -m x)", "--no-verify"),
    ("check-git-bypass.py", "echo $(date); git commit --no-verify -m x", "--no-verify"),
    ("check-git-bypass.py", "\ngit commit --no-verify -m x", "--no-verify"),
    ("check-git-staging.py", "git add -A", "git add -A"),
    ("check-git-staging.py", "git add --all", "git add -A"),
    ("check-git-staging.py", "git add -Av", "git add -A"),
    ("check-git-staging.py", "git add -u", "git add -u"),
    ("check-git-staging.py", "git add --update", "git add -u"),
    ("check-git-staging.py", "git add .", "git add ."),
    ("check-git-staging.py", 'git add "."', "git add ."),
    ("check-git-staging.py", "git add -- .", "git add ."),
    ("check-git-staging.py", "git add :/", "git add :/"),
    ("check-git-staging.py", "git add *", "git add *"),
    ("check-git-staging.py", "git stage .", "git add ."),
    ("check-git-staging.py", "git -C repo add -A", "git add -A"),
    ("check-git-staging.py", "cd repo && git add . && git commit -m x", "each by name"),
    ("check-git-staging.py", "git commit -a -m x", "git commit -a"),
    ("check-git-staging.py", "git commit -am x", "git commit -a"),
    ("check-git-staging.py", "git commit --all -m x", "git commit -a"),
    ("check-git-staging.py", "git -c user.name=x commit -am x", "git commit -a"),
    ("check-psresourceget.py", "pwsh -c 'Install-Module Pester'", "Install-PSResource"),
    (
        "check-psresourceget.py",
        'pwsh -NoProfile -Command "install-module Pester -Force"',
        "Install-PSResource",
    ),
    ("check-psresourceget.py", "pwsh -c 'Find-Module Az*'", "Find-PSResource"),
    ("check-psresourceget.py", "pwsh -c 'Update-Module'", "Update-PSResource"),
    ("check-psresourceget.py", "pwsh -c 'Uninstall-Module Old'", "Uninstall-PSResource"),
    ("check-psresourceget.py", "pwsh -c 'Publish-Module -Path .'", "Publish-PSResource"),
    ("check-psresourceget.py", "pwsh -c 'Get-InstalledModule | ft'", "Get-PSResource"),
    ("check-psresourceget.py", "powershell.exe -Command 'Install-Module X'", "Install-PSResource"),
    ("check-psresourceget.py", "pwsh <<'EOF'\nInstall-Module Pester\nEOF", "Install-PSResource"),
]

ALLOWED = [
    ("check-pip-install.py", "uv pip install requests"),
    ("check-pip-install.py", "uv add requests"),
    ("check-pip-install.py", "echo 'pip install requests'"),
    ("check-pip-install.py", "ls -la"),
    ("check-pip-install.py", "echo it's && pip install x # don't"),
    ("check-pip-install.py", 'git commit -m "docs: say pip install; is blocked"'),
    (
        "check-pip-install.py",
        "gh pr create --body \"$(cat <<'EOF'\nRun pip install x; it's blocked.\nEOF\n)\"",
    ),
    ("check-pip-install.py", "grep pip install notes.txt"),
    ("check-pip-install.py", "pip list"),
    ("check-pip-install.py", "python -m pip list"),
    ("check-pipx.py", "uvx black ."),
    ("check-pipx.py", "uv tool install ruff"),
    ("check-pipx.py", "cat check-pipx.py"),
    ("check-pipx.py", "for f in check-pip-install check-pipx check-uv-venv; do echo $f; done"),
    ("check-pipx.py", "grep -rn pipx docs/"),
    ("check-pipx.py", "which pipx && echo installed"),
    ("check-pipx.py", "brew info pipx | head"),
    ("check-pipx.py", "command -v pipx"),
    ("check-uv-venv.py", "uv venv"),
    ("check-uv-venv.py", "python -m json.tool x.json"),
    ("check-uv-venv.py", "brew info virtualenv"),
    ("check-uv-venv.py", "grep -rn virtualenv docs/"),
    ("check-uv-venv.py", "command -v virtualenv"),
    ("check-uv-venv.py", "echo python -m venv"),
    ("check-uv-pytest.py", "uv run pytest tests/ -q"),
    ("check-uv-pytest.py", "uv run python -m pytest"),
    ("check-uv-pytest.py", "uv run --with pytest pytest tests"),
    ("check-uv-pytest.py", ".venv/bin/pytest -q"),
    ("check-uv-pytest.py", "for c in pip pipx pytest; do command -v $c; done"),
    ("check-uv-pytest.py", "command -v pytest"),
    ("check-uv-pytest.py", "which pytest"),
    ("check-uv-pytest.py", "grep -rn pytest docs/"),
    ("check-uv-pytest.py", "cat hooks/check-uv-pytest.py"),
    ("check-uv-pytest.py", "echo 'pytest is great'"),
    ("check-uv-pytest.py", "uv add --dev ruff mypy pytest"),
    ("check-uv-pytest.py", "cd x && UV_NO_PROGRESS=1 uv add --dev pytest"),
    ("check-uv-pytest.py", "uv remove pytest"),
    ("check-uv-pytest.py", "uv lock --upgrade-package pytest"),
    ("check-uv-cooldown.py", 'uvx --exclude-newer "3 days" ruff check .'),
    ("check-uv-cooldown.py", 'uv tool install --exclude-newer "3 days" ruff'),
    ("check-uv-cooldown.py", 'uv tool run --exclude-newer "3 days" ruff'),
    ("check-uv-cooldown.py", 'uv tool upgrade --exclude-newer "3 days" ruff'),
    ("check-uv-cooldown.py", 'uv run --no-project --with pytest --exclude-newer "3 days" pytest'),
    ("check-uv-cooldown.py", 'uv run --with rich --exclude-newer "3 days" script.py'),
    ("check-uv-cooldown.py", 'uv pip install --exclude-newer "3 days" requests'),
    ("check-uv-cooldown.py", 'cd x && uvx --exclude-newer "3 days" ruff'),
    ("check-uv-cooldown.py", 'FOO=1 uvx --exclude-newer "3 days" ruff'),
    ("check-uv-cooldown.py", 'UV_EXCLUDE_NEWER="3 days" uvx ruff'),
    ("check-uv-cooldown.py", "uvx --version"),
    ("check-uv-cooldown.py", "uvx --help"),
    ("check-uv-cooldown.py", "uvx -h"),
    ("check-uv-cooldown.py", "uv tool install --help"),
    ("check-uv-cooldown.py", "uv run pytest"),
    ("check-uv-cooldown.py", "uv run --script x.py"),
    ("check-uv-cooldown.py", "uv sync"),
    ("check-uv-cooldown.py", "uv add requests"),
    ("check-uv-cooldown.py", "uv lock"),
    ("check-uv-cooldown.py", "echo 'uvx ruff'"),
    ("check-uv-cooldown.py", "cat hooks/check-uv-cooldown.py"),
    ("check-uv-cooldown.py", "git grep uvx"),
    ("check-uv-cooldown.py", "make test"),
    ("check-python-script.py", "uv run --script tools/build.py"),
    ("check-python-script.py", "uv run python script.py"),
    ("check-python-script.py", "uv run script.py"),
    ("check-python-script.py", "python3 -c 'import json; print(1)'"),
    ("check-python-script.py", "python3 -Bc 'print(1)'"),
    ("check-python-script.py", "echo '{}' | python3 -"),
    ("check-python-script.py", "curl -s https://x/y.json | python3 -c 'import sys'"),
    ("check-python-script.py", "python3 <<'EOF'\nprint(1)\nEOF"),
    ("check-python-script.py", "python3 < script.py"),
    ("check-python-script.py", "python3 -m json.tool x.json"),
    ("check-python-script.py", "python3 --version"),
    ("check-python-script.py", "python3 -V"),
    ("check-python-script.py", "python3"),
    ("check-python-script.py", ".venv/bin/python script.py"),
    ("check-python-script.py", "echo '{}' | python3 plugins/house-baseline/hooks/check-pipx.py"),
    ("check-python-script.py", "python3 ~/.agents/hooks/check-pipx.py < payload.json"),
    ("check-python-script.py", "cat script.py"),
    ("check-python-script.py", "grep -rn python3 script.py"),
    ("check-python-script.py", "command -v python3"),
    ("check-git-bypass.py", "git commit -m 'fix: a thing'"),
    ("check-git-bypass.py", 'git commit -m "docs: say --no-verify is blocked"'),
    ("check-git-bypass.py", "git commit -F msg.txt"),
    ("check-git-bypass.py", "git commit -mn"),
    ("check-git-bypass.py", "git commit -S -m x"),
    ("check-git-bypass.py", "FOO=1"),
    ("check-git-bypass.py", "FOO=1; git status"),
    ("check-git-bypass.py", "(git status)"),
    ("check-git-bypass.py", "git status;"),
    ("check-git-bypass.py", "echo $(git rev-parse HEAD)"),
    ("check-git-bypass.py", ""),
    ("check-git-bypass.py", "git push -n"),
    ("check-git-bypass.py", "git push --no-verbose"),
    ("check-git-bypass.py", "git merge -n main"),
    ("check-git-bypass.py", "git log -n 5"),
    ("check-git-bypass.py", "git tag -s v1.0.0 -m v1.0.0"),
    ("check-git-bypass.py", "git -c user.name=x commit -m x"),
    ("check-git-bypass.py", "git config commit.gpgsign"),
    ("check-git-bypass.py", "git config --get commit.gpgsign"),
    ("check-git-bypass.py", "git config commit.gpgsign true"),
    ("check-git-bypass.py", "git config --type=bool --get commit.gpgsign"),
    ("check-git-bypass.py", "git config core.hooksPath"),
    ("check-git-bypass.py", "git config --unset core.hooksPath"),
    ("check-git-bypass.py", "git config commit.template .gitmessage"),
    ("check-git-bypass.py", "SKIP=x make test"),
    ("check-git-bypass.py", "grep -rn -- --no-verify docs/"),
    ("check-git-bypass.py", "echo git commit --no-verify"),
    ("check-git-bypass.py", "prek install --allow-missing-config"),
    ("check-git-staging.py", "git add a.py b.py"),
    ("check-git-staging.py", "git add -- a.py"),
    ("check-git-staging.py", "git add src/"),
    ("check-git-staging.py", "git add ./a.py"),
    ("check-git-staging.py", "git add .gitignore"),
    ("check-git-staging.py", "git add -p a.py"),
    ("check-git-staging.py", "git add -- -A"),
    ("check-git-staging.py", "git commit -m x"),
    ("check-git-staging.py", "git commit -F msg.txt"),
    ("check-git-staging.py", "git commit -ma"),
    ("check-git-staging.py", "git commit --amend -m x"),
    ("check-git-staging.py", "git commit -m 'git add -A is blocked'"),
    ("check-git-staging.py", "git status"),
    ("check-git-staging.py", "git branch -a"),
    ("check-git-staging.py", "git log --all"),
    ("check-git-staging.py", "git diff ."),
    ("check-git-staging.py", "git restore --staged ."),
    ("check-git-staging.py", "echo git add ."),
    ("check-git-staging.py", "grep -rn 'git add -A' docs/"),
    ("check-psresourceget.py", "pwsh -c 'Install-PSResource Pester'"),
    ("check-psresourceget.py", "pwsh -c 'Get-PSResource'"),
    ("check-psresourceget.py", "pwsh -c 'Import-Module Pester; Invoke-Pester'"),
    ("check-psresourceget.py", "pwsh -c 'Get-Module -ListAvailable'"),
    ("check-psresourceget.py", "pwsh -c 'Reinstall-Module2 x'"),
    ("check-psresourceget.py", "grep -rn Install-Module docs/"),
    ("check-psresourceget.py", "echo 'Install-Module Pester'"),
    ("check-psresourceget.py", "cat scripts/Install-Module.ps1"),
    ("check-psresourceget.py", "ls -la"),
]

HOOKS = sorted(path.name for path in HOOKS_DIR.glob("check-*.py"))


@pytest.mark.parametrize(("hook", "command", "hint"), BLOCKED)
def test_blocks_with_hint(hook: str, command: str, hint: str) -> None:
    proc = run_hook(hook, bash(command))
    assert proc.returncode == 2
    assert hint in proc.stderr


@pytest.mark.parametrize(("hook", "command"), ALLOWED)
def test_allows(hook: str, command: str) -> None:
    proc = run_hook(hook, bash(command))
    assert proc.returncode == 0
    assert proc.stderr == ""


@pytest.mark.parametrize("hook", HOOKS)
def test_ignores_non_bash_tools(hook: str) -> None:
    proc = run_hook(hook, {"tool_name": "Read", "tool_input": {"file_path": "/x"}})
    assert proc.returncode == 0


def test_every_hook_has_cases() -> None:
    assert {hook for hook, *_ in BLOCKED} == set(HOOKS)
    assert {hook for hook, *_ in ALLOWED} == set(HOOKS)


PROJECT_GATED = [
    "uv pip install requests",
    "uv run --with rich x.py",
    "uv run --with-requirements r.txt x.py",
]


def project(tmp_path: Path, text: str) -> Path:
    """Write a pyproject.toml and return a directory two levels below it."""
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    sub = tmp_path / "pkg" / "src"
    sub.mkdir(parents=True)
    return sub


@pytest.mark.parametrize("command", PROJECT_GATED)
@pytest.mark.parametrize("nested", [False, True])
def test_cooldown_allows_when_project_sets_it(tmp_path: Path, command: str, nested: bool) -> None:
    sub = project(tmp_path, '[tool.uv]\nexclude-newer = "3 days"\n')
    proc = run_hook("check-uv-cooldown.py", bash(command, sub if nested else tmp_path))
    assert proc.returncode == 0
    assert proc.stderr == ""


@pytest.mark.parametrize("command", PROJECT_GATED)
def test_cooldown_blocks_when_project_lacks_it(tmp_path: Path, command: str) -> None:
    sub = project(tmp_path, '[project]\nname = "x"\n')
    proc = run_hook("check-uv-cooldown.py", bash(command, sub))
    assert proc.returncode == 2
    assert '--exclude-newer "3 days"' in proc.stderr


def test_cooldown_no_project_flag_ignores_project_config(tmp_path: Path) -> None:
    sub = project(tmp_path, '[tool.uv]\nexclude-newer = "3 days"\n')
    proc = run_hook("check-uv-cooldown.py", bash("uv run --no-project --with rich x.py", sub))
    assert proc.returncode == 2


@pytest.mark.parametrize("command", ["uvx ruff", "uv tool install ruff"])
def test_cooldown_tool_commands_ignore_project_config(tmp_path: Path, command: str) -> None:
    sub = project(tmp_path, '[tool.uv]\nexclude-newer = "3 days"\n')
    proc = run_hook("check-uv-cooldown.py", bash(command, sub))
    assert proc.returncode == 2


# --- wiring -----------------------------------------------------------------

CONFIG = HOOKS_DIR / "claude-code.json"
ROOT_VAR = '"${CLAUDE_PLUGIN_ROOT}"/'


def wired_scripts() -> list[str]:
    """Plugin-relative script paths the Claude Code hook config runs."""
    groups = json.loads(CONFIG.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    commands = [hook["command"] for group in groups for hook in group["hooks"]]
    assert all(command.startswith(f"python3 {ROOT_VAR}") for command in commands)
    return [command.removeprefix(f"python3 {ROOT_VAR}") for command in commands]


def test_config_wires_every_hook_once() -> None:
    assert sorted(wired_scripts()) == [f"hooks/{hook}" for hook in HOOKS]


def test_claude_manifest_points_at_the_config() -> None:
    manifest = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    assert manifest["hooks"] == "./hooks/claude-code.json"


def test_no_default_hook_files() -> None:
    # Codex and Cursor read hooks/hooks.json and Antigravity reads hooks.json
    # at the plugin root, each in its own format. The Claude Code config keeps
    # another name so no other tool picks it up by default.
    assert not (HOOKS_DIR / "hooks.json").exists()
    assert not (PLUGIN / "hooks.json").exists()
