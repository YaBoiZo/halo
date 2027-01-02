"""Halo's hearing. Everything here runs on this Mac: the microphone never leaves it, only the words you said do."""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import NamedTuple

import numpy as np

from halo import config as cfg
from halo.voice import intent, voice_id

logger = logging.getLogger(__name__)


class Heard(NamedTuple):
    text: str
    clear: bool     # said loudly, close to the Mac: not a TV across the room or its own echo
    owner: bool     # the voice it learned (always True until it learned one)
RATE = 16000
CHUNK = 1280                # 80 ms
CHUNK_S = CHUNK / RATE
PAUSE_S, LONGEST_S, SHORTEST_S = 0.9, 20.0, 0.25
WARM_S = 90.0              # keep the speech model warm
PARTIAL_S = 0.7            # live caption of your words this often
EARLY_S = 0.35             # read what was said this soon into a pause
MIDWAY_S = 2.2             # a sentence that stopped mid-thought waits this long
_FRAME = RATE // 100
# what Whisper makes up when nobody spoke
_NOBODY = re.compile(r"(?:(?:thank you|thanks)(?: (?:so|very) much)?(?: for (?:watching|listening|joining).*)?|you|bye|"
                     r"(?:please )?(?:like and )?subscribe.*|see you (?:next time|in the next.*))[.!? ]*", re.I)


def voice_level(chunk: np.ndarray) -> float:
    """Loudness where voices live (250 to 4000 Hz): rumble and hiss don't count."""
    power = np.abs(np.fft.rfft(chunk.astype(np.float64) * np.hanning(len(chunk)))) ** 2
    hz = np.fft.rfftfreq(len(chunk), 1 / RATE)
    return float(np.sqrt(2 * power[(hz >= 250) & (hz <= 4000)].sum() / (len(chunk) ** 2 * 0.375)))


class Sentences:
    """Mic chunks in, one finished sentence out. The bar follows the room's own noise."""
    def __init__(self) -> None:
        self.floor = 45.0
        self._before: deque[np.ndarray] = deque(maxlen=5)
        self._chunks: list[np.ndarray] = []
        self._loud = self._quiet = 0
        self._peak = 0.0
        self._bar = 120.0
        self.pause_s = PAUSE_S      # a sentence that stopped mid-thought gets longer
        self.last_peak = self.last_bar = 0.0

    @property
    def quiet_s(self) -> float:
        """How long the sentence in progress has been quiet (0 when nobody is talking)."""
        return self._quiet * CHUNK_S if self._chunks else 0.0

    def so_far(self) -> np.ndarray | None:
        return np.concatenate(self._chunks) if self._chunks and self._loud * CHUNK_S >= SHORTEST_S else None

    def feed(self, chunk: np.ndarray) -> np.ndarray | None:
        level = voice_level(chunk)
        bar = self._bar = max(self.floor * 3.5, 120.0)
        if not self._chunks:
            self._before.append(chunk)
            if level < bar:
                self._loud = 0
                if level < self.floor * 2:
                    self.floor = 0.98 * self.floor + 0.02 * level
                return None
            self._loud += 1
            if self._loud < 2:
                return None
            self._chunks, self._peak, self._quiet = list(self._before), level, 0
            return None
        self._chunks.append(chunk)
        self._peak = max(self._peak, level)
        speech = level > max(bar, self._peak * 0.2)     # far below the loudest word is the room, not the sentence
        self._quiet = 0 if speech else self._quiet + 1
        self._loud += speech
        if self._quiet * CHUNK_S < self.pause_s and len(self._chunks) * CHUNK_S < LONGEST_S:
            return None
        return self.cut()

    def cut(self) -> np.ndarray | None:
        """End the sentence now: the pause ran out, or what was said is clearly a whole request."""
        audio, loud = np.concatenate(self._chunks), self._loud
        self.last_peak, self.last_bar = self._peak, self._bar   # how clearly it was said, for follow-ups
        self._chunks, self._loud, self._peak, self._quiet = [], 0, 0.0, 0
        self.pause_s = PAUSE_S
        self._before.clear()
        return audio if loud * CHUNK_S >= SHORTEST_S else None


class Echo:
    """Takes Halo's own voice out of the mic, so you can say "stop" over it (WebRTC's echo remover)."""
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ref: np.ndarray | None = None
        self._at: int | None = None
        self._started = self._until = 0.0
        try:
            from livekit import rtc
            self._frame = rtc.AudioFrame
            self._apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)
        except Exception as exc:  # noqa: BLE001 - it must hear without it
            logger.warning("echo removal is off: %s", exc)
            self._apm = None

    def play(self, samples: np.ndarray, rate: int) -> None:
        size = int(len(samples) * RATE / rate)
        ref = np.interp(np.arange(size) * rate / RATE, np.arange(len(samples)), samples) * 32767
        with self._lock:
            self._ref = ref.astype(np.float32) if self._apm else None
            self._started, self._at, self._until = time.monotonic(), None, float("inf")

    def stop(self) -> None:
        with self._lock:
            if self._ref is not None:
                self._ref = self._ref[:int((time.monotonic() - self._started) * RATE)]
                self._until = time.monotonic() + 0.7        # the room is still finishing

    def clean(self, chunk: np.ndarray) -> np.ndarray:
        with self._lock:
            if self._ref is None or time.monotonic() > self._until:
                self._ref = None
                return chunk
            if self._at is None:
                self._at = int((time.monotonic() - self._started) * RATE) - len(chunk)
            own = np.zeros(len(chunk), np.float32)
            first, last = max(self._at, 0), min(self._at + len(chunk), len(self._ref))
            if last > first:
                own[first - self._at:last - self._at] = self._ref[first:last]
            self._at += len(chunk)
            own = np.clip(own, -32768, 32767).astype(np.int16)
            out = chunk.copy()
            for i in range(0, len(chunk) - _FRAME + 1, _FRAME):
                self._apm.process_reverse_stream(self._frame(own[i:i + _FRAME].tobytes(), RATE, 1, _FRAME))
                self._apm.set_stream_delay_ms(150)
                frame = self._frame(chunk[i:i + _FRAME].tobytes(), RATE, 1, _FRAME)
                self._apm.process_stream(frame)
                out[i:i + _FRAME] = np.frombuffer(frame.data, np.int16)
            return out


