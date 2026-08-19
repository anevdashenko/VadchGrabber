"""Domain → grabber registry."""

from __future__ import annotations

from urllib.parse import urlparse

from app.grabbers.base import Grabber
from app.grabbers.dvach import DvachGrabber
from app.grabbers.nhentai import NhentaiGrabber
from app.grabbers.reddit import RedditGrabber


class GrabberRegistry:
    def __init__(self, grabbers: list[Grabber] | None = None) -> None:
        self._grabbers = list(
            grabbers or [DvachGrabber(), RedditGrabber(), NhentaiGrabber()]
        )

    def resolve(self, url: str) -> Grabber:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]

        for grabber in self._grabbers:
            domains = {d.lower() for d in grabber.domains}
            if host in domains or grabber.supports(url):
                return grabber

        raise ValueError(f"No grabber registered for host: {host or '(empty)'}")
