"""Where the choir's recordings, cuts and timings may be written: never in a copy of this repository,
which is public (docs/guide/recording-line-up.md). Standard library only, so the recording tools'
own environment and the app's both use it (#532).

A copy is this checkout, the main checkout git shares it with, and every worktree git lists for it.
A path is checked as it resolves through links, at the very file or folder about to be written or
removed, so a safe-looking --out holding a link into a copy is refused too.
"""
import functools
import os
import subprocess

HERE = os.path.dirname(os.path.realpath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))


@functools.lru_cache(maxsize=1)
def public_copies() -> tuple:
    """This checkout, and the main checkout and worktrees git knows for it."""
    copies = {CHECKOUT}
    try:
        # a few ms; 10 s is only so a stuck git cannot hang a line-up. Output is paths, read as UTF-8.
        common = subprocess.run(["git", "-C", CHECKOUT, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
        listed = subprocess.run(["git", "-C", CHECKOUT, "worktree", "list", "--porcelain"],
                                capture_output=True, text=True, encoding="utf-8", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return tuple(sorted(copies))       # not a git checkout (a copied tool): this folder is all there is
    if common.returncode == 0 and common.stdout.strip():
        copies.add(os.path.dirname(common.stdout.strip()))
    if listed.returncode == 0:
        copies.update(line[len("worktree "):] for line in listed.stdout.splitlines() if line.startswith("worktree "))
    return tuple(sorted(os.path.realpath(c) for c in copies))


def in_repository(path: str) -> bool:
    """Whether `path`, followed through links, is in a copy of this repository."""
    real = os.path.realpath(path) + os.sep
    return any(real.startswith(copy + os.sep) for copy in public_copies())


def refuse_public(*paths: str) -> None:
    """Stop before writing or removing any of `paths` when one is in a copy of this repository."""
    inside = [p for p in paths if in_repository(p)]
    if inside:
        raise SystemExit(f"{inside[0]} is inside this repository, which is public: "
                         "recordings, cuts and timings go in a folder outside it")


def refuse_links_out(folder: str) -> None:
    """Stop when a link anywhere under `folder` (a tool's own output) could lead into a copy of this
    repository. A link to a folder is refused whatever its target, since links further down it are
    not looked at; a link to a file (or to nothing yet) only when it leads into a copy: asked.json,
    a temporary file or a part the tool writes through it."""
    refuse_public(folder)
    for top, dirs, files in os.walk(folder):        # links are listed, not followed
        links = [os.path.join(top, n) for n in dirs + files if os.path.islink(os.path.join(top, n))]
        folders = [link for link in links if os.path.isdir(link)]
        if folders:
            raise SystemExit(f"{folders[0]} is a link to a folder: a tool's own output holds no folder "
                             "links, so nothing in it is written through one into this public repository")
        refuse_public(*links)


def refuse_any_link(folder: str) -> None:
    """Stop when `folder` (a folder a tool owns whole, such as add_verses.py's) is itself a link or
    holds one anywhere, whatever it leads to, even nowhere yet: nothing the tool writes there, nor
    its owner-only mode, goes through a link to another file."""
    refuse_public(folder)
    links = [folder] if os.path.islink(folder) else []
    for top, dirs, files in os.walk(folder):        # links are listed, not followed
        links += [os.path.join(top, n) for n in dirs + files if os.path.islink(os.path.join(top, n))]
    if links:
        raise SystemExit(f"{links[0]} is a link: this tool's own folder holds no links, so nothing "
                         "it writes goes through one to another file")


def private_folder(path: str) -> str:
    """Make `path` (if need be) readable by its owner only, and give it. The tool owns it whole, so
    no link at all is let in it (refuse_any_link)."""
    refuse_any_link(path)
    os.makedirs(path, exist_ok=True)
    os.chmod(path, 0o700)
    return path
