from dataclasses import dataclass
import json
from pathlib import Path
import re

from .diff import Diff, FileChange, ReviewError


_COMMIT = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})")
_COMMENT_FIELDS = {"path", "line", "side", "start_line", "evidence", "body"}


@dataclass(frozen=True)
class Rejection:
    number: int | None
    path: str | None
    reason: str


@dataclass(frozen=True)
class Review:
    head: str
    merge_base: str
    comments: tuple[dict[str, object], ...]
    rejected: tuple[Rejection, ...]


def load_review(path: Path) -> dict[str, object]:
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ReviewError(f"Invalid review JSON at line {error.lineno}, column {error.colno}.") from None
    except (UnicodeError, RecursionError):
        raise ReviewError("The review must be a UTF-8 JSON object.") from None
    except ValueError:
        raise ReviewError("The review includes an invalid JSON value.") from None
    if not isinstance(result, dict) or not isinstance(result.get("comments"), list):
        raise ReviewError("The review needs a JSON object with a comments array.")
    for key in ("head", "merge_base"):
        if key == "merge_base" and key not in result:
            continue
        value = result.get(key)
        if not isinstance(value, str) or not _COMMIT.fullmatch(value):
            raise ReviewError(f"The review needs a full commit ID for {key}.")
    return result


def line_number(raw: object, key: str) -> int:
    if type(raw) is not int or raw < 1:
        raise ReviewError(f"{key} must be a positive integer.")
    return raw


def check_comment(diff: Diff, comment: object) -> dict[str, object]:
    if not isinstance(comment, dict):
        raise ReviewError("Each comment must be an object.")
    if extra := comment.keys() - _COMMENT_FIELDS:
        raise ReviewError(f"Unknown comment field {min(extra)!r}.")
    path = comment.get("path")
    body = comment.get("body")
    if not isinstance(path, str) or not path:
        raise ReviewError("path must be a nonempty repository-relative filename.")
    if not isinstance(body, str) or not body.strip():
        raise ReviewError("body must be a nonempty string.")
    side = comment.get("side", "RIGHT")
    if side not in ("LEFT", "RIGHT"):
        raise ReviewError("side must be LEFT or RIGHT.")
    end = line_number(comment.get("line"), "line")
    start = line_number(comment.get("start_line", end), "start_line")
    if start > end:
        raise ReviewError("start_line must be at or before line.")
    file = diff.find(path, side)
    if file is None:
        raise ReviewError("The path is outside the pull request diff on this side.")
    patch = diff.patch(file)
    if patch.reason:
        raise ReviewError(patch.reason)
    for hunk in patch.hunks:
        available = hunk.lines(side)
        if start not in available or end not in available:
            continue
        if all(number in available for number in range(start, end + 1)):
            break
    else:
        raise ReviewError(f"Lines {start}-{end} are outside one contiguous {side} hunk.")

    if "evidence" in comment:
        evidence = comment["evidence"]
        if not isinstance(evidence, list) or not all(isinstance(item, str) for item in evidence):
            raise ReviewError("evidence must be an array of quoted lines.")
        expected = [available[number] for number in range(start, end + 1)]
        if evidence != expected:
            raise ReviewError("The quoted evidence differs from the selected diff lines.")

    result: dict[str, object] = {"path": file.path, "line": end, "side": side, "body": body}
    if start < end:
        result.update(start_line=start, start_side=side)
    return result


def check(diff: Diff, raw: dict[str, object]) -> Review:
    for key, expected in (("head", diff.head), ("merge_base", diff.base)):
        if key in raw and raw[key].lower() != expected:
            rejection = Rejection(None, None, f"The review's {key} has changed. Regenerate the line map.")
            return Review(diff.head, diff.base, (), (rejection,))
    comments = []
    rejected = []
    for index, comment in enumerate(raw["comments"], start=1):
        try:
            comments.append(check_comment(diff, comment))
        except ReviewError as error:
            path = comment.get("path") if isinstance(comment, dict) else None
            rejected.append(Rejection(index, path if isinstance(path, str) else None, str(error)))
    return Review(diff.head, diff.base, tuple(comments), tuple(rejected))


def contiguous(numbers) -> list[list[int]]:
    ranges: list[list[int]] = []
    for number in sorted(numbers):
        if ranges and ranges[-1][1] == number - 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return ranges


def file_map(diff: Diff, file: FileChange) -> dict[str, object]:
    patch = diff.patch(file)
    return {
        "path": file.path,
        "old_path": file.old_path,
        "status": file.status,
        "unavailable": patch.reason,
        "hunks": [
            {"left": contiguous(hunk.left), "right": contiguous(hunk.right), "added": contiguous(hunk.added)}
            for hunk in patch.hunks
        ],
    }


def map_diff(diff: Diff, only: list[str]) -> dict[str, object]:
    if not only:
        files = diff.files
    else:
        files = {}
        for path in only:
            file = diff.find(path, "LEFT")
            if file is None:
                raise ReviewError(f"{path!r} is outside the pull request diff.")
            files[file.path] = file
    return {
        "head": diff.head,
        "merge_base": diff.base,
        "files": [file_map(diff, files[path]) for path in sorted(files)],
    }
