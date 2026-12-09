"""Tests for the YouTube poster lookup the built-in scrapers share (#727, #751)."""

import requests
from pytest import mark, param
from pytest_mock import MockerFixture
from rehuco_agent.scraping.youtube_posters import YoutubePosters


@mark.parametrize(
    ("url", "expected"),
    [
        param("https://youtu.be/made-UP_1", "made-UP_1", id="short"),
        param("https://youtu.be/made-UP_1?si=share", "made-UP_1", id="short-with-query"),
        param("https://www.youtube.com/watch?v=made-UP_1&t=10s", "made-UP_1", id="watch"),
        param("https://m.youtube.com/watch?v=made-UP_1", "made-UP_1", id="mobile"),
        param("https://www.youtube.com/embed/made-UP_1?rel=0", "made-UP_1", id="embed"),
        param("https://www.youtube-nocookie.com/embed/made-UP_1", "made-UP_1", id="embed-no-cookie"),
        param("https://youtube.com/shorts/made-UP_1", "made-UP_1", id="shorts"),
        param("https://i.ytimg.com/vi/made-UP_1/hqdefault.jpg", "made-UP_1", id="poster"),
        param("https://youtu.be/", None, id="short-without-a-video"),
        param("https://www.youtube.com/watch?list=made-up", None, id="watch-without-a-video"),
        param("https://www.youtube.com/embed/", None, id="embed-without-a-video"),
        param("https://www.youtube.com/@made-up", None, id="channel"),
        param("https://youtu.be/made%20up", None, id="not-an-id"),
        param("https://i.ytimg.com/an/made-UP_1/hqdefault.jpg", None, id="not-a-poster"),
        param("https://video.example.test/watch?v=made-UP_1", None, id="another-host"),
        param("", None, id="empty"),
    ],
)
def test_video_id(url: str, expected: str | None) -> None:
    """The video is read from each address YouTube names one by, and from no other.

    **Test steps:**

    * ask for the video of a watch, short, embed, shorts and poster address, and of addresses that name none
    * verify the id, or none
    """
    assert YoutubePosters.video_id(url) == expected


@mark.parametrize(
    ("answers", "stated", "expected", "asked"),
    [
        param([True], None, "maxresdefault", 1, id="hd"),
        param([False, True], None, "sddefault", 2, id="no-hd"),
        param([False, False], None, "hqdefault", 2, id="neither"),
        param([requests.ConnectionError()], None, "hqdefault", 1, id="unreachable"),
        param([False, False], "https://cdn.example.test/stated.jpg", None, 2, id="neither-with-a-stated-one"),
        param([requests.Timeout()], "https://cdn.example.test/stated.jpg", None, 1, id="unreachable-with-a-stated-one"),
    ],
)
def test_largest(
    mocker: MockerFixture, answers: list[object], stated: str | None, expected: str | None, asked: int
) -> None:
    """The largest poster YouTube has is chosen, asked largest first; the stated one, else the 480x360 one, when it
    has none larger or cannot be asked, and then it is not asked again.

    **Test steps:**

    * patch the request YouTube is asked with, answering per case
    * ask for a video's largest poster
    * verify the poster chosen, and which posters were asked for, in order
    """
    head = mocker.patch(
        "rehuco_agent.scraping.youtube_posters.requests.head",
        side_effect=[answer if isinstance(answer, Exception) else mocker.Mock(ok=answer) for answer in answers],
    )
    chosen = YoutubePosters.largest("made-UP_1", stated=stated)
    assert chosen == (f"https://i.ytimg.com/vi/made-UP_1/{expected}.jpg" if expected else stated)
    assert [call.args[0] for call in head.call_args_list] == [
        f"https://i.ytimg.com/vi/made-UP_1/{name}.jpg" for name in ("maxresdefault", "sddefault")[:asked]
    ]
