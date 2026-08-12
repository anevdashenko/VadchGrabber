from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.grabbers.reddit import RedditGrabber


class RedditLinksTests(unittest.TestCase):
    def test_extracts_unique_links_from_comments_and_replies(self) -> None:
        reply = {
            "kind": "t1",
            "data": {
                "body": "[markdown](https://reply.example/path) javascript:alert(1)",
                "body_html": "",
                "replies": "",
            },
        }
        comment = {
            "kind": "t1",
            "data": {
                "body": "Bare https://bare.example/item.",
                "body_html": (
                    '<div class="md"><a href="https://html.example/?a=1&amp;b=2">'
                    "HTML link</a></div>"
                ),
                "replies": {"data": {"children": [reply]}},
            },
        }
        payload = [
            {"data": {"children": []}},
            {
                "data": {
                    "children": [
                        comment,
                        {"kind": "more", "data": {}},
                        comment,
                    ]
                }
            },
        ]

        self.assertEqual(
            RedditGrabber._extract_comment_links(payload),
            [
                "https://html.example/?a=1&b=2",
                "https://bare.example/item",
                "https://reply.example/path",
            ],
        )

    def test_filters_non_http_links(self) -> None:
        self.assertEqual(
            RedditGrabber._extract_links_from_text(
                body="ftp://files.example/a",
                body_html=(
                    '<a href="/r/test">relative</a>'
                    '<a href="javascript:alert(1)">script</a>'
                    '<a href="http://valid.example/a">valid</a>'
                ),
            ),
            ["http://valid.example/a"],
        )

    def test_append_unique_links_preserves_existing_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "reddit.com" / "2026-08-12" / "links.txt"

            first_added = RedditGrabber._append_unique_links(
                path,
                [
                    "https://one.example",
                    "https://two.example",
                    "https://one.example",
                ],
            )
            second_added = RedditGrabber._append_unique_links(
                path,
                ["https://two.example", "https://three.example"],
            )

            self.assertEqual(first_added, 2)
            self.assertEqual(second_added, 1)
            self.assertEqual(
                path.read_text(encoding="utf-8").splitlines(),
                [
                    "https://one.example",
                    "https://two.example",
                    "https://three.example",
                ],
            )

    def test_links_paths_follow_layout_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            nested = RedditGrabber._links_file_path(
                output_dir=output_dir,
                subreddit="python",
                folder="abc_title",
                path_mode="nested",
                scan_date="2026-08-12",
            )
            flat = RedditGrabber._links_file_path(
                output_dir=output_dir,
                subreddit="python",
                folder="abc_title",
                path_mode="flat_by_scan_date",
                scan_date="2026-08-12",
            )

            self.assertEqual(
                nested.relative_to(output_dir),
                Path("reddit.com/r/python/abc_title/links.txt"),
            )
            self.assertEqual(
                flat.relative_to(output_dir),
                Path("reddit.com/2026-08-12/links.txt"),
            )


if __name__ == "__main__":
    unittest.main()
