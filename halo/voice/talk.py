"""halo talk: say it, Halo does it and answers out loud. halo talk --type: the same with the keyboard."""
from __future__ import annotations

import re
import sys
import threading
import time

from halo import cli, config as cfg, cursor, killswitch, pilot
from halo.voice import room as room_mod, speaker as voice

LINGER_S = 1.5      # the orb stays this long after the conversation ends
FILLER_S = 7.0      # a long job says it is still going, once
_NAME = re.compile(r"^(?:(?:hey|hi|ok|okay|yo)[,. ]+)?(?:halo|hallo|hello|hey low)\b[,.!? ]*", re.I)
_STOP = re.compile(r"(?:(?:halo|hallo|hello|ok|okay|no|please)[,. ]+)*(?:stop|wait|cancel|quiet|be quiet|shut up|enough|"
                   r"hold on|never ?mind)(?:[,. ]+(?:it|that|now|please|halo))*[.! ]*", re.I)
_DONE = re.compile(r"(?:(?:ok|okay|alright|cool|great|perfect|nice)[,. ]+)*(?:thanks?|thank you|that'?s (?:all|it|everything)|"
                   r"i'?m good|we'?re good|all good|bye|goodbye)(?:[,. ]+(?:halo|so much|a lot|for now))*[.! ]*", re.I)


def tail(text: str, limit: int = 90) -> str:
    """The end of what was said, cut at a word: the newest words matter."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[-limit:].split(" ", 1)[-1]


class Talk:
    def __init__(self, speaker, do=None, room=None) -> None:  # noqa: ANN001
        self.speaker, self._do, self.room = speaker, do or cli.do, room
        self._stop = threading.Event()
        self._job: threading.Thread | None = None
        self._open_until = 0.0
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self._job is not None and self._job.is_alive()

    def _dip(self, down: bool) -> None:
        if self.room:
            self.room.set(down)

    def turn(self, task: str) -> str:
        """One request from start to spoken answer. The orb stays up the whole time."""
        killswitch.turn_stop.set(self._stop)
        cursor.send({"orb": "think", "status": tail(task)})       # what you asked, while it starts
        threading.Thread(target=self._show_steps, daemon=True).start()
        threading.Thread(target=self._cue, daemon=True).start()     # said while the work already starts
        filler = threading.Timer(FILLER_S, self._still_on_it)
        filler.daemon = True
        filler.start()
        try:
            said = self._do(task, ask=self._ask)
        except Exception as exc:  # noqa: BLE001 - one bad turn must not end the conversation
            said = f"That didn't work: {exc}"
        finally:
            filler.cancel()
        print(f"halo: {said}", flush=True)
        if not self._stop.is_set():
            self.speaker.say(said)
        self._listen_on()
        return said

    def _show_steps(self) -> None:
        """Under the orb: the step it is on right now ("Opening Notes", "Typing the list")."""
        shown = ""
        time.sleep(1.5)     # your words stay up a moment first
        while self.busy and not self._stop.is_set():
            step = str(pilot.STATE.get("status") or "")
            if step and step != shown and not self.speaker.speaking:
                shown = step
                cursor.send({"orb": "think", "status": tail(step, 60)})
            time.sleep(0.4)

    @property
    def listening(self) -> bool:
        return not self.busy and time.monotonic() <= self._open_until

    def words_so_far(self, text: str) -> None:
        """Your words on screen while you are still talking."""
        if self.listening and not self.speaker.speaking:
            cursor.send({"orb": "listen", "status": tail(_NAME.sub("", text) or text)})

    def mic_level(self, level: float) -> None:
        if self.listening:
            cursor.send({"level": round(level, 3)})

    def _cue(self) -> None:
        self.speaker.say("On it.")
        if self.busy:
            self._dip(False)    # your music comes back while it works

    def _still_on_it(self) -> None:
        if self.busy and not self._stop.is_set() and not self.speaker.speaking:
            self.speaker.say("Still on it.")
            self._dip(False)

    def _listen_on(self, status: str = "Still listening...") -> None:
        """A conversation: go on without the name for a while, the orb showing it is listening."""
        self._open_until = time.monotonic() + cfg.STAYS_S
        cursor.send({"orb": "listen", "status": status})
        self._dip(True)
        rest = threading.Timer(cfg.STAYS_S + LINGER_S, self._rest)
        rest.daemon = True
        rest.start()

    def _end(self) -> None:
        self._open_until = 0.0
        self._dip(False)
        cursor.send({"orb": "hide"})

    def _ask(self, question: str) -> bool:
        """Asked out loud, answered with a click: a voice in the room (or in a video) can't say yes for you."""
        threading.Thread(target=self.speaker.say, args=(question,), daemon=True).start()
        try:
            return cli.ask_user(question)
        finally:
            self.speaker.stop()

    def hear(self, text: str, clear: bool = True, owner: bool = True) -> None:
        """One sentence from the room. clear = said loudly, close to the Mac, not a TV or its own echo.
        owner = the voice it learned (--learn-voice); anyone else is ignored, stop words included."""
        if not owner:
            return
        named = _NAME.match(text)
        task = (text[named.end():] if named else text).strip()
        if self.busy:
            # its own voice leaks back while it talks: only your name or a clear voice counts then
            if not (named or clear):
                return
            if _STOP.fullmatch(text) or _STOP.fullmatch(task):
                self._stop.set()
                self.speaker.stop()
                cursor.send({"orb": "think", "status": "Stopping..."})
            elif task:
                pilot.HEARD.append(task)    # read on its next step, like a person adding a detail
                cursor.send({"orb": "think", "status": f"Got it: {task[:40]}"})
            return
        listening = time.monotonic() <= self._open_until
        if not named and not (listening and clear):
            return
        if _DONE.fullmatch(task) or _STOP.fullmatch(text):
            if listening or named:
                self._end()
            return
        if not task:
            self._listen_on("Listening...")
            threading.Thread(target=self.speaker.say, args=("Yes?",), daemon=True).start()
            return
        print(f"you: {task}", flush=True)
        self._stop.clear()
        self._open_until = 0.0
        self._job = threading.Thread(target=self.turn, args=(task,), daemon=True)
        self._job.start()

    def _rest(self) -> None:
        if not self.busy and time.monotonic() >= self._open_until:
            self._end()