class Ears:
    def __init__(self) -> None:
        from faster_whisper import WhisperModel
        self.echo = Echo()
        for device, kind in (("mps", "float16"), ("cpu", "int8")):      # the Mac's graphics chip first
            try:
                self._whisper = WhisperModel(cfg.HEARING, device=device, compute_type=kind)
                self.words(np.zeros(RATE, np.int16))
                return
            except (RuntimeError, ValueError) as exc:
                logger.info("speech model not on %s: %s", device, exc)
        raise RuntimeError("the speech model did not load")

    def words(self, audio: np.ndarray) -> str:
        parts, _ = self._whisper.transcribe(
            audio.astype(np.float32) / 32768, language="en", beam_size=5, vad_filter=True, hotwords="Halo",
            temperature=[0.0, 0.4], max_new_tokens=int(24 + 9 * len(audio) / RATE))
        text = " ".join(p.text.strip() for p in parts if p.no_speech_prob <= 0.7 and p.avg_logprob >= -1.1).strip()
        return "" if _NOBODY.fullmatch(text) else text

    def listen(self, show: Callable[[], bool] = lambda: False, on_words: Callable[[str], None] | None = None,
               on_level: Callable[[float], None] | None = None) -> Iterator[Heard]:
        """Every sentence said near the Mac, until the program ends.
        A short pause ends a sentence that is clearly a whole request ("open Notes."), a long one ends the rest.
        While show() is true, your words so far go to on_words as you talk, and the mic level to on_level."""
        import sounddevice as sd
        heard: queue.Queue[np.ndarray] = queue.Queue()
        sentences = Sentences()
        quiet_since = time.monotonic()
        early: str | None = None        # the text already read at this pause
        partial_at, level_tick = 0.0, 0
        with sd.InputStream(samplerate=RATE, blocksize=CHUNK, channels=1, dtype="int16", device=_mic(),
                            callback=lambda data, *_: heard.put(data[:, 0].copy())):
            while True:
                try:
                    chunk = heard.get(timeout=1)
                except queue.Empty:
                    continue
                chunk = self.echo.clean(chunk)
                audio = sentences.feed(chunk)
                showing = show()
                level_tick += 1
                if showing and on_level and level_tick % 2 == 0:
                    on_level(min(1.0, voice_level(chunk) / 1200))
                if showing and on_words and audio is None and sentences.quiet_s == 0 and heard.empty() \
                        and time.monotonic() - partial_at >= PARTIAL_S and (so_far := sentences.so_far()) is not None:
                    partial_at = time.monotonic()
                    if words := self.words(so_far):
                        on_words(words)
                if audio is None and sentences.quiet_s >= EARLY_S and early is None and heard.empty():
                    if (so_far := sentences.so_far()) is not None:
                        early = self.words(so_far)
                        if early and intent.is_complete(early):
                            audio, text = sentences.cut(), early
                            early = None
                            yield self._heard(text, audio, sentences)
                            continue
                        if early and intent.unfinished(early):
                            sentences.pause_s = MIDWAY_S    # "click the, uh..." - wait for the rest
                elif sentences.quiet_s == 0:
                    early = None
                if audio is None:
                    if time.monotonic() - quiet_since > WARM_S:     # an idle model answers the next word slowly
                        self.words(np.zeros(RATE // 2, np.int16))
                        quiet_since = time.monotonic()
                    continue
                quiet_since, early = time.monotonic(), None
                if text := self.words(audio):
                    yield self._heard(text, audio, sentences)

    @staticmethod
    def _heard(text: str, audio: np.ndarray, sentences: Sentences) -> Heard:
        clear = sentences.last_peak >= sentences.last_bar * cfg.FOLLOWUP_LOUD
        owner, _ = voice_id.owner_check(audio)
        return Heard(text, clear, owner)


def _mic() -> int | None:
    """The microphone named in HALO_MIC, else the Mac's default."""
    if not cfg.MIC:
        return None
    import sounddevice as sd
    for n, device in enumerate(sd.query_devices()):
        if device["max_input_channels"] and cfg.MIC.lower() in device["name"].lower():
            return n
    logger.warning("no microphone called %r, using the default", cfg.MIC)
    return None
