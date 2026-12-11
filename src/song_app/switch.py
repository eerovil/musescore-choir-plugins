"""Move a song and its concert recordings to another version, all at once (#530).

A recording is listed only while its ``song_prefix`` is the song's live ``prefix``, so the two
change in one database batch: every list's row, and every recording that was checked against the
new version. The batch opens with a guard that fails it, undoing all of it, unless the song's
lists and their recordings are exactly as they were read. This is the only code that moves
recordings.

Before a batch is sent, what it will do is written down as an operation: on disk, and in R2 as
``switches/<version's prefix>switch.json``, outside every folder the site serves (#531 review:
it names every list's rows and recordings, so a reader of one list must not get it). New version names are never reused, so the rows
say afterwards whether an operation went through, also when its answer was lost (``settle``).
"""
import json
import os
import secrets
import tempfile
import time
from typing import Callable, Dict, List, Optional, Sequence

from . import publish
from .publish import SAME_LISTS, Cloudflare, PublishError

FILE = "switch.json"
PRIVATE = "switches/"   # no site route serves a key outside a song's own folder


def journal(prefix: str) -> str:
    """Where the operation that made the version at `prefix` is kept."""
    return PRIVATE + prefix + FILE
ROW = ("choir", "slug", "title", "prefix", "parts", "duration", *publish.CREDITS)

# json('changed') is no JSON, and that error is what fails the batch: D1 has no RAISE outside a
# trigger. One JSON text per question, so a song with a hundred recordings is still three parameters.
GUARD = (
    "SELECT json(CASE WHEN {lists} "
    "AND (SELECT COUNT(*) FROM recordings r JOIN json_each(?2) w "
    "ON r.choir = json_extract(w.value, '$.choir') AND r.song_prefix = json_extract(w.value, '$.prefix') "
    "WHERE r.slug = ?1) = json_array_length(?3) "
    "AND NOT EXISTS (SELECT 1 FROM json_each(?3) c WHERE NOT EXISTS ("
    "SELECT 1 FROM recordings r JOIN json_each(?2) w "
    "ON r.choir = json_extract(w.value, '$.choir') AND r.song_prefix = json_extract(w.value, '$.prefix') "
    "WHERE r.slug = ?1 AND r.choir = json_extract(c.value, '$.choir') "
    "AND r.id = json_extract(c.value, '$.id') AND r.content = json_extract(c.value, '$.content'))) "
    "THEN '1' ELSE 'changed' END)")
EVERY_LIST = SAME_LISTS.format(slug=1, lists=2)
THESE_LISTS = EVERY_LIST.split(" AND ", 1)[1]   # the same, whatever other lists there are


class Changed(PublishError):
    """Nothing moved: a song row or a recording is not what it was when it was read."""

    def __init__(self, message: str, recordings_only: bool = False):
        self.recordings_only = recordings_only
        super().__init__(message)


def read_rows(client: Cloudflare, slug: str, only: Sequence[str] = ()) -> Dict[str, Dict]:
    """The song's rows on the site, by list; `only` leaves the others out."""
    rows = publish._rows(client.query(f"SELECT {', '.join(ROW)} FROM songs WHERE slug = ?", [slug]), ROW)
    return {r["choir"]: {**r, "parts": json.loads(r["parts"])}
            for r in sorted(rows, key=lambda r: r["choir"]) if not only or r["choir"] in only}


def read_recordings(client: Cloudflare, slug: str, lists: Dict[str, str], hidden: bool = False) -> List[Dict]:
    """The recordings lined up with these versions, {list: prefix}; `hidden`: those on the same
    lists that are lined up with another version, which the site does not show."""
    columns = ("choir", "id", "content", "name", "song_prefix", "prefix", "duration")
    rows = publish._rows(client.query(
        f"SELECT {', '.join(columns)} FROM recordings WHERE slug = ? ORDER BY choir, id", [slug]), columns)
    return [r for r in rows if r["choir"] in lists and (lists[r["choir"]] == r["song_prefix"]) != hidden]


def cut(recording: Dict) -> Dict:
    """What names one cut of one recording: re-lining it up gives it another content."""
    return {k: recording[k] for k in ("choir", "id", "content")}


