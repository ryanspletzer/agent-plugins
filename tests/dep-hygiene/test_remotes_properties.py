"""Property tests for the remote and pull request URL readers in plugins/dep-hygiene/lib."""

import importlib.util
from pathlib import Path
from types import ModuleType

from hypothesis import given
from hypothesis import strategies as st

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "plugins/dep-hygiene/lib"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_props", LIB / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rest = load("gh_rest")
discovery = load("repo_discovery")

OWNERS = st.from_regex(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,10}[A-Za-z0-9])?", fullmatch=True)
# A repo name may hold dots; one that ends in .git cannot be told from the suffix.
NAMES = st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,14}", fullmatch=True).filter(
    lambda name: not name.endswith(".git")
)
HOSTS = st.sampled_from(["github.com", "ghe.example.com", "127.0.0.1:41234"])
PADDING = st.sampled_from(["", " ", "\n", "  \n"])
GIT_SUFFIXES = st.sampled_from(["", ".git", "/", ".git/"])


@st.composite
def remotes(draw: st.DrawFn) -> tuple[str, str, str]:
    """A remote URL in one of the shapes git accepts, with its owner and name."""
    owner, name, host = draw(OWNERS), draw(NAMES), draw(HOSTS)
    shape = draw(
        st.sampled_from(
            [
                "https://{host}/{owner}/{name}",
                "http://local_proxy@{host}/git/{owner}/{name}",
                "ssh://git@{host}/{owner}/{name}",
                "git@{host}:{owner}/{name}",
            ]
        )
    )
    url = shape.format(host=host, owner=owner, name=name) + draw(GIT_SUFFIXES)
    return draw(PADDING) + url + draw(PADDING), owner, name


@given(remotes())
def test_remote_repo_reads_owner_and_name_from_any_remote(remote: tuple[str, str, str]) -> None:
    url, owner, name = remote
    assert rest.remote_repo(url) == f"{owner}/{name}"


@given(st.text(max_size=60))
def test_remote_repo_never_raises(text: str) -> None:
    repo = rest.remote_repo(text)
    assert repo is None or repo.count("/") == 1


@given(OWNERS, NAMES, GIT_SUFFIXES, st.booleans())
def test_owner_filter_reads_the_owner_of_a_github_remote(
    owner: str, name: str, suffix: str, ssh: bool
) -> None:
    prefix = "git@github.com:" if ssh else "https://github.com/"
    match = discovery.GITHUB_REMOTE_OWNER_RE.match(f"{prefix}{owner}/{name}{suffix}")
    assert match is not None
    assert match.group(1) == owner


@given(
    OWNERS,
    NAMES,
    st.sampled_from(
        [
            "https://gitlab.com/",
            "https://github.com.example.org/",
            "https://example.org/github.com/",
            "git@github.com.example.org:",
            "http://github.com/",
            "https://notgithub.com/",
        ]
    ),
)
def test_owner_filter_ignores_remotes_on_other_hosts(owner: str, name: str, prefix: str) -> None:
    assert discovery.GITHUB_REMOTE_OWNER_RE.match(f"{prefix}{owner}/{name}.git") is None


PULL_SUFFIXES = st.sampled_from(["", "/", "/files", "/checks", "#issuecomment-1", "?diff=split"])
NUMBERS = st.integers(min_value=1, max_value=10**7)


@given(OWNERS, NAMES, NUMBERS, st.sampled_from(["https", "http"]), HOSTS, PULL_SUFFIXES, PADDING)
def test_pull_path_reads_any_pull_request_url(
    owner: str, name: str, number: int, scheme: str, host: str, suffix: str, padding: str
) -> None:
    url = f"{padding}{scheme}://{host}/{owner}/{name}/pull/{number}{suffix}{padding}"
    assert rest.pull_path(url) == f"repos/{owner}/{name}/pulls/{number}"


@given(OWNERS, NAMES, NUMBERS, st.sampled_from(["issues", "pulls", "commit", "tree", "pull/x"]))
def test_pull_path_refuses_other_github_urls(owner: str, name: str, number: int, kind: str) -> None:
    assert rest.pull_path(f"https://github.com/{owner}/{name}/{kind}/{number}") is None


@given(st.text(max_size=60))
def test_pull_path_never_raises(text: str) -> None:
    path = rest.pull_path(text)
    assert path is None or path.startswith("repos/")
