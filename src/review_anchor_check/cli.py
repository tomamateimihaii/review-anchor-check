import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .diff import Diff, ReviewError
from .review import Review, check, load_review, map_diff


def printable(value: str) -> str:
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in value)


def format_ranges(items: list[list[int]]) -> str:
    return ", ".join(str(start) if start == end else f"{start}-{end}" for start, end in items) or "none"


def map_text(record: dict[str, object]) -> str:
    lines = [f"Head {record['head']}", f"Merge base {record['merge_base']}"]
    if not record["files"]:
        lines += ["", "The pull request diff has no changed files."]
    for file in record["files"]:
        path = printable(file["path"])
        if file["old_path"] != file["path"]:
            path = f"{printable(file['old_path'])} -> {path}"
        lines += ["", f"{file['status']} {path}"]
        if file["unavailable"]:
            lines.append(f"  {file['unavailable']}")
        for index, hunk in enumerate(file["hunks"], start=1):
            left = format_ranges(hunk["left"])
            right = format_ranges(hunk["right"])
            added = format_ranges(hunk["added"])
            lines.append(f"  Hunk {index}  LEFT {left}  RIGHT {right}  Added {added}")
    return "\n".join(lines)


def check_text(review: Review) -> str:
    lines = [f"Head {review.head}", f"{len(review.comments)} valid, {len(review.rejected)} rejected"]
    for item in review.rejected:
        prefix = f"Comment {item.number}" if item.number else "Review"
        if item.path:
            prefix += f" ({printable(item.path)})"
        lines.append(f"- {prefix} - {printable(item.reason)}")
    return "\n".join(lines)


def write(output: str, *, error: bool = False) -> None:
    stream = sys.stderr if error else sys.stdout
    stream.buffer.write(output.encode("utf-8") + b"\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="review-anchor-check",
        description="Validate proposed review comments against a local pull request diff.",
    )
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--repo", type=Path, default=Path.cwd(), help="a directory in the checkout")
    shared.add_argument("--base", required=True, help="pull request target branch or commit")
    shared.add_argument("--head", default="HEAD", help="pull request head (default HEAD)")
    commands = parser.add_subparsers(dest="command", required=True)
    mapping = commands.add_parser("map", parents=[shared], help="list valid anchor ranges")
    mapping.add_argument("--path", action="append", default=[], help="map only this file, repeatable")
    mapping.add_argument("--format", choices=("text", "json"), default="text")
    checking = commands.add_parser("check", parents=[shared], help="verify a proposed review JSON file")
    checking.add_argument("review", type=Path)
    checking.add_argument("--format", choices=("text", "json", "github"), default="text")
    args = parser.parse_args(argv)
    try:
        diff = Diff(args.repo.resolve(strict=True), args.base, args.head)
        if args.command == "map":
            record = map_diff(diff, args.path)
            write(json.dumps(record, indent=2) if args.format == "json" else map_text(record))
            return 0
        report = check(diff, load_review(args.review))
        if args.format == "github":
            if report.rejected:
                write(check_text(report), error=True)
                return 1
            write(json.dumps({"commit_id": report.head, "event": "COMMENT", "comments": report.comments}, indent=2))
        elif args.format == "json":
            write(json.dumps(asdict(report), indent=2))
        else:
            write(check_text(report))
        return int(bool(report.rejected))
    except (ReviewError, OSError) as error:
        write(f"review-anchor-check - {printable(str(error))}", error=True)
        return 2
