"""Public TikTok videos via yt-dlp.

Only videos whose creator allows downloads are fetched: TikTok reports that setting on the
video page, and this adapter reads it first and refuses when it is off or cannot be
confirmed. Private, friends-only and login-only posts are refused. No logins, passwords or
browser cookies are ever sent. Users are responsible for complying with TikTok's terms,
which restrict automated downloading, and with copyright.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from ..config import Settings
from ..security import SourceError, checked_addresses, validate_url
from . import ResolvedSource
from .http_file import _open
from .platform import caption_lang, ytdlp_fetch

SHORT_HOSTS = {"vm.tiktok.com", "vt.tiktok.com"}
TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com"} | SHORT_HOSTS
_VIDEO_PATH = re.compile(r"^/(?:@[\w.-]*/video|share/video|embed(?:/v\d+)?|player/v\d+|v)/(\d{6,25})(?:\.html)?/?$")
_PHOTO_PATH = re.compile(r"^/@[\w.-]*/photo/\d+/?$")
_SHORT_PATH = re.compile(r"^/t/\w+/?$")
_USER = re.compile(r"^[\w.-]{1,64}$")

PHOTO_POST = "This TikTok is a photo post, not a video, so there is nothing to analyze."
NEEDS_LOGIN = ("TikTok only shows this post to signed-in or approved viewers. Only public videos are supported.")
DOWNLOADS_OFF = ("The creator of this TikTok has turned off downloads, so it will not be fetched. Ask the creator "
                 "for the video file and give that instead.")
UNCONFIRMED = ("Could not confirm that the creator of this TikTok allows downloads, so it was not fetched. Save it "
               "with the app's own download button if the app offers it, and give the file instead.")


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def tiktok_id(url: str) -> str | None:
    if _host(url) not in TIKTOK_HOSTS - SHORT_HOSTS:
        return None
    m = _VIDEO_PATH.match(urlparse(url).path)
    return m.group(1) if m else None


def is_short_link(url: str) -> bool:
    path = urlparse(url).path
    if _host(url) in SHORT_HOSTS:
        return bool(re.match(r"^/\w+/?$", path))
    return _host(url) in TIKTOK_HOSTS and bool(_SHORT_PATH.match(path))


def download_allowed(video_data: dict) -> tuple[bool, str]:
    """Decide from TikTok's video page data whether the creator allows downloads.

    TikTok reports ``downloadSetting`` 0 when everyone may download. When downloads are off
    it reports another value (3 on the videos checked) and gives no download address.
    """
    author = video_data.get("author")
    author = author if isinstance(author, dict) else {}
    if any(video_data.get(k) for k in ("privateItem", "secret", "forFriend")) or author.get("privateAccount"):
        return False, NEEDS_LOGIN
    if video_data.get("imagePost"):
        return False, PHOTO_POST
    setting = author.get("downloadSetting")
    if not isinstance(setting, int) or isinstance(setting, bool):
        return False, UNCONFIRMED
    if setting != 0:
        return False, DOWNLOADS_OFF
    if not (video_data.get("video") or {}).get("downloadAddr"):
        return False, UNCONFIRMED
    return True, "ok"


def _checked_tiktok_ie():
    """yt-dlp's TikTok extractor, with the creator's download setting checked before anything is fetched."""
    from yt_dlp.extractor.tiktok import TikTokIE
    from yt_dlp.utils import ExtractorError

    class VpmTikTokIE(TikTokIE):
        IE_NAME = "vpm:tiktok"

        def raise_login_required(self, *args, **kwargs):
            # yt-dlp's own message suggests passing cookies, which this project never does.
            raise ExtractorError(NEEDS_LOGIN, expected=True)

        def _real_extract(self, url):
            video_id, user_id = self._match_valid_url(url).group("id", "user_id")
            url = self._create_url(user_id, video_id)
            data, status = self._extract_web_data_and_status(url, video_id)
            if status in (10216, 10222):  # private post, private account
                raise ExtractorError(NEEDS_LOGIN, expected=True)
            if status == 10204:
                raise ExtractorError("This post does not exist, or TikTok does not serve it to your network or country.", expected=True)
            if status != 0 or not data:
                raise ExtractorError("This TikTok is not available. It may have been removed "
                                     f"(TikTok status {status}).", expected=True)
            ok, why = download_allowed(data)
            if not ok:
                raise ExtractorError(why, expected=True)
            info = self._parse_aweme_video_web(data, url, video_id)
            # TikTok also lists a codec (bytevc2) that no player here can decode.
            return {**info, "formats": [f for f in info.get("formats") or []
                                        if f.get("format_note") != "UNPLAYABLE"]}

    return VpmTikTokIE


class TikTokAdapter:
    name = "tiktok"

    def matches(self, source: str) -> bool:
        return source.lower().startswith(("http://", "https://")) and _host(source) in TIKTOK_HOSTS

    def stable_id(self, source: str) -> str | None:
        tid = tiktok_id(source)
        return f"tt_{tid}" if tid else None

    def expand(self, source: str, settings: Settings, max_redirects: int = 4) -> str:
        """Follow a short share link (tiktok.com/t/..., vm.tiktok.com/...) to the full video link.

        Every hop must stay on TikTok's own hosts and passes the same address check as
        direct downloads. Links that are not short are returned unchanged.
        """
        if not is_short_link(source):
            return source
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        current = source
        for _ in range(max_redirects):
            conn, resp = _open(current, checked_addresses(current, settings.allow_private_network_urls),
                               settings.network_timeout_s)
            try:
                location = resp.getheader("Location") if resp.status in (301, 302, 303, 307, 308) else None
            finally:
                conn.close()
            if not location:
                break
            current = urljoin(current, location)
            if urlparse(current).scheme not in ("http", "https") or _host(current) not in TIKTOK_HOSTS:
                break
            if tiktok_id(current) or _PHOTO_PATH.match(urlparse(current).path):
                return current
        raise SourceError("This TikTok short link did not lead to a video. It may have expired or been removed. "
                          "Open it in a browser and paste the full link (tiktok.com/@name/video/...).")

    def resolve(self, source: str, settings: Settings, video_dir_for) -> ResolvedSource:
        if not settings.allow_remote_sources:
            raise SourceError("Remote sources are disabled (VIDEO_PERCEPTION_ALLOW_REMOTE_SOURCES=0).")
        source = self.expand(source, settings)
        tid = tiktok_id(source)
        if not tid:
            if _PHOTO_PATH.match(urlparse(source).path):
                raise SourceError(PHOTO_POST)
            raise SourceError("Use a link to a single TikTok video, such as tiktok.com/@name/video/<id> or a "
                              "tiktok.com/t/... share link. Profiles, sounds and live streams are not supported.")
        canonical = f"https://www.tiktok.com/@_/video/{tid}"  # TikTok finds the video by its id alone
        validate_url(canonical, settings.allow_private_network_urls)
        video_id = f"tt_{tid}"
        info, video_path, caps = ytdlp_fetch(
            canonical, video_id, "TikTok", settings, video_dir_for, _checked_tiktok_ie(),
            # "res" is the shorter side, so upright videos are limited the same way as wide ones.
            {"format": "b", "format_sort": [f"res:{settings.youtube_max_height}", "br"],
             "subtitlesformat": "vtt/srt"})
        uploader = info.get("uploader") or ""
        ref = f"https://www.tiktok.com/@{uploader}/video/{tid}" if _USER.match(uploader) else canonical
        return ResolvedSource(
            video_id=video_id, kind=self.name, ref=ref, path=video_path, owns_file=True,
            title=info.get("title"), caption_files=[(p, caption_lang(p), "automatic_captions") for p in caps],
            extra={
                "tiktok_id": tid,
                "uploader": info.get("uploader"),
                "upload_date": info.get("upload_date"),
                "description_excerpt": (info.get("description") or "")[:500],
                "untrusted_fields": ["title", "uploader", "description_excerpt"],
            },
        )
