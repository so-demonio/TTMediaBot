from __future__ import annotations
import logging
import os
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from bot import Bot

from yt_dlp import YoutubeDL
from yt_dlp.downloader import get_suitable_downloader
from py_yt import VideosSearch
import asyncio

from bot.config.models import YtModel

from bot.player.enums import TrackType
from bot.player.track import Track
from bot.services import Service as _Service
from bot import errors

DEFAULT_PLAYER_CLIENTS = ["default"]


class YtService(_Service):
    def __init__(self, bot: Bot, config: YtModel):
        self.bot = bot
        self.config = config
        self.name = "yt"
        self.hostnames = []
        self.is_enabled = self.config.enabled
        self.error_message = ""
        self.warning_message = ""
        self.help = ""
        self.hidden = False

    def initialize(self):
        self._ydl_config = {
            "skip_download": True,
            "format": "m4a/bestaudio/best[protocol!=m3u8_native]/best",
            "socket_timeout": 5,
            "logger": logging.getLogger("root"),
            "extractor_args": {
                "youtube": {
                    # Skip config polling that can trigger SABR responses
                    "player_skip": ["configs"],
                    "player_client": DEFAULT_PLAYER_CLIENTS,
                }
            },
        }

        if self.config.cookiefile_path and os.path.isfile(self.config.cookiefile_path):
            self._ydl_config |= {"cookiefile": self.config.cookiefile_path}
            
    def download(self, track: Track, file_path: str) -> None:
        info = track.extra_info
        if not info:
            super().download(track, file_path)
            return
        with YoutubeDL(self._ydl_config) as ydl:
            dl = get_suitable_downloader(info)(ydl, self._ydl_config)
            dl.download(file_path, info)

    def get(
        self,
        url: str,
        extra_info: Optional[Dict[str, Any]] = None,
        process: bool = False,
    ) -> List[Track]:
        if not (url or extra_info):
            raise errors.InvalidArgumentError()
        with YoutubeDL(self._ydl_config) as ydl:
            if not extra_info:
                info = ydl.extract_info(url, process=False)
            else:
                info = extra_info
            info_type = None
            if "_type" in info:
                info_type = info["_type"]
            if info_type == "url" and not info["ie_key"]:
                return self.get(info["url"], process=False)
            elif info_type == "playlist":
                tracks: List[Track] = []
                for entry in info["entries"]:
                    data = self.get("", extra_info=entry, process=False)
                    tracks += data
                return tracks
            if not process:
                return [
                    Track(service=self.name, extra_info=info, type=TrackType.Dynamic)
                ]
            try:
                stream = ydl.process_ie_result(info)
            except Exception as exc:
                logging.exception("YouTube extraction failed", exc_info=exc)
                raise errors.ServiceError()
            url = stream.get("url")
            fmt = stream.get("ext")
            if not url:
                for candidate in stream.get("formats") or []:
                    candidate_url = candidate.get("url")
                    if candidate_url:
                        url = candidate_url
                        fmt = candidate.get("ext") or candidate.get("container")
                        break
            if not url:
                logging.error(
                    "No playable URL returned for %s (id=%s)",
                    stream.get("title"),
                    stream.get("id"),
                )
                raise errors.ServiceError()
            title = stream.get("title") or ""
            if stream.get("uploader"):
                title = f"{title} - {stream['uploader']}" if title else stream["uploader"]
            fmt = fmt or stream.get("ext") or "m4a"
            if "is_live" in stream and stream["is_live"]:
                type = TrackType.Live
            else:
                type = TrackType.Default
            return [
                Track(
                    service=self.name,
                    url=url,
                    name=title,
                    format=fmt,
                    type=type,
                    extra_info=stream,
                )
            ]

    def search(self, query: str) -> List[Track]:
        if not query:
            raise errors.InvalidArgumentError()

        async def _do_search():
            # limit = 300, tanpa region & language
            vs = VideosSearch(query, limit=300)
            return await vs.next()

        # Jalankan coroutine dalam konteks sync
        result = asyncio.run(_do_search())

        entries = result.get("result") or []
        if not entries:
            raise errors.NothingFoundError("")

        tracks: List[Track] = []
        for video in entries:
            if not video:
                continue
            url = video.get("link")
            if not url:
                continue

            tracks.append(
                Track(
                    service=self.name,
                    url=url,
                    type=TrackType.Dynamic,
                )
            )

        return tracks
