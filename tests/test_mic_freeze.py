"""The 2026-12-23 freeze: a CoreAudio call deadlocked ON the event-loop thread and the whole daemon stopped
answering (the widget sat on NOT RESPONDING). The mic open/close now runs on a worker thread and is given up on
after a short wait, so a stuck audio driver can at worst cost one recording — the loop keeps beating."""
from __future__ import annotations

import asyncio
import threading
import time

import numpy as np
import pytest

from voicectl.channels import voice as voice_mod
from voicectl.channels.voice import PushRecorder


class StuckMic:
    """A driver that never comes back — exactly the freeze we are defending against."""

    def __init__(self) -> None:
        self.started = 0
        self._never = threading.Event()          # never set: the call blocks forever

    def start(self) -> None:
        self.started += 1
        self._never.wait()

    def stop(self) -> np.ndarray:
        self._never.wait()
        return np.zeros(16000, "float32")


class SlowMic:
    """Opens slower than the timeout but does come back in the end."""

    def __init__(self, delay: float) -> None:
        self.started = 0
        self.delay = delay

    def start(self) -> None:
        self.started += 1
        time.sleep(self.delay)

    def stop(self) -> np.ndarray:
        return np.full(16000, 0.5, "float32")    # audible, so a clean close never trips the silence warning


class StuckCloseMic:
    def __init__(self) -> None:
        self.opened = False
        self._never = threading.Event()

    def start(self) -> None:
        self.opened = True

    def stop(self) -> np.ndarray:
        self._never.wait()
        return np.zeros(16000, "float32")


async def test_a_stuck_microphone_costs_one_recording_not_the_app(monkeypatch):
    monkeypatch.setattr(voice_mod, "_MIC_OP_TIMEOUT_S", 0.2)
    problems, discards = [], []
    r = PushRecorder(StuckMic(), min_s=0.0, on_problem=problems.append, on_discard=lambda: discards.append(True))

    t0 = time.monotonic()
    r.press()                                    # the mic never opens; press() must still return
    assert time.monotonic() - t0 < 1.0           # the loop was not held hostage (3 s in production)
    assert not r.recording
    assert problems == ["unavailable"]
    assert len(discards) == 1

    # the event loop is still alive: other work runs while the mic worker is stuck
    beat = asyncio.Event()

    async def pulse():
        beat.set()

    asyncio.get_running_loop().create_task(pulse())
    await asyncio.wait_for(beat.wait(), 1.0)

    # and a second press must not pile a second open onto the stuck driver
    mic = r.mic
    r.press()
    await asyncio.sleep(0.05)
    assert mic.started == 1


async def test_a_late_successful_open_is_honored_not_repeated(monkeypatch):
    monkeypatch.setattr(voice_mod, "_MIC_OP_TIMEOUT_S", 0.1)
    problems = []
    mic = SlowMic(delay=0.4)
    r = PushRecorder(mic, min_s=0.0, on_problem=problems.append)

    r.press()                                    # times out at 0.1 s while the open is still running
    assert problems == ["unavailable"]
    assert not r.recording

    await asyncio.sleep(0.5)                     # let the slow open land
    assert mic.started == 1

    r.press()                                    # honor the late open instead of stacking a second stream
    assert r.recording
    assert mic.started == 1                      # never opened a second time
    assert problems == ["unavailable"]           # no new complaint

    r.press()                                    # and it closes cleanly
    assert not r.recording


async def test_a_stuck_close_does_not_freeze_either(monkeypatch):
    monkeypatch.setattr(voice_mod, "_MIC_OP_TIMEOUT_S", 0.2)
    problems = []
    r = PushRecorder(StuckCloseMic(), min_s=0.0, on_problem=problems.append)

    r.press()                                    # opens fine
    assert r.recording
    t0 = time.monotonic()
    r.press()                                    # send: the close hangs; it must not freeze the app
    assert time.monotonic() - t0 < 1.0
    assert not r.recording
    assert problems == ["no_audio"]               # the close returned nothing in time