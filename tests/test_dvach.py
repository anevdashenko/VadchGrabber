from __future__ import annotations

import unittest
from unittest.mock import patch

from app.grabbers.dvach import DvachGrabber
from app.http_client import HttpClient


class _FakeHttpClient(HttpClient):
    def __init__(self, responses: dict[str, dict]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get_json(self, url: str, *, headers: dict[str, str] | None = None) -> dict:
        self.calls.append(url)
        response = self.responses.get(url)
        if response is None:
            raise AssertionError(f"Unexpected URL: {url}")
        return response


class _FakeDownloadManager:
    def __init__(self) -> None:
        self.items = []

    def enqueue(self, item) -> bool:
        self.items.append(item)
        return True


class _FakeJobs:
    def __init__(self) -> None:
        self.fields: dict[str, int] = {}
        self.messages: list[str] = []

    def update(self, job_id: str, **fields):
        if "message" in fields:
            self.messages.append(str(fields["message"]))
        return fields

    def bump(self, job_id: str, **deltas: int):
        for key, value in deltas.items():
            self.fields[key] = self.fields.get(key, 0) + value
        return self.fields


def _thread_payload(posts: list[dict]) -> dict:
    return {"threads": [{"posts": posts}]}


def _media_post(num: int, timestamp: int, filename: str) -> dict:
    return {
        "num": num,
        "timestamp": timestamp,
        "subject": "Thread title",
        "comment": "hello",
        "files": [
            {
                "path": f"/b/src/{filename}",
                "name": filename,
                "md5": f"md5-{num}",
            }
        ],
    }


class DvachGrabberTests(unittest.TestCase):
    def test_catalog_scan_enqueues_only_posts_within_lookback(self) -> None:
        grabber = DvachGrabber()
        http = _FakeHttpClient(
            {
                "https://2ch.org/b/catalog.json": {
                    "threads": [
                        {"num": 100, "lasthit": 1_999_000, "timestamp": 1_800_000},
                        {"num": 90, "lasthit": 1_900_000, "timestamp": 1_800_000},
                    ]
                },
                "https://2ch.org/b/res/100.json": _thread_payload(
                    [
                        _media_post(100, 1_800_000, "old.jpg"),
                        _media_post(101, 1_999_000, "new.jpg"),
                    ]
                ),
            }
        )
        downloads = _FakeDownloadManager()
        jobs = _FakeJobs()

        with patch("app.grabbers.dvach.time.time", return_value=2_000_000):
            grabber.scan(
                entry_point={
                    "id": "entry-1",
                    "url": "https://2ch.org/b/",
                    "lookback_hours": 1,
                    "path_mode": "nested",
                },
                job_id="job-1",
                download_manager=downloads,
                jobs=jobs,
                config={
                    "http_client": http,
                    "media_extensions": [".jpg", ".png", ".webp"],
                    "scan_date": "2026-08-22",
                },
            )

        self.assertEqual(http.calls.count("https://2ch.org/b/res/100.json"), 1)
        self.assertNotIn("https://2ch.org/b/res/90.json", http.calls)
        self.assertEqual(len(downloads.items), 1)
        self.assertEqual(jobs.fields["found"], 1)
        self.assertEqual(downloads.items[0].source_url, "https://2ch.org/b/src/new.jpg")
        self.assertEqual(downloads.items[0].meta["post_num"], 101)

    def test_thread_url_scan_filters_posts_by_cutoff(self) -> None:
        grabber = DvachGrabber()
        http = _FakeHttpClient(
            {
                "https://2ch.org/b/res/200.json": _thread_payload(
                    [
                        _media_post(200, 1_800_000, "op.webp"),
                        _media_post(201, 1_999_500, "reply.png"),
                        {"num": 202, "timestamp": 0, "files": [{"path": "/b/src/zero.jpg", "name": "zero.jpg"}]},
                    ]
                ),
            }
        )
        downloads = _FakeDownloadManager()
        jobs = _FakeJobs()

        with patch("app.grabbers.dvach.time.time", return_value=2_000_000):
            grabber.scan(
                entry_point={
                    "id": "entry-2",
                    "url": "https://2ch.org/b/res/200.html",
                    "lookback_hours": 1,
                    "path_mode": "nested",
                },
                job_id="job-2",
                download_manager=downloads,
                jobs=jobs,
                config={
                    "http_client": http,
                    "media_extensions": [".jpg", ".png", ".webp"],
                    "scan_date": "2026-08-22",
                },
            )

        self.assertNotIn("https://2ch.org/b/catalog.json", http.calls)
        self.assertEqual(len(downloads.items), 1)
        self.assertEqual(downloads.items[0].filename, "reply.png")
        self.assertEqual(downloads.items[0].meta["post_num"], 201)


if __name__ == "__main__":
    unittest.main()
