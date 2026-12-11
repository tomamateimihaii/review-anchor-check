import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


_PATH = "src/change sample.txt"
_LINES = [f"line {number}" for number in range(1, 41)]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="review anchors ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.environment = os.environ.copy()
        self.environment.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "--initial-branch=main")
        self.git("config", "core.autocrlf", "false")
        self.write(_PATH, "\n".join(_LINES) + "\n")
        self.write("before.bin", b"\x00base\xff")
        self.write("deleted.txt", "old-only content")
        self.commit("Create base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-c", "change")

    def git(self, *args):
        result = subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=Test",
             "-c", "user.email=test@example.invalid", *args],
            env=self.environment,
            capture_output=True,
            check=True,
        )
        return result.stdout.decode("utf-8").strip()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def commit(self, title="Update sample"):
        self.git("add", "-A")
        self.git("commit", "-m", title)
        return self.git("rev-parse", "HEAD")

    def update_lines(self, changes, path=_PATH):
        lines = list(_LINES)
        for line, text in changes.items():
            lines[line - 1] = text
        self.write(path, "\n".join(lines) + "\n")
        return self.commit()

    def run_check(self, *arguments, head="HEAD"):
        return subprocess.run(
            [sys.executable, "-m", "review_anchor_check", *arguments,
             "--base", "main", "--head", head, "--repo", str(self.root)],
            env=self.environment,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )

    def review(self, comments, *, head=None, merge_base=None, output="json"):
        request = {"head": head or self.git("rev-parse", "HEAD"), "comments": comments}
        if merge_base is not None:
            request["merge_base"] = merge_base
        path = self.root / "proposed.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        return self.run_check("check", str(path), "--format", output)

    def test_map_returns_diff_side_and_changed_ranges(self):
        head = self.update_lines({5: "different"})
        result = self.run_check("map", "--path", _PATH, "--format", "json")
        self.assertEqual(result.returncode, 0, result.stderr)
        mapped = json.loads(result.stdout)
        self.assertEqual(mapped["head"], head)
        self.assertEqual(mapped["merge_base"], self.base)
        self.assertEqual(mapped["files"][0]["hunks"], [{"left": [[5, 5]], "right": [[2, 8]], "added": [[5, 5]]}])

    def test_valid_multiline_comment_exports_with_pinned_head_and_no_evidence(self):
        head = self.update_lines({5: "new one", 6: "new two"})
        result = self.review([{
            "path": _PATH, "start_line": 5, "line": 6,
            "body": "Describe these lines.", "evidence": ["new one", "new two"],
        }], merge_base=self.base, output="github")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "commit_id": head, "event": "COMMENT", "comments": [{
                "path": _PATH, "line": 6, "side": "RIGHT", "body": "Describe these lines.",
                "start_line": 5, "start_side": "RIGHT",
            }],
        })

    def test_context_is_available_on_right_and_rejected_on_left(self):
        self.update_lines({5: "different"})
        context = {"path": _PATH, "line": 4, "body": "Review this context.", "evidence": ["line 4"]}
        result = self.review([context, {**context, "side": "LEFT"}])
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["comments"][0]["side"], "RIGHT")
        self.assertEqual(report["rejected"][0]["number"], 2)

    def test_range_spanning_two_hunks_is_rejected(self):
        self.update_lines({5: "different", 32: "another change"})
        result = self.review([{"path": _PATH, "start_line": 5, "line": 32, "body": "Review both."}])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("one contiguous RIGHT hunk", result.stdout)

    def test_evidence_mismatch_blocks_payload(self):
        self.update_lines({5: "different"})
        result = self.review([
            {"path": _PATH, "line": 5, "body": "Valid."},
            {"path": _PATH, "line": 5, "body": "Moved text.", "evidence": ["line 5"]},
        ], output="github")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("quoted evidence differs", result.stderr)

    def test_stale_head_and_merge_base_block_review(self):
        self.update_lines({5: "different"})
        comment = {"path": _PATH, "line": 5, "body": "Review."}
        for pin in ({"head": self.base}, {"merge_base": "0" * 40}):
            with self.subTest(pin=pin):
                result = self.review([comment], output="github", **pin)
                self.assertEqual(result.returncode, 1)
                self.assertIn("has changed", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_rename_left_anchor_exports_the_new_path(self):
        renamed = "src/renamed sample.txt"
        self.git("mv", _PATH, renamed)
        self.update_lines({5: "different"}, path=renamed)
        result = self.review([{
            "path": _PATH, "line": 5, "side": "LEFT", "body": "Why remove this?", "evidence": ["line 5"],
        }], output="github")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["comments"][0]["path"], renamed)

    def test_added_deleted_and_binary_files(self):
        self.write("added.txt", "new-only content")
        self.write("before.bin", b"\x00edited\xff")
        (self.root / "deleted.txt").unlink()
        self.commit()
        result = self.review([
            {"path": "added.txt", "line": 1, "body": "New file.", "evidence": ["new-only content"]},
            {"path": "deleted.txt", "line": 1, "side": "LEFT", "body": "Old file.", "evidence": ["old-only content"]},
            {"path": "before.bin", "line": 1, "body": "Binary file."},
        ])
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual([item["path"] for item in report["comments"]], ["added.txt", "deleted.txt"])
        self.assertIn("no textual diff hunk", report["rejected"][0]["reason"])

    def test_diverged_target_uses_merge_base_and_ignores_worktree(self):
        head = self.update_lines({5: "different"})
        self.git("switch", "main")
        self.write("target-only.txt", "target branch only\n")
        self.commit("Advance target")
        self.write(_PATH, "uncommitted edit\n")
        result = self.run_check("map", "--format", "json", head=head)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["merge_base"], self.base)
        self.assertEqual([item["path"] for item in report["files"]], [_PATH])

    def test_invalid_comment_fields_are_reported_by_number(self):
        self.update_lines({5: "different"})
        result = self.review([
            {"path": _PATH, "line": True, "body": "Boolean line."},
            {"path": _PATH, "line": 5, "body": "Typo.", "startLine": 4},
        ])
        self.assertEqual(result.returncode, 1)
        problems = json.loads(result.stdout)["rejected"]
        self.assertEqual([entry["number"] for entry in problems], [1, 2])
        self.assertIn("positive integer", problems[0]["reason"])
        self.assertIn("Unknown comment field", problems[1]["reason"])
