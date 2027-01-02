"""Halo's voice: Kokoro on this Mac, the orb moving with it and each word shown as it is said."""
from __future__ import annotations

import hashlib
import re
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np

from halo import config as cfg, cursor

_FROM = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = {"kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
         "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"}
STEP_S = 0.05
CUES = ("On it.", "Still on it.", "Yes?")
_BREAK = {",": 0.16, ";": 0.2, ":": 0.2, ".": 0.32, "!": 0.32, "?": 0.32}


def missing() -> list[str]:
    return [name for name in FILES if not (cfg.VOICE_DIR / name).is_file()]


def fetch(name: str) -> None:
    """Download one voice file. It only gets its real name once its checksum is right."""
    cfg.VOICE_DIR.mkdir(parents=True, exist_ok=True)
    part = cfg.VOICE_DIR / (name + ".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(_FROM + name, timeout=60) as source, part.open("wb") as out:  # noqa: S310
        while block := source.read(1 << 20):
            digest.update(block)
            out.write(block)
    if digest.hexdigest() != FILES[name]:
        part.unlink()
        raise RuntimeError(f"{name} did not match its checksum, so it was thrown away")
    part.replace(cfg.VOICE_DIR / name)


def for_ears(text: str, sentences: int = 3) -> str:
    """What is worth saying out loud: no markdown, no links, the first few sentences."""
    text = re.sub(r"https?://\S+", "a link", re.sub(r"[*_#`~\[\]()>|]", "", text))
    return " ".join(re.split(r"(?<=[.!?])\s+", " ".join(text.split()))[:sentences])


def loudness(samples: np.ndarray, rate: int) -> list[float]:
    size = int(rate * STEP_S)
    levels = [float(np.sqrt(np.mean(samples[i:i + size] ** 2))) for i in range(0, len(samples), size)]
    top = max(levels, default=0) or 1
    return [level / top for level in levels]


def word_times(text: str, levels: list[float]) -> list[list]:
    """[word, start, end] in seconds: by length, then each pause in the text is pinned to a real gap in the audio."""
    words = text.split()
    loud = [i for i, level in enumerate(levels) if level > 0.06]
    if not words or not loud:
        return []
    begin, end = loud[0] * STEP_S, (loud[-1] + 1) * STEP_S
    gaps, i = [], loud[0]
    while i <= loud[-1]:
        j = i
        while j <= loud[-1] and levels[j] <= 0.06:
            j += 1
        if (j - i) * STEP_S >= 0.1:
            gaps.append((i * STEP_S, j * STEP_S))
        i = max(j, i + 1)
    size = [1.5 + sum(3.5 if c.isdigit() else 1 for c in w if c.isalnum()) for w in words]
    rest = [_BREAK.get(w[-1], 0.0) if n < len(words) - 1 else 0.0 for n, w in enumerate(words)]
    rate = max(0.02, (end - begin - sum(rest)) / sum(size))
    marks, at = [], begin
    for length, pause in zip(size, rest):
        marks.append((at, at + length * rate))
        at += length * rate + pause
    pins, used = [(begin, begin)], 0
    for (_, stop), pause, (following, _) in zip(marks, rest, marks[1:] + [(end, end)]):
        free = [(abs((a + b) / 2 - (stop + following) / 2), n) for n, (a, b) in enumerate(gaps) if n >= used]
        if pause and free and min(free)[0] < 0.7:
            n = min(free)[1]
            used = n + 1
            pins += [(stop, gaps[n][0]), (following, gaps[n][1])]
    pins.append((end, end))

    def real(t: float) -> float:
        for (a, ra), (b, rb) in zip(pins, pins[1:]):
            if t <= b:
                return ra + (rb - ra) * ((t - a) / (b - a) if b > a else 0)
        return end
    return [[w, round(real(a), 3), round(real(b), 3)] for w, (a, b) in zip(words, marks)]


def _smooth(samples: np.ndarray, rate: int) -> np.ndarray:
    """No clicks: 5 ms fades at both ends, and nothing over full scale (that crackles)."""
    out = samples.astype(np.float32, copy=True)
    peak = float(np.abs(out).max(initial=0.0))
    if peak > 0.98:
        out *= 0.98 / peak
    fade = min(len(out) // 2, int(rate * 0.005))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        out[:fade] *= ramp
        out[-fade:] *= ramp[::-1]
    return out


class _Out:
    """One sound stream for a whole answer. Sentences are queued into it, so nothing starts or stops between them
    (each new stream clicked), and its buffer is big enough that a busy Mac (hearing, echo removal, the next
    sentence being made) can't starve it into static."""
    LATENCY_S = 0.25

    def __init__(self, rate: int) -> None:
        import sounddevice as sd
        self.rate, self.played = rate, 0        # played: samples handed to the speaker so far
        self._queue = np.zeros(0, np.float32)
        self._lock = threading.Lock()
        self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency=self.LATENCY_S,
                                       callback=self._fill)
        self._stream.start()

    def _fill(self, out: np.ndarray, frames: int, _time, _status) -> None:  # noqa: ANN001
        with self._lock:
            n = min(frames, len(self._queue))
            out[:n, 0] = self._queue[:n]
            out[n:, 0] = 0.0                    # nothing ready yet: silence, not a stop
            self._queue = self._queue[n:]
            self.played += n

    def add(self, samples: np.ndarray) -> int:
        """Queue it; returns where it starts, counted like played."""
        with self._lock:
            start = self.played + len(self._queue)
            self._queue = np.concatenate([self._queue, samples.astype(np.float32)])
            return start

    def close(self, cut: threading.Event) -> None:
        """Let it finish, or after stop() fade out in 10 ms. Never a hard cut: that crackles."""
        with self._lock:
            if cut.is_set():
                keep = min(len(self._queue), int(self.rate * 0.01))
                self._queue = self._queue[:keep] * np.linspace(1.0, 0.0, keep, dtype=np.float32)
            deadline = time.monotonic() + len(self._queue) / self.rate + 2.0   # never hang if the sound device died
        while time.monotonic() < deadline:
            with self._lock:
                if not len(self._queue):
                    break
            time.sleep(0.01)
        try:
            self._stream.stop()                 # plays out what the speaker still holds, then stops
        finally:
            self._stream.close()


class Speaker:
    """Speaks sentence by sentence: the first one plays while the next is still being made."""
    def __init__(self) -> None:
        from kokoro_onnx import Kokoro
        self._kokoro = Kokoro(str(cfg.VOICE_DIR / "kokoro-v1.0.onnx"), str(cfg.VOICE_DIR / "voices-v1.0.bin"))
        self._cut = threading.Event()
        self._talk = threading.Lock()
        self._cues: dict[str, tuple[np.ndarray, int]] = {}
        self.echo = None        # set when the microphone is on, so Halo doesn't hear itself
        self.room = None        # set by halo talk: turns other sound down while Halo speaks
        self.speaking = False
        for cue in CUES:        # short lines are ready before they are needed; the first render is slow anyway
            self._cues[cue] = self.render(cue)

    def render(self, text: str) -> tuple[np.ndarray, int]:
        if text in getattr(self, "_cues", {}):
            return self._cues[text]
        samples, rate = self._kokoro.create(text, voice=cfg.VOICE, speed=cfg.VOICE_SPEED, lang="en-us")
        return np.asarray(samples, np.float32), rate

    def say(self, text: str) -> None:
        """Say it and wait until it is said or stop() is called."""
        text = for_ears(text)
        if not text:
            return
        self._cut.clear()
        parts = [p for p in re.split(r"(?<=[.!?])\s+", text) if p]
        made: list[tuple[np.ndarray, int] | None] = [None] * len(parts)
        ready = [threading.Event() for _ in parts]

        def make() -> None:
            for n, part in enumerate(parts):
                if self._cut.is_set():
                    break
                try:
                    made[n] = self.render(part)
                finally:
                    ready[n].set()
        threading.Thread(target=make, daemon=True).start()
        with self._talk:
            self.speaking = True
            if self.room:
                self.room.set(True)
            out: _Out | None = None
            try:
                for n, part in enumerate(parts):
                    while not ready[n].wait(0.05):
                        if self._cut.is_set():
                            return
                    if self._cut.is_set() or made[n] is None:
                        return
                    samples, rate = made[n]
                    if out is None or out.rate != rate:
                        if out:
                            out.close(self._cut)
                        out = _Out(rate)
                    self._play(out, part, samples, rate)
            finally:
                if out:
                    out.close(self._cut)
                self.speaking = False

    def _play(self, out: _Out, text: str, samples: np.ndarray, rate: int) -> None:
        """Queue one sentence behind the one still playing and move the orb with it. Returns just before it ends,
        so the next sentence joins it with no gap and no new stream."""
        samples = _smooth(samples, rate)
        levels = loudness(samples, rate)
        start = out.add(samples)
        size = int(rate * STEP_S)
        try:
            while out.played < start:
                if self._cut.wait(0.01):
                    return
            if self.echo:
                self.echo.play(samples, rate)
            cursor.send({"orb": "speak", "words": word_times(text, levels), "level": 0.0})
            for n, level in enumerate(levels):
                while out.played - start < n * size:
                    if self._cut.wait(0.01):
                        return
                cursor.send({"orb": "speak", "level": round(level, 3)})
        finally:
            if self.echo:
                self.echo.stop()

    def stop(self) -> None:
        self._cut.set()
