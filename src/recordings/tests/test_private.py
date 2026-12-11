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
    (tmp_path / "x.wav").write_bytes(b"")
    (out / "fine.wav").symlink_to(tmp_path / "x.wav")                       # a file link elsewhere is fine
    with pytest.raises(SystemExit, match="inside this repository"):
        private.refuse_links_out(str(out))
    with pytest.raises(SystemExit):
        private.private_folder(str(out))
    (out / "a" / "b" / "asked.json").unlink()
    private.refuse_links_out(str(out))


def test_a_folder_link_is_refused_whatever_it_leads_to(copies, tmp_path):
    """An outside folder whose own child links into a copy: the walk does not follow folder links,
    so any folder link at all is refused, and nothing is written in the copy (round 4 of #532)."""
    main, _ = copies
    outside, out = tmp_path / "outside", tmp_path / "out"
    outside.mkdir()
    (outside / "01-one").symlink_to(main)
    out.mkdir()
    (out / "songs").symlink_to(outside)
    before = sorted(os.listdir(main))
    with pytest.raises(SystemExit, match="link to a folder"):
        private.refuse_links_out(str(out))
    with pytest.raises(SystemExit, match="is a link"):
        private.private_folder(str(out))
    (outside / "01-one").unlink()
    with pytest.raises(SystemExit, match="link to a folder"):           # a harmless target too
        private.refuse_links_out(str(out))
    assert sorted(os.listdir(main)) == before


@pytest.mark.parametrize("where", ["file", "dangling", "root"])
def test_a_tools_own_folder_holds_no_link_at_all(copies, tmp_path, where):
    """An outside file, one not there yet, or the folder itself linked elsewhere: refused, and the
    outside target is left as it was, mode and all (review round 5 of #532)."""
    outside, out = tmp_path / "outside", tmp_path / "verses"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine")
    os.chmod(outside, 0o755)
    if where == "root":
        out.symlink_to(outside)
    else:
        (out / "work").mkdir(parents=True)
        (out / "work" / "places.txt").symlink_to(outside / ("keep.txt" if where == "file" else "new.json"))
    with pytest.raises(SystemExit, match="is a link"):
        private.private_folder(str(out))
    assert sorted(os.listdir(outside)) == ["keep.txt"] and (outside / "keep.txt").read_text() == "mine"
    assert stat.S_IMODE(os.stat(outside).st_mode) == 0o755
    if where != "root":
        private.refuse_links_out(str(out))       # find.py and align.py keep the narrower rule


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
