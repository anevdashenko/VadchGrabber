from __future__ import annotations

import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.download_manager import DownloadItem, DownloadManager


class _FakeHttp:
    def __init__(self, outcomes: list[bytes | BaseException], *, delay_ms: int = 123) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[str] = []
        self.request_delay_ms = delay_ms

    def request(self, url: str, **kwargs: object) -> bytes:
        self.calls.append(url)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _FakeStore:
    def __init__(self) -> None:
        self.downloads: dict[str, dict] = {}

    def get_download(self, key: str) -> dict | None:
        return self.downloads.get(key)

    def upsert_download(self, key: str, record: dict) -> None:
        self.downloads[key] = dict(record)


class _FakeJobs:
    def __init__(self) -> None:
        self.fields: dict[str, int] = {}
        self.finish_calls = 0

    def bump(self, job_id: str, **deltas: int) -> dict[str, int]:
        for key, value in deltas.items():
            self.fields[key] = self.fields.get(key, 0) + value
        return self.fields

    def try_finish_if_idle(self, job_id: str) -> None:
        self.finish_calls += 1


def _http_error(code: int) -> HTTPError:
    return HTTPError(
        "https://example.test/file.jpg",
        code,
        "error",
        hdrs=None,
        fp=BytesIO(b""),
    )


def _item() -> DownloadItem:
    return DownloadItem(
        id="id1",
        entry_point_id="ep1",
        job_id="job1",
        source_url="https://example.test/file.jpg",
        dest_path="site/file.jpg",
        site="example.test",
        thread_key="t1",
        filename="file.jpg",
        key="sha1:abc",
    )


class DownloadManagerRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.output_dir = Path(self._tmp.name)
        self.store = _FakeStore()
        self.jobs = _FakeJobs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _manager(self, http: _FakeHttp) -> DownloadManager:
        return DownloadManager(
            store=self.store,  # type: ignore[arg-type]
            jobs=self.jobs,  # type: ignore[arg-type]
            output_dir=self.output_dir,
            http_client=http,  # type: ignore[arg-type]
            max_attempts=3,
        )

    def test_retries_network_error_then_succeeds(self) -> None:
        http = _FakeHttp([URLError("timeout"), b"ok-bytes"])
        manager = self._manager(http)

        with patch("app.download_manager.sleep_ms") as sleep:
            manager._download_one(_item())

        sleep.assert_called_once_with(123)
        self.assertEqual(len(http.calls), 2)
        record = self.store.downloads["sha1:abc"]
        self.assertEqual(record["status"], "done")
        self.assertEqual(record["bytes"], 8)
        self.assertEqual(self.jobs.fields.get("downloaded"), 1)
        self.assertNotIn("failed", self.jobs.fields)
        self.assertTrue((self.output_dir / "site" / "file.jpg").is_file())

    def test_exhausts_retries_and_marks_failed_once(self) -> None:
        http = _FakeHttp([URLError("boom"), URLError("boom"), URLError("boom")])
        manager = self._manager(http)

        with patch("app.download_manager.sleep_ms") as sleep:
            manager._download_one(_item())

        self.assertEqual(len(http.calls), 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_any_call(123)
        sleep.assert_any_call(246)
        record = self.store.downloads["sha1:abc"]
        self.assertEqual(record["status"], "failed")
        self.assertEqual(self.jobs.fields.get("failed"), 1)
        self.assertEqual(self.jobs.fields.get("downloaded"), None)
        self.assertFalse((self.output_dir / "site" / "file.jpg").exists())

    def test_http_404_fails_without_retry(self) -> None:
        http = _FakeHttp([_http_error(404)])
        manager = self._manager(http)

        with patch("app.download_manager.sleep_ms") as sleep:
            manager._download_one(_item())

        sleep.assert_not_called()
        self.assertEqual(len(http.calls), 1)
        self.assertEqual(self.store.downloads["sha1:abc"]["status"], "failed")
        self.assertEqual(self.jobs.fields.get("failed"), 1)

    def test_http_503_is_retried_then_succeeds(self) -> None:
        http = _FakeHttp([_http_error(503), b"payload"])
        manager = self._manager(http)

        with patch("app.download_manager.sleep_ms") as sleep:
            manager._download_one(_item())

        sleep.assert_called_once_with(123)
        self.assertEqual(len(http.calls), 2)
        self.assertEqual(self.store.downloads["sha1:abc"]["status"], "done")
        self.assertEqual(self.jobs.fields.get("downloaded"), 1)
        self.assertNotIn("failed", self.jobs.fields)


if __name__ == "__main__":
    unittest.main()
