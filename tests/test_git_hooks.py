"""Tests for the git hook scripts in scripts/hooks, run against real git repositories."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parent.parent / "scripts" / "hooks"
GUARD = HOOKS_DIR / "guard.sh"
CHECK_BRANCH_NAME = HOOKS_DIR / "check-branch-name.sh"
CHECK_COMMIT_MSG = HOOKS_DIR / "check-commit-msg.sh"
FORMAT_MERGE_MSG = HOOKS_DIR / "format-merge-msg.sh"

GIT = shutil.which("git")
assert GIT is not None, "git is required to run these tests"


def _env(**extra: str) -> dict[str, str]:
    # Drop GIT_* variables (a hook run sets some) and ignore the user's git config.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.com",
    )
    env.update(extra)
    return env


def _run(command: list[str], cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed paths and test data only
        command, cwd=cwd, env=_env(**env), capture_output=True, text=True, check=False
    )


def _git(cwd: Path, *args: str) -> None:
    assert GIT is not None
    result = _run([GIT, *args], cwd)
    assert result.returncode == 0, result.stderr


def _repo_on_branch(path: Path, branch: str) -> Path:
    path.mkdir()
    _git(path, "init", "-q", "-b", branch)
    return path


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(filename, encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", f"add {filename}")


def _message_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "COMMIT_EDITMSG"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "message",
    [
        "✨ feat(api): add monthly expenses endpoint",
        "✨ feat: add monthly expenses endpoint",
        "🐛 fix(config): read the log level",
        "🔧 chore: update dependencies",
        "📝 docs(readme): explain the hooks",
        "♻️ refactor(api): split the handler",
        "♻ refactor(api): split the handler",
        "✅ test(hooks): cover the branch check",
        "👷 ci: pin the checkout action",
        "🏗️ build: update the lockfile",
        "🏗 build: update the lockfile",
        "⚡️ perf(db): add an index",
        "⚡ perf(db): add an index",
        "🎨 style: reformat the tests",
        "⏪ revert: undo the endpoint",
        "🔀 merge(feat/ata-1-expenses): into master",
        "✨ feat(any scope: free text): subject",
        "feat(api): the gitmoji is optional in commits",
        "✨ feat: Subject that starts with an uppercase letter",
    ],
)
def test_commit_msg_accepts_valid_messages(tmp_path: Path, message: str) -> None:
    result = _run([str(CHECK_COMMIT_MSG), str(_message_file(tmp_path, message + "\n"))], tmp_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "message",
    [
        "",
        "add monthly expenses endpoint",
        "✨ add monthly expenses endpoint",
        "feat add monthly expenses endpoint",
        "✨ feat(api) add monthly expenses endpoint",
        "✨ feat(api):",
        "✨ feat(api): ",
        "✨ feat(): subject",
        "✨ feat!: breaking change",
        "✨ feat(api)!: breaking change",
        "💥 feat!: breaking change",
        "💥 feat: breaking change",
        "🚀 release: v1.0.0",
        "release: v1.0.0",
        "✨ feature(api): unknown type",
        "🐛 feat(api): wrong gitmoji for feat",
        "✨ fix(api): wrong gitmoji for fix",
        "💄 style: the old gitmoji for style",
        "🎨 feat: style gitmoji on a feat",
        "✨feat(api): missing space after the gitmoji",
        "# comment only",
    ],
)
def test_commit_msg_rejects_invalid_messages(tmp_path: Path, message: str) -> None:
    result = _run([str(CHECK_COMMIT_MSG), str(_message_file(tmp_path, message + "\n"))], tmp_path)

    assert result.returncode == 1
    assert "error:" in result.stderr


def test_commit_msg_reads_only_the_first_line_and_skips_comments(tmp_path: Path) -> None:
    message = "# Please enter the commit message\n✨ feat: valid subject\n\nfree body text\n"

    result = _run([str(CHECK_COMMIT_MSG), str(_message_file(tmp_path, message))], tmp_path)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "title",
    [
        "✨ feat(api): add monthly expenses endpoint",
        "♻️ refactor: split the handler",
        "🏗 build: update the lockfile",
    ],
)
def test_commit_msg_with_required_gitmoji_accepts_a_title_with_gitmoji(
    tmp_path: Path, title: str
) -> None:
    result = _run(
        [str(CHECK_COMMIT_MSG), "--require-gitmoji", str(_message_file(tmp_path, title + "\n"))],
        tmp_path,
    )

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "title",
    [
        "feat(api): add monthly expenses endpoint",
        "feat: add monthly expenses endpoint",
        "🐛 feat(api): wrong gitmoji",
        "✨ feat!: breaking change",
    ],
)
def test_commit_msg_with_required_gitmoji_rejects_a_title_without_a_matching_gitmoji(
    tmp_path: Path, title: str
) -> None:
    result = _run(
        [str(CHECK_COMMIT_MSG), "--require-gitmoji", str(_message_file(tmp_path, title + "\n"))],
        tmp_path,
    )

    assert result.returncode == 1
    assert "error:" in result.stderr


@pytest.mark.parametrize(
    "branch",
    [
        "main",
        "master",
        "feat/ata-12-expenses",
        "fix/ata-1-a",
        "chore/ata-40-hooks",
        "docs/ata-3-readme",
        "refactor/ata-3-handler",
        "test/ata-3-hooks",
        "ci/ata-3-pipeline",
        "build/ata-3-lockfile",
        "perf/ata-3-index",
        "style/ata-3-format",
        "hotfix/ata-9-outage",
        "feat/ata-123-abcdefghijklmno",
    ],
)
def test_branch_name_accepts_valid_branches(tmp_path: Path, branch: str) -> None:
    repo = _repo_on_branch(tmp_path / "repo", branch)

    result = _run([str(CHECK_BRANCH_NAME)], repo)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "branch",
    [
        "ata-22-base",
        "feat/ata-12",
        "feat/ata-12-",
        "feat/12-expenses",
        "feat/expenses",
        "feature/ata-12-expenses",
        "release/ata-12-v1",
        "feat/ATA-12-expenses",
        "feat/ata-12-Expenses",
        "feat/ata-12-two-words",
        "feat/ata-12-two_words",
        "feat/ata-12-abcdefghijklmnop",
        "feat/ata-x-expenses",
        "dev",
        "wip/ata-12-expenses",
    ],
)
def test_branch_name_rejects_invalid_branches(tmp_path: Path, branch: str) -> None:
    repo = _repo_on_branch(tmp_path / "repo", branch)

    result = _run([str(CHECK_BRANCH_NAME)], repo)

    assert result.returncode == 1
    assert branch in result.stderr


def test_branch_name_passes_on_a_detached_head(tmp_path: Path) -> None:
    repo = _repo_on_branch(tmp_path / "repo", "master")
    _commit(repo, "base.txt")
    _git(repo, "checkout", "-q", "--detach")

    result = _run([str(CHECK_BRANCH_NAME)], repo)

    assert result.returncode == 0, result.stderr


def test_guard_skips_the_command_on_a_hotfix_branch(tmp_path: Path) -> None:
    repo = _repo_on_branch(tmp_path / "repo", "hotfix/ata-9-outage")

    result = _run([str(GUARD), "false"], repo)

    assert result.returncode == 0


@pytest.mark.parametrize("branch", ["feat/ata-9-outage", "master", "hotfix-ata-9"])
def test_guard_runs_the_command_on_any_other_branch(tmp_path: Path, branch: str) -> None:
    repo = _repo_on_branch(tmp_path / "repo", branch)

    result = _run([str(GUARD), "sh", "-c", "exit 3"], repo)

    assert result.returncode == 3


def test_format_merge_msg_rewrites_the_message_of_a_local_merge(tmp_path: Path) -> None:
    repo = _repo_on_branch(tmp_path / "repo", "master")
    _commit(repo, "base.txt")
    _git(repo, "checkout", "-q", "-b", "feat/ata-1-expenses")
    _commit(repo, "feature.txt")
    _git(repo, "checkout", "-q", "master")
    _commit(repo, "other.txt")
    _git(repo, "merge", "--no-ff", "--no-commit", "-q", "feat/ata-1-expenses")
    message = _message_file(tmp_path, "Merge branch 'feat/ata-1-expenses'\n")

    result = _run([str(FORMAT_MERGE_MSG), str(message)], repo, PRE_COMMIT_COMMIT_MSG_SOURCE="merge")

    assert result.returncode == 0, result.stderr
    assert message.read_text(encoding="utf-8") == "🔀 merge(feat/ata-1-expenses): into master\n"


@pytest.mark.parametrize("source", ["", "message", "squash", "commit"])
def test_format_merge_msg_leaves_other_commits_untouched(tmp_path: Path, source: str) -> None:
    repo = _repo_on_branch(tmp_path / "repo", "master")
    original = "✨ feat: a regular commit\n"
    message = _message_file(tmp_path, original)

    result = _run([str(FORMAT_MERGE_MSG), str(message)], repo, PRE_COMMIT_COMMIT_MSG_SOURCE=source)

    assert result.returncode == 0, result.stderr
    assert message.read_text(encoding="utf-8") == original
