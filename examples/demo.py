"""Map a synthetic pull request and check an inline review before handing it off."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git", "-C", str(root), "-c", "user.name=Demo",
            "-c", "user.email=demo@example.invalid", "-c", "commit.gpgsign=false", *args,
        ],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout.strip()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="review-anchor-demo-") as directory:
        root = Path(directory)
        git(root, "init", "--initial-branch=main")
        git(root, "config", "core.autocrlf", "false")
        example = root / "example.txt"
        example.write_bytes(b"Title\nOld default\nDetails\n")
        git(root, "add", "example.txt")
        git(root, "commit", "-m", "Create sample file")
        git(root, "switch", "-c", "change")
        example.write_bytes(b"Title\nNew default\nDetails\n")
        git(root, "add", "example.txt")
        git(root, "commit", "-m", "Update the default")
        head = git(root, "rev-parse", "HEAD")

        executable = [sys.executable, "-m", "review_anchor_check"]
        refs = ["--repo", str(root), "--base", "main"]
        subprocess.run([*executable, "map", *refs], check=True)
        review_file = root / "review.json"
        review = {"head": head, "comments": [{
            "path": "example.txt",
            "line": 2,
            "evidence": ["New default"],
            "body": "Can you document the behavior of this default?",
        }]}
        review_file.write_text(json.dumps(review), encoding="utf-8")
        subprocess.run([*executable, "check", str(review_file), *refs, "--format", "github"], check=True)

        review["comments"][0]["line"] = 20
        review_file.write_text(json.dumps(review), encoding="utf-8")
        rejected = subprocess.run([*executable, "check", str(review_file), *refs], check=False)
        if rejected.returncode != 1:
            raise SystemExit("Expected the off-diff comment to be rejected.")


if __name__ == "__main__":
    main()