def _files_ready() -> bool:
    need = voice.missing()
    if not need:
        return True
    print(f"Halo's voice needs a one-time download of about 350 MB into {cfg.VOICE_DIR} (Kokoro, Apache-2.0).")
    if not sys.stdin.isatty() or input("Download it now? [y/N] ").strip().lower() not in ("y", "yes"):
        return False
    for name in need:
        print("getting", name, flush=True)
        voice.fetch(name)
    return True


def learn_voice() -> int:
    """Teach Halo your voice: three sentences, read out loud. After that it takes orders only from you."""
    import sounddevice as sd
    from halo.voice import voice_id
    from halo.voice.ears import RATE, _mic
    if not voice_id.ensure_model():
        print("Could not download the voice model (26 MB). Check the internet and try again.")
        return 1
    clips = []
    for line in voice_id.LINES:
        for _ in range(3):
            input(f'Press Enter, then read this out loud (4 s):\n  "{line}"\n> ')
            clip = sd.rec(4 * RATE, samplerate=RATE, channels=1, dtype="int16", device=_mic())
            sd.wait()
            if voice_id.speech_seconds(clip[:, 0]) >= cfg.VOICE_ID_MIN_SPEECH_S:
                clips.append(clip[:, 0])
                print("  got it.")
                break
            print("  too quiet or too short, try again.")
        else:
            print("Not enough speech recorded. Nothing saved.")
            return 1
    voice_id.enroll(clips)
    print("Learned. Halo now takes orders only from your voice. Undo it with: halo talk --forget-voice")
    return 0


def main(typed: bool) -> int:
    try:
        import kokoro_onnx, sounddevice  # noqa: E401, F401
        if not typed:
            import faster_whisper  # noqa: F401
    except ImportError:
        print("The voice isn't installed yet. Run: .venv/bin/pip install -e '.[voice]'")
        return 1
    if not _files_ready():
        return 1
    cursor.build()
    room_mod.build()
    room = room_mod.Room()
    speaker = voice.Speaker()
    speaker.room = room
    talk = Talk(speaker, room=room)
    try:
        if typed:
            print("Type what to do. Ctrl-D ends it.")
            while True:
                if task := input("> ").strip():
                    talk.turn(task)
        from halo.voice.ears import Ears
        print("Loading the speech model (the first time it downloads about 480 MB)...", flush=True)
        ears = Ears()
        talk.speaker.echo = ears.echo
        print('Listening. Say "Halo", then what to do. "Stop" stops it. Ctrl-C ends it.', flush=True)
        for heard in ears.listen(lambda: talk.listening, talk.words_so_far, talk.mic_level):
            talk.hear(*heard)
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        room.set(False)
        cursor.send({"orb": "hide"})
    return 0
