"""What merging a fetched version would do to a folder, worked out without changing it.

Git computes the same merge that "Merge Changes" would make, and says what kind
of conflict each file has. This module only puts Git's answer in a list.
"""

import pathlib
from dataclasses import dataclass, field

from cod_sync.git import gitCmdBinary

from ssc_files import files


@dataclass
class Clash:
    """A file that Git can't settle, and what the merge leaves in the folder for it.

    marked       both versions, between conflict markers
    binary       this device's version
    they_deleted this device's changed version, which theirs deletes
    you_deleted  their changed version, which this device deleted
    other        anything else that Git reports, such as two new names for one file
    """

    path: str
    kind: str
    git_says: str = ""  # for "other"


@dataclass
class MergePreview:
    ours: str  # this device's head, or "" before it has one
    theirs: str | None
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    combined: list[str] = field(default_factory=list)  # both sides changed it, in different places
    deleted: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)
    rewritten: list[tuple[str, str]] = field(default_factory=list)  # renamed, with different contents
    clashes: list[Clash] = field(default_factory=list)
    in_the_way: list[str] = field(default_factory=list)  # files here that Files hasn't saved
    unsaved: list[str] = field(default_factory=list)
    started: bool = False  # this merge was begun and isn't finished; see open_merge
    unrelated: bool = False  # the two histories share no beginning, so Files can't merge them

    @property
    def changes_files(self):
        return bool(self.added or self.changed or self.combined or self.deleted
                    or self.renamed or self.rewritten or self.clashes)

    @property
    def shown(self):
        """Names the two versions compared here, so that a merge can insist on the same two."""
        return f"{self.ours}:{self.theirs}"


def merge_preview(files_root, participant_hex, context, niche, teammate_id):
    """Preview merging a teammate's fetched version of a niche.

    Returns None if there is no checkout to merge it into. A version that is already
    merged changes nothing, though the teammate's list of folders may still have news.
    """
    git_dir = files._niche_git_dir(files_root, context, niche)
    checkout = files.get_checkout(files_root, participant_hex, context, niche)
    if checkout is None or not pathlib.Path(checkout).is_dir():
        return None
    theirs = files._resolve_ref(git_dir, files._peer_ref_name(teammate_id))
    ours = files._resolve_ref(git_dir, "HEAD") or ""
    if theirs is None or (ours and files._is_ancestor(git_dir, theirs)):
        return MergePreview(ours, theirs)
    preview = MergePreview(ours, theirs)

    if ours and not _related(git_dir, theirs):
        preview.unrelated = True
        return preview
    if ours:
        tree = _list_changes(preview, git_dir, checkout)
    else:
        tree = theirs
        preview.added = files._tree_paths(git_dir, theirs)
    preview.unsaved = [entry["path"] for entry in
                       files.status(files_root, participant_hex, context, niche, checkout)]
    if not preview.unsaved:
        preview.in_the_way = files._would_replace(git_dir, checkout, tree)
    return preview


def open_merge(files_root, participant_hex, context, niche):
    """The merge that this folder is in the middle of, or None.

    Git records which version is being merged (MERGE_HEAD). So this stays the same
    whatever is fetched meanwhile, and whether the version came from a teammate or
    from another of this person's own devices.
    """
    git_dir = files._niche_git_dir(files_root, context, niche)
    checkout = files.get_checkout(files_root, participant_hex, context, niche)
    if checkout is None or not pathlib.Path(checkout).is_dir():
        return None
    theirs, ours = files._resolve_ref(git_dir, "MERGE_HEAD"), files._resolve_ref(git_dir, "HEAD")
    if theirs is None or ours is None:
        return None
    preview = MergePreview(ours, theirs, started=True)
    _list_changes(preview, git_dir, checkout)
    return preview


def _related(git_dir, theirs):
    return bool(gitCmdBinary(["--git-dir", str(git_dir), "merge-base", "HEAD", theirs],
                             raise_on_error=False).stdout.strip())


def _list_changes(preview, git_dir, checkout):
    """Fill in what merging preview.theirs into HEAD does, and return the tree that it gives."""
    tree, conflicts, messages = files._merged_tree(git_dir, checkout, preview.theirs, "niche")
    said = {}
    for paths, kind, text in messages:
        for path in paths:
            said.setdefault(path, {})[kind] = text
    fields = iter(files._nul_fields(gitCmdBinary(
        ["--git-dir", str(git_dir), "diff-tree", "-r", "-z", "-M", "--name-status", "HEAD", tree])))
    for status in fields:
        path = next(fields)
        if status.startswith("R"):
            old, path = path, next(fields)
            if path in conflicts:
                preview.deleted.append(old)
            else:
                # Git says how alike the two are, and 100 means identical.
                (preview.renamed if status == "R100" else preview.rewritten).append((old, path))
        elif path in conflicts:
            continue
        elif status == "A":
            preview.added.append(path)
        elif status == "D":
            preview.deleted.append(path)
        elif "Auto-merging" in said.get(path, ()):
            preview.combined.append(path)
        else:
            preview.changed.append(path)
    ours = set(files._tree_paths(git_dir, "HEAD"))
    preview.clashes = [_clash(path, said.get(path, {}), path in ours) for path in conflicts]
    return tree


def _clash(path, said, is_ours):
    kinds = {kind for kind in said if kind.startswith("CONFLICT")}
    if kinds == {"CONFLICT (contents)"}:
        return Clash(path, "marked")
    if kinds == {"CONFLICT (contents)", "CONFLICT (binary)"}:
        return Clash(path, "binary")
    if kinds == {"CONFLICT (modify/delete)"}:
        return Clash(path, "they_deleted" if is_ours else "you_deleted")
    return Clash(path, "other", " ".join(said[kind] for kind in sorted(kinds)))
