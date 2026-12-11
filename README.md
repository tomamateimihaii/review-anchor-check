# Review Anchor Check

Catch stale or off-diff inline comments before handing a coding agent’s review to GitHub. Give the CLI the same target and head commits as the pull request. It lists commentable ranges, checks the proposed coordinates, and can verify the exact lines the reviewer quoted.

## Install

Requires Python 3.11 or later and Git.

```sh
python -m pip install git+https://github.com/tomamateimihaii/review-anchor-check.git
```

## Try it

From a clone of this repository, run the [demo](examples/demo.py). It builds a temporary pull request, exports one valid draft comment, and catches a second comment at an off-diff line.

```sh
python examples/demo.py
```

## Check a pull request

From a checkout with the pull request commits, give the line map to the reviewer. Use the actual target branch and head. Repeat `--path` to limit the map to specific files.

```sh
review-anchor-check map --base origin/main --head HEAD --format json
```

Save the review as JSON. Copy `head` and optionally `merge_base` from the line map. This example proposes a comment ending at line 12.

```json
{
  "head": "0123456789abcdef0123456789abcdef01234567",
  "comments": [
    {
      "path": "src/example.py",
      "start_line": 11,
      "line": 12,
      "side": "RIGHT",
      "evidence": ["def format_total(value):", "    return str(value)"],
      "body": "Can you test an empty value here?"
    }
  ]
}
```

Run the check with the same refs.

```sh
review-anchor-check check review.json --base origin/main --head HEAD
review-anchor-check check review.json --base origin/main --head HEAD --format github
```

Use `--format json` for accepted comments and rejection reasons. `--format github` writes a review request body with the checked coordinates when every comment passes. The command operates on local Git objects and prints its results to standard output.

## Anchor rules

- The diff starts at the merge base of the target and head, as in GitHub's three-dot comparison. The map uses three lines of Git context.
- `RIGHT` is the default. It covers additions and visible context in the head file. `LEFT` covers deleted lines in the base file. For a renamed file, a `LEFT` comment can use the old path and the export uses the new path.
- `line` is one-based and is the last line of the comment. Omit `start_line` for a single line. Both ends of a range must be on the same side of one hunk, with every intervening line available.
- Optional `evidence` contains the selected lines in order, preserving indentation and excluding their line endings. The checks cover inline anchors on regular files with textual diffs.
- Exit code `0` means the map or check succeeded. Code `1` means a comment was rejected or the pinned revision changed. Code `2` means the request or Git input could not be read.

The map uses a local Git diff. GitHub may hide or render large patches differently. Review the exported content before publishing it. [GitHub’s diff comparison docs](https://docs.github.com/en/pull-requests/reference/branches#three-dot-and-two-dot-git-diff-comparisons) · [GitHub’s review comment coordinates](https://docs.github.com/en/rest/pulls/comments#create-a-review-comment-for-a-pull-request)

Review bots can get an API error when a proposed comment points outside the visible diff. The line map makes those coordinates available while the reviewer still has the PR context. [Reported GitHub API example](https://github.com/orgs/community/discussions/32859)

## Develop

```sh
python -m pip install .
python -m unittest discover -s tests -v
```
