"""HTTP helpers with optional user-provided cookies."""

from __future__ import annotations

import json
import threading
from http.cookiejar import Cookie, CookieJar, MozillaCookieJar
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import HTTPCookieProcessor, Request, build_opener

from app.delay import sleep_ms


class HttpClient:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout_sec: int,
        request_delay_ms: int = 0,
        cookie_jar: CookieJar | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_sec = timeout_sec
        self._request_delay_ms = max(0, int(request_delay_ms))
        self.cookie_jar = cookie_jar or CookieJar()
        self._opener = build_opener(HTTPCookieProcessor(self.cookie_jar))
        self._request_lock = threading.Lock()
        self._has_requested = False

    def request(
        self,
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> bytes:
        # The opener and cookie jar are shared by grabbers and the download
        # queue. Keep the complete HTTP operation behind one lock so requests
        # cannot overlap and trigger remote rate limits.
        with self._request_lock:
            if self._has_requested:
                sleep_ms(self._request_delay_ms)
            self._has_requested = True

            merged = {"User-Agent": self.user_agent}
            if headers:
                merged.update(headers)
            request = Request(url, headers=merged, method=method)
            with self._opener.open(request, timeout=self.timeout_sec) as response:
                return response.read()

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        raw = self.request(url, headers=headers).decode("utf-8", errors="replace")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object")
        return data

    @property
    def request_delay_ms(self) -> int:
        with self._request_lock:
            return self._request_delay_ms

    def set_user_agent(self, user_agent: str) -> None:
        with self._request_lock:
            self.user_agent = str(user_agent)

    def set_request_delay_ms(self, delay_ms: int) -> None:
        with self._request_lock:
            self._request_delay_ms = max(0, int(delay_ms))


def load_cookie_jar(path: Path | str | None) -> CookieJar:
    if path is None:
        return CookieJar()

    cookie_path = Path(path)
    if not str(path).strip() or not cookie_path.is_file():
        return CookieJar()

    text = cookie_path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return CookieJar()

    suffix = cookie_path.suffix.lower()
    if suffix == ".json" or text.startswith("{") or text.startswith("["):
        return _jar_from_json(text)

    if _looks_like_netscape(text):
        jar = MozillaCookieJar(str(cookie_path))
        jar.load(ignore_discard=True, ignore_expires=True)
        return jar

    return _jar_from_header(text)


def create_http_client(config: dict[str, Any], *, base_dir: Path) -> HttpClient:
    cookies_path = str(config.get("cookies_path") or "").strip()
    jar = CookieJar()
    if cookies_path:
        resolved = Path(cookies_path)
        if not resolved.is_absolute():
            resolved = (base_dir / resolved).resolve()
        jar = load_cookie_jar(resolved)
    return HttpClient(
        user_agent=str(config["http_user_agent"]),
        timeout_sec=int(config["http_timeout_sec"]),
        request_delay_ms=int(config["request_delay_ms"]),
        cookie_jar=jar,
    )


def _looks_like_netscape(text: str) -> bool:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        return stripped.startswith(".") or "\t" in stripped
    return False


def _jar_from_json(text: str) -> CookieJar:
    data = json.loads(text)
    jar = CookieJar()

    if isinstance(data, dict):
        # {"name": "value", ...} — applied as host-only cookies for common hosts
        # via domain from optional "_domain", else ".2ch.org"
        domain = str(data.pop("_domain", ".2ch.org"))
        path = str(data.pop("_path", "/"))
        for name, value in data.items():
            jar.set_cookie(
                _make_cookie(
                    name=str(name),
                    value=str(value),
                    domain=domain,
                    path=path,
                )
            )
        return jar

    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            value = item.get("value")
            if name is None or value is None:
                continue
            jar.set_cookie(
                _make_cookie(
                    name=str(name),
                    value=str(value),
                    domain=str(item.get("domain") or ".2ch.org"),
                    path=str(item.get("path") or "/"),
                )
            )
        return jar

    raise ValueError("cookies JSON must be an object or array")


def _jar_from_header(text: str) -> CookieJar:
    payload = text.strip()
    if payload.lower().startswith("cookie:"):
        payload = payload.split(":", 1)[1].strip()

    jar = CookieJar()
    for part in payload.split(";"):
        chunk = part.strip()
        if not chunk or "=" not in chunk:
            continue
        name, value = chunk.split("=", 1)
        jar.set_cookie(
            _make_cookie(
                name=name.strip(),
                value=value.strip(),
                domain=".2ch.org",
                path="/",
            )
        )
    return jar


def _make_cookie(*, name: str, value: str, domain: str, path: str) -> Cookie:
    domain_value = domain.strip() or ".2ch.org"
    rest = {"HttpOnly": None, "Secure": None}
    # CookieJar expects leading dot for domain cookies.
    parsed_host = urlparse(f"https://{domain_value.lstrip('.')}/").hostname or "2ch.org"
    domain_specified = domain_value.startswith(".")
    return Cookie(
        version=0,
        name=name,
        value=value,
        port=None,
        port_specified=False,
        domain=domain_value if domain_specified else parsed_host,
        domain_specified=domain_specified,
        domain_initial_dot=domain_value.startswith("."),
        path=path or "/",
        path_specified=True,
        secure=True,
        expires=None,
        discard=True,
        comment=None,
        comment_url=None,
        rest=rest,
        rfc2109=False,
    )