def operation(kind: str, slug: str, fingerprint: str, rows: Dict[str, Dict], versions: Dict[str, Dict],
              recordings: Sequence[Dict], every_list: bool, records: Dict[str, Optional[Dict]],
              previous: Dict[str, Optional[Dict]], cuts: Optional[Sequence[Dict]] = None) -> Dict:
    """What one switch will do. `records` are the local publish records to keep once it is live,
    `previous` the ones they replace, which the way back puts back. `cuts` are the recordings
    lined up again with the new bars (#532): {choir, id, old, new}, each side its {prefix,
    content, duration}; the others keep their cut and only follow the version."""
    return {"id": secrets.token_hex(8), "kind": kind, "slug": slug, "input": fingerprint,
            "at": time.time(), "every_list": every_list,
            "lists": {choir: {"old": rows[choir], "new": {k: v for k, v in versions[choir].items()
                                                          if k != "credits"}} for choir in rows},
            "recordings": [cut(r) for r in recordings], "records": records,
            # a list switched with new cuts (add_verses --new-bars) says so, also with none to move
            **({"cuts": list(cuts)} if cuts is not None else {}),
            "previous": previous}


def statements(op: Dict) -> List:
    """The batch: the guard, then every row."""
    slug = op["slug"]
    old = publish.lists_param({c: v["old"]["prefix"] for c, v in op["lists"].items()})
    guard = GUARD.format(lists=EVERY_LIST if op["every_list"] else THESE_LISTS)
    out = [(guard, [slug, old, json.dumps(op["recordings"], ensure_ascii=False)])]
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    lists = {choir: change["new"]["prefix"] for choir, change in op["lists"].items()}
    for c in op.get("cuts") or []:
        # before the rows below, which move every recording still on the old version: this one is not
        new = c["new"]
        out.append(("UPDATE recordings SET song_prefix = ?, prefix = ?, content = ?, duration = ?, published_at = ? "
                    "WHERE choir = ? AND slug = ? AND id = ? AND content = ?",
                    [lists[c["choir"]], new["prefix"], new["content"], new["duration"], now,
                     c["choir"], slug, c["id"], c["old"]["content"]]))
    for choir, change in op["lists"].items():
        new, was = change["new"], change["old"]["prefix"]
        out.append(("UPDATE songs SET prefix = ?, parts = ?, duration = ?, published_at = ? "
                    "WHERE choir = ? AND slug = ? AND prefix = ?",
                    [new["prefix"], json.dumps(new["parts"], ensure_ascii=False), new["duration"], now,
                     choir, slug, was]))
        out.append(("UPDATE recordings SET song_prefix = ? WHERE choir = ? AND slug = ? AND song_prefix = ?",
                    [new["prefix"], choir, slug, was]))
    return out


def outcome(op: Dict, lists: Dict[str, str]) -> Dict[str, List[str]]:
    """What became of `op`, from the version each list serves now: the lists serving its new
    version (``new``), the old one (``old``), and any other or none (``other``)."""
    out: Dict[str, List[str]] = {"new": [], "old": [], "other": []}
    for choir, change in op["lists"].items():
        live = lists.get(choir)
        out["new" if live == change["new"]["prefix"] else
            "old" if live == change["old"]["prefix"] else "other"].append(choir)
    return out


def send(client: Cloudflare, op: Dict) -> List[str]:
    """Make the switch, and read the rows to know that it happened. Gives the lists that serve
    the new version now: one published again right after the switch is left out. Raises
    ``Changed`` when the site was not as read, ``PublishError`` when nothing moved for another
    reason."""
    failed = None
    try:
        client.batch(statements(op))
    except PublishError as exc:
        failed = exc
    lists = publish.site_lists(client, op["slug"])
    went = outcome(op, lists)
    if went["new"] or (failed is None and not went["old"]):
        return went["new"]
    added = [c for c in lists if c not in op["lists"]] if op["every_list"] else []
    if went["other"] or added:
        raise Changed("the song was published, moved or removed on the site meanwhile ("
                      + ", ".join(went["other"] + added) + "); nothing was changed")
    live = read_recordings(client, op["slug"], {c: v["old"]["prefix"] for c, v in op["lists"].items()})
    if sorted(map(json.dumps, map(cut, live))) != sorted(map(json.dumps, op["recordings"])):
        raise Changed("a recording of the song was added or changed meanwhile; nothing was changed",
                      recordings_only=True)
    raise PublishError(f"the switch did not go through, nothing was changed: "
                       f"{failed or 'the site says it did, and still serves the old version'}")


