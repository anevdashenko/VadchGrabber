from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import patch

from app.http_client import HttpClient


class _Response:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self._payload


class _TrackingOpener:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def open(self, request: object, *, timeout: int) -> _Response:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            time.sleep(0.02)
            return _Response(b"ok")
        finally:
            with self._lock:
                self.active -= 1


class HttpClientTests(unittest.TestCase):
    def test_shared_client_serializes_concurrent_requests(self) -> None:
        client = HttpClient(user_agent="test", timeout_sec=1)
        opener = _TrackingOpener()
        client._opener = opener
        barrier = threading.Barrier(4)

        def request() -> None:
            barrier.wait()
            client.request("https://example.test/file")

        threads = [threading.Thread(target=request) for _ in range(3)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()

        self.assertEqual(opener.max_active, 1)

    def test_one_delay_is_used_between_all_requests(self) -> None:
        client = HttpClient(
            user_agent="test",
            timeout_sec=1,
            request_delay_ms=123,
        )
        client._opener = _TrackingOpener()

        with patch("app.http_client.sleep_ms") as sleep:
            client.request("https://example.test/scan")
            client.request("https://example.test/media")

        sleep.assert_called_once_with(123)

    def test_live_delay_update_applies_to_next_request(self) -> None:
        client = HttpClient(user_agent="test", timeout_sec=1)
        client._opener = _TrackingOpener()
        client.request("https://example.test/first")
        client.set_request_delay_ms(456)

        with patch("app.http_client.sleep_ms") as sleep:
            client.request("https://example.test/second")

        sleep.assert_called_once_with(456)


if __name__ == "__main__":
    unittest.main()
