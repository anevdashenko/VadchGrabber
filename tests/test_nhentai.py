from __future__ import annotations

import unittest
from unittest.mock import patch

from app.grabbers.nhentai import NhentaiGrabber
from app.grabbers.registry import GrabberRegistry
from app.http_client import HttpClient
from app.models import normalize_entry_url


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


class NhentaiGrabberTests(unittest.TestCase):
    def test_normalizes_tag_url_and_registry_resolves_it(self) -> None:
        url = normalize_entry_url("https://www.nhentai.net/tag/GROUP")
        self.assertEqual(url, "https://nhentai.net/tag/group/")
        self.assertIsInstance(GrabberRegistry().resolve(url), NhentaiGrabber)

    def test_rejects_unsupported_paths(self) -> None:
        grabber = NhentaiGrabber()
        with self.assertRaisesRegex(ValueError, "Unsupported nhentai URL path"):
            grabber._parse_tag("https://nhentai.net/g/123/")
        with self.assertRaisesRegex(ValueError, "Unsupported nhentai host"):
            grabber._parse_tag("https://example.com/tag/group/")
        with self.assertRaisesRegex(ValueError, "nhentai URL must be a tag"):
            normalize_entry_url("https://nhentai.net/search/?q=group")

    def test_builds_listing_and_page_urls_for_supported_api_shapes(self) -> None:
        listing_url = NhentaiGrabber._listing_url(1652, page=2)
        self.assertIn("/api/v2/galleries/tagged?", listing_url)
        self.assertIn("tag_id=1652", listing_url)
        self.assertIn("sort=date", listing_url)
        self.assertIn("page=2", listing_url)

        self.assertEqual(
            NhentaiGrabber._page_url(
                {"path": "/galleries/42/1.webp"},
                media_id="42",
                page_number=1,
                image_server="https://i2.nhentai.net",
            ),
            "https://i2.nhentai.net/galleries/42/1.webp",
        )
        self.assertEqual(
            NhentaiGrabber._page_url(
                {"t": "p"},
                media_id="42",
                page_number=2,
                image_server="https://i.nhentai.net",
            ),
            "https://i.nhentai.net/galleries/42/2.png",
        )
        self.assertEqual(
            NhentaiGrabber._page_url(
                {"url": "http://127.0.0.1/private.jpg"},
                media_id="42",
                page_number=3,
                image_server="https://i.nhentai.net",
            ),
            "",
        )
        self.assertEqual(NhentaiGrabber._page_extension({"type": "avif"}), ".avif")

    def test_extracts_titles_dates_and_wrapped_payloads(self) -> None:
        self.assertEqual(
            NhentaiGrabber._gallery_title(
                {"title": {"pretty": "Pretty", "english": "English"}}
            ),
            "Pretty",
        )
        self.assertEqual(
            NhentaiGrabber._gallery_title({"english_title": "English"}),
            "English",
        )
        self.assertEqual(
            NhentaiGrabber._gallery_payload({"result": {"id": 7}}),
            {"id": 7},
        )
        self.assertEqual(
            NhentaiGrabber._upload_timestamp({"upload_date": "2026-08-19T10:00:00Z"}),
            1787133600,
        )

    def test_scan_uses_lookback_deduplicates_and_enqueues_all_pages(self) -> None:
        grabber = NhentaiGrabber()
        listing_url = grabber._listing_url(1652, page=1)
        detail_url = "https://nhentai.net/api/v2/galleries/101"
        http = _FakeHttpClient(
            {
                "https://nhentai.net/api/v2/config": {
                    "image_servers": ["i2.nhentai.net"]
                },
                "https://nhentai.net/api/v2/tags/tag/group": {
                    "id": 1652,
                    "type": "tag",
                    "slug": "group",
                },
                listing_url: {
                    "result": [
                        {"id": 101, "upload_date": 1_999_000},
                        {"id": 101, "upload_date": 1_999_000},
                        {"id": 99, "upload_date": 1_900_000},
                    ],
                    "num_pages": 5,
                },
                detail_url: {
                    "id": 101,
                    "media_id": "555",
                    "title": {"pretty": 'A / Gallery: "Title"'},
                    "upload_date": 1_999_000,
                    "pages": [
                        {"path": "1.jpg"},
                        {"path": "2.webp"},
                    ],
                },
            }
        )
        downloads = _FakeDownloadManager()
        jobs = _FakeJobs()

        with patch("app.grabbers.nhentai.time.time", return_value=2_000_000):
            grabber.scan(
                entry_point={
                    "id": "entry-1",
                    "url": "https://nhentai.net/tag/group/",
                    "lookback_hours": 1,
                    "path_mode": "nested",
                },
                job_id="job-1",
                download_manager=downloads,
                jobs=jobs,
                config={
                    "http_client": http,
                    "media_extensions": [".jpg", ".png", ".webp"],
                    "scan_date": "2026-08-19",
                },
            )

        self.assertEqual(http.calls.count(detail_url), 1)
        self.assertNotIn("https://nhentai.net/api/v2/galleries/99", http.calls)
        self.assertEqual(len(downloads.items), 2)
        self.assertEqual(jobs.fields["found"], 2)
        self.assertEqual(
            downloads.items[0].dest_path,
            "nhentai.net/tag/group/101_A___Gallery___Title/content/001.jpg",
        )
        self.assertEqual(
            downloads.items[1].source_url,
            "https://i2.nhentai.net/galleries/555/2.webp",
        )

    def test_flat_mode_keeps_gallery_id_in_filenames(self) -> None:
        grabber = NhentaiGrabber()
        downloads = _FakeDownloadManager()
        jobs = _FakeJobs()

        grabber._enqueue_gallery(
            gallery={
                "id": 7,
                "title": {"english": "Same title"},
                "media_id": "70",
                "images": {"pages": [{"t": "j"}]},
            },
            gallery_id=7,
            slug="group",
            entry_point={"id": "entry-1"},
            job_id="job-1",
            download_manager=downloads,
            jobs=jobs,
            extensions=[".jpg"],
            path_mode="flat_by_scan_date",
            scan_date="2026-08-19",
            image_server="https://i.nhentai.net",
            log=type("_Log", (), {"info": lambda self, message: None})(),
        )

        self.assertEqual(
            downloads.items[0].dest_path,
            "nhentai.net/2026-08-19/7_001.jpg",
        )


if __name__ == "__main__":
    unittest.main()
