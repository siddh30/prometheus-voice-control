"""Everything that touches the operating system, behind one interface. Call sites say WHAT they want (read the
clipboard, play a sound, find a folder); only the implementation knows HOW (pbpaste, afplay, mdfind). A port to
another OS, a headless worker, or a test fake replaces one object: `set_platform(...)`."""
from __future__ import annotations

from typing import Protocol


class Platform(Protocol):
    def run(self, cmd: list[str], *, input: bytes | None = None, text: bool = True, timeout: float | None = None): ...
    def osascript(self, script: str): ...
    async def osascript_async(self, script: str, *args: str, timeout: float = 25.0) -> tuple[int, str, str]: ...
    def clipboard_read(self) -> bytes: ...
    def clipboard_write(self, data: bytes) -> None: ...
    def process_rss_kb(self, pid: int) -> int: ...
    def find_folders(self, name: str, under: str) -> list[str]: ...
    def open_application(self, app: str, target: str) -> None: ...
    async def start_playback(self, path: str): ...
    async def say_to_file(self, text: str, path: str) -> None: ...
    def recognize_text(self, path: str, page: int | None = None) -> str: ...


_current: Platform | None = None


def current() -> Platform:
    global _current
    if _current is None:
        from voicectl.platform.macos import MacOS
        _current = MacOS()
    return _current


def set_platform(p: Platform | None) -> None:
    """Swap the implementation (tests, another OS). None restores the default."""
    global _current
    _current = p
