"""MPD module for pysomebar."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

import mpd
from mpd.asyncio import MPDClient

from pysomebar.config import CONFIG

from .module import Module

if TYPE_CHECKING:
    from pysomebar.util import ColoriserProtocol

MPDPlayerState = Literal["play", "stop", "pause"]


@dataclass(kw_only=True)
class MPDStatus:
    """Status information for an MPD status poll."""

    state: MPDPlayerState
    song: int | None
    artist: str
    title: str
    pos: int
    dur: int

    _STATE_ICONS: ClassVar[dict[MPDPlayerState, str]] = {
        "play": "",
        "stop": "󰓛",
        "pause": "󰏤",
    }

    def __post_init__(self) -> int | None:  # noqa: D105
        self.song = None if self.song is None else int(self.song)

    @property
    def state_icon(self) -> str:
        """Return the appropriate icon corresponding to self.state."""
        return self._STATE_ICONS[self.state]

    @classmethod
    async def from_client(cls, client: MPDClient) -> MPDStatus:
        """Create an MPDStatus from MPDClient polls to status() and playlistinfo()."""
        s = await client.status()  # ty:ignore[missing-attribute]
        song = s.get("song")
        pos = 0
        dur = 100

        if song is not None:
            now_playing = await client.playlistinfo(song)  # ty:ignore[missing-attribute]
        else:
            return MPDStatus(
                state=s["state"],
                song=song,
                artist="Stopped",
                title="Stopped",
                pos=pos,
                dur=dur,
            )

        if len(now_playing) == 0:
            return MPDStatus(
                state=s["state"],
                song=song,
                artist="Stopped",
                title="Stopped",
                pos=pos,
                dur=dur,
            )

        now_playing = now_playing[0]
        time = s.get("time")
        if isinstance(time, str):
            time = time.split(":")
            pos = int(time[0])
            dur = int(time[1])
        return MPDStatus(
            state=s["state"],
            song=song,
            artist=now_playing.get("artist", "Unknown").replace("&", "and"),
            title=now_playing.get("title", "Unknown").replace("&", "and"),
            pos=pos,
            dur=dur,
        )


class MPDModule(Module):
    """Module for monitoring MPD."""

    name = "mpd"

    def __init__(self, coloriser: ColoriserProtocol | None) -> None:  # noqa: D107
        super().__init__(coloriser=coloriser, name=self.name, interval=CONFIG.mpd.interval)

        self.do_initial_update = False
        self.client = MPDClient()
        self.connect_retries = 10
        self.status: MPDStatus | None = None

    async def connect(self) -> None:
        """Connect to MPD if not already connected."""
        if self.client.connected:
            return

        await self.client.connect(host=CONFIG.mpd.host, port=CONFIG.mpd.port)

    async def update(self) -> None:
        """Passthrough as we handle everything in loop()."""

    async def make_output(self) -> None:
        """Make output from volume and mute status."""
        self.status = await MPDStatus.from_client(self.client)

        if self.status.state == "stop":
            self.output = f"{self.status.state_icon}"
        else:
            self.output = f"{self.status.state_icon} {self.status.artist} - {self.status.title}"

        await self.request_redraw()

    async def ensure_connected(self) -> bool:
        """Try to (re)connect to MPD, retrying with backoff. Returns True on success."""
        if self.client.connected:
            return True
        for _ in range(self.connect_retries):
            try:
                await self.connect()
            except (ConnectionRefusedError, OSError, mpd.base.MPDError):
                await asyncio.sleep(CONFIG.try_reconnect_interval)
            else:
                return True
        return False

    async def loop(self) -> None:
        """Update output with current date/time in chosen format."""
        while True:
            if not await self.ensure_connected():
                self.output = "connection error"
                await self.request_redraw()
                await asyncio.sleep(self.interval)
                continue
            try:
                await self.make_output()
                await asyncio.gather(self._idle_watch(), self._periodic_tick())
            except (ConnectionResetError, BrokenPipeError, OSError, mpd.base.MPDError):
                with contextlib.suppress(Exception):
                    self.client.disconnect()
                await asyncio.sleep(CONFIG.try_reconnect_interval)

    async def _idle_watch(self) -> None:
        async for _ in self.client.idle():
            await self.make_output()

    async def _periodic_tick(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            await self.make_output()