# ---------------------------------------------------------------------------
# Operations on disk
# ---------------------------------------------------------------------------
def save(folder: str, op: Dict) -> None:
    """Write `op` whole, so that a crash leaves either none of it or all of it."""
    os.makedirs(folder, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump(op, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(folder, f"{op['id']}.json"))


def unsettled(folder: str) -> List[Dict]:
    """The operations whose end is not known, oldest first."""
    ops = []
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        if name.endswith(".json"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                op = json.load(f)
            if not op.get("settled"):
                ops.append(op)
    return sorted(ops, key=lambda op: op["at"])


def settle(client: Cloudflare, folder: str, slug: str, keep: Callable[[Dict, List[str]], None],
           log: Callable[[str], None]) -> None:
    """Find out what became of every attempt that did not see its own end.

    `keep(op, lists)` saves the local records of an operation that went through, for the lists
    still serving it. An attempt that did not go through stays on file: its request may yet
    arrive, and then a later run finds it. Nothing is ever sent again."""
    ops = unsettled(folder)
    if not ops:
        return
    lists = publish.site_lists(client, slug)
    for op in ops:
        went = outcome(op, lists)
        if went["new"]:
            log(f"An earlier run's switch went through on {', '.join(went['new'])}.")
            keep(op, went["new"])
            moved_on = went["old"] + went["other"]
            if moved_on:
                log(f"{', '.join(moved_on)} {'has' if len(moved_on) == 1 else 'have'} another version "
                    "since; left alone.")
            save(folder, {**op, "settled": "done"})
        elif not went["old"]:
            log(f"An earlier run's version is not live on {', '.join(went['other'])}: another version "
                "was published since. Nothing is sent again.")
            save(folder, {**op, "settled": "replaced"})


def made_by(client: Cloudflare, choir: str, slug: str, prefix: str) -> Optional[Dict]:
    """The operation that made `choir`'s version at `prefix`, or None for an ordinary publish's.
    One that does not name this list, song and version as its own is not taken."""
    key = journal(prefix)
    if not any(o["key"] == key for o in client.list(key)):
        return None
    op = json.loads(client.get(key))
    mine = (op.get("lists") or {}).get(choir) or {}
    if op.get("slug") != slug or (mine.get("new") or {}).get("prefix") != prefix:
        return None
    return op


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def version_files(client: Cloudflare, prefix: str) -> Dict[str, Dict]:
    """The files of a version by name, checked against its own manifest: every one it names."""
    found = {o["key"][len(prefix):]: o for o in client.list(prefix)}
    if "manifest.json" not in found:
        raise PublishError(f"{prefix} has no manifest.json on the site any more")
    manifest = json.loads(client.get(prefix + "manifest.json"))
    wanted = ["score.musicxml", "timing.json", "score.mid",
              *(p["file"] for p in manifest.get("parts") or [] if p.get("file"))]
    missing = [name for name in wanted if name not in found]
    if missing:
        raise PublishError(f"{prefix} is not whole any more: {', '.join(missing)} is gone")
    return found


def copy_version(client: Cloudflare, choir: str, slug: str, row: Dict,
                 log: Callable[[str], None]) -> Dict:
    """Copy the version `row` names into a fresh folder of the list, where the site's clean-up
    leaves it alone, and read it back. A file that is gone stops it."""
    old = row["prefix"]
    files = version_files(client, old)
    version = publish.new_version()
    new = f"songs/{choir}/{slug}/{version}/"
    names = [n for n in files if n not in ("manifest.json", FILE)] + ["manifest.json"]
    log(f"Copying {len(names)} files of the earlier version for {choir}")
    for name in names:
        data = client.get(old + name)
        if name == "manifest.json":
            data = json.dumps({**json.loads(data), "version": version, "choir": choir},
                              ensure_ascii=False).encode()
        kind = ((files[name].get("http_metadata") or {}).get("contentType")
                or publish._TYPES.get(os.path.splitext(name)[1], "application/octet-stream"))
        client.put(new + name, data, kind)
    version_files(client, new)
    return {"version": version, "prefix": new, "files": [new + n for n in names],
            "parts": row["parts"], "duration": row["duration"]}


def attach(client: Cloudflare, op: Dict) -> None:
    """Keep `op` for every version it makes live, where the site serves none of it: the way back
    reads it there."""
    data = json.dumps(op, ensure_ascii=False).encode()
    for change in op["lists"].values():
        client.put(journal(change["new"]["prefix"]), data, "application/json")
