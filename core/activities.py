"""Live Activities for the idle island: running timers and what Windows is playing (with album art)."""
import asyncio
import base64
import itertools
import logging
import time

from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MediaManager
from winrt.windows.storage.streams import Buffer, InputStreamOptions

log = logging.getLogger("jarvis")
PLAYING = 4   # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING


class Activities:
    def __init__(self, push, announce):
        self.push, self.announce = push, announce   # push(msg) to the island; announce(label) speaks
        self.timers: dict[int, dict] = {}
        self.media: dict | None = None
        self._ids = itertools.count(1)
        self._art_key = None

    def snapshot(self):
        return {"t": "activities", "timers": list(self.timers.values()), "media": self.media}

    def _changed(self):
        self.push(self.snapshot())

    # --- timers ---

    def add_timer(self, minutes: float, label: str):
        tid = next(self._ids)
        self.timers[tid] = {"id": tid, "label": label, "ends": int((time.time() + minutes * 60) * 1000),
                            "total": int(minutes * 60 * 1000)}
        asyncio.get_running_loop().call_later(minutes * 60, self._ring, tid)
        self._changed()

    def _ring(self, tid):
        t = self.timers.pop(tid, None)
        self._changed()
        if t:
            self.announce(t["label"] or "таймер")

    # --- media ---

    async def watch_media(self):
        manager = await MediaManager.request_async()
        while True:
            try:
                media = await self._read(manager)
            except Exception:   # a player closing mid-read raises; next poll recovers
                log.debug("media read failed", exc_info=True)
                media = None
            if media != self.media:
                self.media = media
                self._changed()
            await asyncio.sleep(1.5)

    async def _read(self, manager):
        s = manager.get_current_session()
        if not s:
            return None
        props = await s.try_get_media_properties_async()
        if not props.title:
            return None
        key = (props.title, props.artist)
        if key != self._art_key:
            self._art_key, self._art = key, await self._thumbnail(props)
        return {"title": props.title, "artist": props.artist or "",
                "playing": s.get_playback_info().playback_status == PLAYING, "art": self._art,
                "app": s.source_app_user_model_id}

    @staticmethod
    async def _thumbnail(props):
        if not props.thumbnail:
            return None
        stream = await props.thumbnail.open_read_async()
        buf = Buffer(stream.size)
        await stream.read_async(buf, buf.capacity, InputStreamOptions.READ_AHEAD)
        mime = stream.content_type or "image/png"
        return f"data:{mime};base64," + base64.b64encode(bytes(buf)).decode()
