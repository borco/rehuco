"""The poster of a YouTube video, at the largest size YouTube has (#727, #751).

A page that shows a YouTube video names the video, and at best a 480x360 poster (``hqdefault``). YouTube serves
larger ones at addresses of the same shape, but not for every video: 1280x720 only for one uploaded in HD. Neither
the embed page nor YouTube's oEmbed answer names the largest one (checked 2026-11-30), so the larger ones are asked
for in turn, largest first, and the first YouTube has is the one to download.
"""

from typing import Final
from urllib.parse import parse_qs, urlparse

import requests

from .http_fetcher import USER_AGENT

VIDEO_HOSTS: Final = frozenset({"youtube.com", "youtube-nocookie.com"})
"""The hosts a video is watched or embedded on, without their ``www.`` or ``m.``."""

SHORT_HOST: Final = "youtu.be"
"""The short-link host, ``youtu.be/<video>``."""

POSTER_HOSTS: Final = frozenset({"i.ytimg.com", "img.youtube.com"})
"""The hosts a video's poster is served from, as ``/vi/<video>/<name>.jpg``."""

VIDEO_PATHS: Final = frozenset({"embed", "shorts", "live", "v"})
"""The first step of a path whose second is the video: ``/embed/<video>``."""

POSTER_PATHS: Final = frozenset({"vi", "vi_webp"})
"""The first step of a poster's path, the video the second."""

VIDEO_CHARACTERS: Final = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
"""What a video's id is spelled with."""

POSTER_URL: Final = "https://i.ytimg.com/vi/{video}/{name}.jpg"
"""Where YouTube serves one of a video's posters."""

STATED_POSTER_NAME: Final = "hqdefault"
"""The 480x360 poster a page states, which every video has."""

LARGER_POSTER_NAMES: Final = ("maxresdefault", "sddefault")
"""The posters larger than ``hqdefault``, largest first: 1280x720, which only a video uploaded in HD has, then
640x480. The names carry no size; these are YouTube's own."""

POSTER_PROBE_TIMEOUT_SECONDS: Final = 10
"""How long one question to YouTube about a poster waits before the stated one is kept."""


class YoutubePosters:
    """Which video an address names, and the largest poster YouTube has for it."""

    @staticmethod
    def video_id(url: str) -> str | None:
        """The video a YouTube address names: a watch, short, embed or shorts link, or one of its posters.

        :param url: the address a page gives.
        :returns: the video's id, or `None` when the address is not a YouTube video's.
        """
        parsed = urlparse(url)
        host = parsed.netloc.lower().removeprefix("www.").removeprefix("m.")
        steps = [step for step in parsed.path.split("/") if step]
        video = ""
        if host == SHORT_HOST:
            video = steps[0] if steps else ""
        elif host in VIDEO_HOSTS and steps[:1] == ["watch"]:
            video = parse_qs(parsed.query).get("v", [""])[0]
        elif (host in VIDEO_HOSTS and steps[:1] in ([step] for step in VIDEO_PATHS)) or (
            host in POSTER_HOSTS and steps[:1] in ([step] for step in POSTER_PATHS)
        ):
            video = steps[1] if len(steps) > 1 else ""
        return video if video and VIDEO_CHARACTERS.issuperset(video) else None

    @staticmethod
    def largest(video: str, stated: str | None = None) -> str:
        """The largest poster YouTube has for a video, asked largest first.

        :param video: the video's id.
        :param stated: the poster the page states, kept when YouTube has none larger or cannot be asked; the
            ``hqdefault`` one when the page states none.
        :returns: the address to download.
        """
        for name in LARGER_POSTER_NAMES:
            candidate = POSTER_URL.format(video=video, name=name)
            try:
                response = requests.head(
                    candidate, headers={"User-Agent": USER_AGENT}, timeout=POSTER_PROBE_TIMEOUT_SECONDS
                )
            except requests.RequestException:
                break
            if response.ok:
                return candidate
        return stated or POSTER_URL.format(video=video, name=STATED_POSTER_NAME)
