"""halo talk: say it, Halo does it and answers out loud. halo talk --type: the same with the keyboard."""
from __future__ import annotations

import re
import sys
import threading
import time

from halo import cli, config as cfg, cursor, killswitch
from halo.voice import speaker as voice

STAYS_S = 20.0      # after an answer you can go on without saying the name
_NAME = re.compile(r"^(?:(?:hey|hi|ok|okay|yo)[,. ]+)?(?:halo|hallo|hello|hey low)\b[,.!? ]*", re.I)
_STOP = re.compile(r"(?:(?:halo|hallo|hello|ok|okay|no|please)[,. ]+)*(?:stop|wait|cancel|quiet|be quiet|shut up|enough|"
                   r"hold on|never ?mind)(?:[,. ]+(?:it|that|now|please|halo))*[.! ]*", re.I)


class Talk:
    def __init__(self, speaker, do=None) -> None:  # noqa: ANN001
        self.speaker, self._do = speaker, do or cli.do
        self._stop = threading.Event()
        self._job: threading.Thread | None = None
        self._open_until = 0.0

    @property
    def busy(self) -> bool:
        return self._job is not None and self._job.is_alive()

    def turn(self, task: str) -> str:
        """One request from start to spoken answer."""
        killswitch.turn_stop.set(self._stop)
        cursor.send({"orb": "think", "status": "Working..."})
        try:
            said = self._do(task, ask=self._ask)
        except Exception as exc:  # noqa: BLE001 - one bad turn must not end the conversation
            said = f"That didn't work: {exc}"
        print(f"halo: {said}", flush=True)
        if not self._stop.is_set():
            self.speaker.say(said)
        self._open_until = time.monotonic() + STAYS_S
        cursor.send({"orb": "hide"})
        return said

    def _ask(self, question: str) -> bool:
        """Asked out loud, answered with a click: a voice in the room (or in a video) can't say yes for you."""
        threading.Thread(target=self.speaker.say, args=(question,), daemon=True).start()
        try:
            return cli.ask_user(question)
        finally:
            self.speaker.stop()

    def hear(self, text: str) -> None:
        if self.busy:
            if _STOP.fullmatch(text):
                self._stop.set()
                self.speaker.stop()
            return
        named = _NAME.match(text)
        if not named and time.monotonic() > self._open_until:
            return
        task = text[named.end():] if named else text
        if _STOP.fullmatch(text):
            self._open_until = 0.0
            cursor.send({"orb": "hide"})
            return
        if not task:
            self._open_until = time.monotonic() + STAYS_S
            cursor.send({"orb": "listen", "status": "Listening..."})
            threading.Timer(STAYS_S, self._rest).start()
            return
        print(f"you: {task}", flush=True)
        self._stop.clear()
        self._job = threading.Thread(target=self.turn, args=(task,), daemon=True)
        self._job.start()

    def _rest(self) -> None:
        if not self.busy and time.monotonic() >= self._open_until:
            cursor.send({"orb": "hide"})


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
    talk = Talk(voice.Speaker())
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
        for text in ears.listen():
            talk.hear(text)
    except (KeyboardInterrupt, EOFError):
        print()
    finally:
        cursor.send({"orb": "hide"})
    return 0
