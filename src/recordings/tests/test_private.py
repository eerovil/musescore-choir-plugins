"""private.py (#532): the choir's files never go in any copy of this public repository."""
import os
import stat
import subprocess

import pytest

from src.recordings import private


@pytest.fixture
def copies(tmp_path, monkeypatch):
    """A main checkout with a worktree outside it; the tools run from the worktree."""
    main, tree = tmp_path / "main", tmp_path / "tree"
    git = lambda *args: subprocess.run(["git", *args], cwd=main, check=True, capture_output=True)
    main.mkdir()
    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x")
    git("worktree", "add", "-q", str(tree))
    monkeypatch.setattr(private, "CHECKOUT", str(tree))
    private.public_copies.cache_clear()
    yield main, tree
    private.public_copies.cache_clear()


def test_the_main_checkout_and_every_worktree_count(copies, tmp_path):
    main, tree = copies
    assert private.in_repository(str(main / "out")) and private.in_repository(str(tree / "out"))
    assert not private.in_repository(str(tmp_path / "elsewhere"))


def test_a_safe_looking_folder_with_a_link_into_a_copy_is_refused_where_it_is_written(copies, tmp_path):
    main, _ = copies
    out = tmp_path / "out"
    out.mkdir()
    (out / "lineups").symlink_to(main)
    private.refuse_public(str(out))                        # the folder itself is outside
    with pytest.raises(SystemExit, match="inside this repository"):
        private.refuse_public(str(out / "lineups" / "jm"))
    with pytest.raises(SystemExit):
        private.private_folder(str(out / "lineups"))


def test_a_link_anywhere_under_a_tools_folder_into_a_copy_is_refused(copies, tmp_path):
    main, _ = copies
    out = tmp_path / "out"
    (out / "a" / "b").mkdir(parents=True)
    (out / "a" / "b" / "asked.json").symlink_to(main / "asked.json")      # need not exist yet
    (out / "fine").symlink_to(tmp_path)                                     # a link elsewhere is fine
    with pytest.raises(SystemExit, match="inside this repository"):
        private.refuse_links_out(str(out))
    with pytest.raises(SystemExit):
        private.private_folder(str(out))
    (out / "a" / "b" / "asked.json").unlink()
    private.refuse_links_out(str(out))


def test_a_private_folder_is_its_owners_only(copies, tmp_path):
    made = private.private_folder(str(tmp_path / "a" / "b"))
    assert stat.S_IMODE(os.stat(made).st_mode) == 0o700


def test_outside_git_this_checkout_is_all_there_is(tmp_path, monkeypatch):
    monkeypatch.setattr(private, "CHECKOUT", str(tmp_path))
    private.public_copies.cache_clear()
    try:
        assert private.public_copies() == (os.path.realpath(tmp_path),)
    finally:
        private.public_copies.cache_clear()
