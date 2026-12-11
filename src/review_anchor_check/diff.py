from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import subprocess


_REPO_ENV = {
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_DIR", "GIT_INDEX_FILE",
    "GIT_NAMESPACE", "GIT_OBJECT_DIRECTORY", "GIT_QUARANTINE_PATH", "GIT_WORK_TREE",
}
_DIFF_OPTIONS = ("--no-color", "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")
_REGULAR_MODES = {"000000", "100644", "100755"}
_HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: |$)")


class ReviewError(ValueError):
    """The review inputs or Git diff could not be read."""


def decode(value: bytes) -> str:
    return value.decode("utf-8", errors="surrogateescape")


def git(directory: Path, *args: str) -> bytes:
    environment = {key: value for key, value in os.environ.items() if key not in _REPO_ENV}
    environment["GIT_NO_LAZY_FETCH"] = "1"
    result = subprocess.run(
        [
            "git", "--no-pager", "--no-optional-locks", "--literal-pathspecs",
            "-c", "diff.suppressBlankEmpty=false", "-C", str(directory), *args,
        ],
        env=environment,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ReviewError(detail or f"Git exited with code {result.returncode}.")
    return result.stdout


@dataclass(frozen=True)
class FileChange:
    path: str
    old_path: str
    status: str
    old_mode: str
    new_mode: str


def changed_files(raw: bytes) -> dict[str, FileChange]:
    tokens = iter(raw.removesuffix(b"\0").split(b"\0")) if raw else iter(())
    files = {}
    try:
        for header in tokens:
            old_mode, new_mode, _, _, status = header.decode("ascii").removeprefix(":").split()
            old_path = decode(next(tokens))
            path = decode(next(tokens)) if status.startswith(("R", "C")) else old_path
            files[path] = FileChange(path, old_path, status, old_mode, new_mode)
    except (StopIteration, UnicodeError, ValueError):
        raise ReviewError("Git returned an unrecognized changed-file record.") from None
    return files


@dataclass
class Hunk:
    left: dict[int, str] = field(default_factory=dict)
    right: dict[int, str] = field(default_factory=dict)
    added: set[int] = field(default_factory=set)

    def lines(self, side: str) -> dict[int, str]:
        return self.left if side == "LEFT" else self.right


def read_hunks(patch: bytes) -> tuple[Hunk, ...]:
    hunks = []
    rows = iter(patch.split(b"\n"))
    for row in rows:
        header = _HUNK.match(row)
        if not header:
            continue
        old_number, old_count, new_number, new_count = header.groups()
        left, right = int(old_number), int(new_number)
        old_remaining, new_remaining = int(old_count or 1), int(new_count or 1)
        hunk = Hunk()
        while old_remaining or new_remaining:
            body = next(rows, b"")
            marker = body[:1]
            if marker == b"\\":
                continue
            if marker not in (b" ", b"-", b"+"):
                raise ReviewError("Git returned an incomplete diff hunk.")
            content = decode(body[1:].removesuffix(b"\r"))
            if marker != b"+":
                if old_remaining == 0:
                    raise ReviewError("Git returned an invalid left-side line count.")
                if marker == b"-":
                    hunk.left[left] = content
                old_remaining -= 1
                left += 1
            if marker != b"-":
                if new_remaining == 0:
                    raise ReviewError("Git returned an invalid right-side line count.")
                hunk.right[right] = content
                if marker == b"+":
                    hunk.added.add(right)
                new_remaining -= 1
                right += 1
        hunks.append(hunk)
    return tuple(hunks)


@dataclass(frozen=True)
class FilePatch:
    hunks: tuple[Hunk, ...]
    reason: str | None = None


class Diff:
    def __init__(self, directory: Path, base: str, head: str):
        root = git(directory, "rev-parse", "--show-toplevel").rstrip(b"\r\n")
        self.root = Path(decode(root))
        target = self.resolve(base)
        self.head = self.resolve(head)
        self.base = git(self.root, "merge-base", target, self.head).decode("ascii").strip()
        self.files = changed_files(git(
            self.root, "diff", *_DIFF_OPTIONS, "--raw", "-z", "--find-renames=50%",
            self.base, self.head, "--",
        ))
        self.patches: dict[str, FilePatch] = {}

    def resolve(self, ref: str) -> str:
        return git(self.root, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode("ascii").strip()

    def find(self, path: str, side: str) -> FileChange | None:
        if path in self.files:
            return self.files[path]
        if side == "LEFT":
            matches = [change for change in self.files.values() if change.old_path == path]
            if len(matches) == 1:
                return matches[0]
        return None

    def patch(self, file: FileChange) -> FilePatch:
        if file.path not in self.patches:
            self.patches[file.path] = self.read_patch(file)
        return self.patches[file.path]

    def read_patch(self, file: FileChange) -> FilePatch:
        if {file.old_mode, file.new_mode} - _REGULAR_MODES:
            return FilePatch((), "Inline anchors require a regular file.")
        paths = tuple(dict.fromkeys((file.old_path, file.path)))
        renames = "--find-renames=50%" if len(paths) == 2 else "--no-renames"
        patch = git(
            self.root, "diff", *_DIFF_OPTIONS, renames, "--unified=3", "--inter-hunk-context=0",
            "--diff-algorithm=myers", "--output-indicator-new=+", "--output-indicator-old=-",
            "--output-indicator-context= ", self.base, self.head, "--", *paths,
        )
        if sum(row.startswith(b"diff --git ") for row in patch.split(b"\n")) > 1:
            return FilePatch((), "This path resolved to more than one file patch.")
        hunks = read_hunks(patch)
        return FilePatch(hunks, None if hunks else "The file has no textual diff hunk.")
