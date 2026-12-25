import threading

import pytest

np = pytest.importorskip("numpy")
from halo import cursor  # noqa: E402
from halo.voice import ears, speaker, talk  # noqa: E402


class Mute:
    echo = None

    def __init__(self):
        self.said, self.stopped = [], 0

    def say(self, text):
        self.said.append(text)

    def stop(self):
        self.stopped += 1


@pytest.fixture(autouse=True)
def orb(monkeypatch):
    sent = []
    monkeypatch.setattr(cursor, "send", sent.append)
    return sent


def make(do=lambda task, ask: f"did {task}"):
    return talk.Talk(Mute(), do)


def finish(t):
    t._job.join(3)


def test_only_answers_to_its_name_then_stays_open(orb):
    t = make()
    t.hear("open the door for grandma")
    assert t._job is None
    t.hear("Hey Halo, open Notes.")
    finish(t)
    assert t.speaker.said == ["did open Notes."]
    assert [m["orb"] for m in orb] == ["think", "hide"]
    t.hear("now close it")
    finish(t)
    assert t.speaker.said[-1] == "did now close it"


def test_stop_reaches_a_running_job_and_nothing_else_does():
    started, seen = threading.Event(), []

    def job(task, ask):
        started.set()
        t._stop.wait(3)
        seen.append(talk.killswitch.cancelled())
        return "Stopped."
    t = make(job)
    t.hear("Halo open Notes")
    started.wait(3)
    t.hear("the weather is nice")
    assert t.busy and not t._stop.is_set()
    t.hear("Stop.")
    finish(t)
    assert seen == [True] and t.speaker.stopped == 1 and t.speaker.said == []


def test_a_yes_out_loud_is_not_a_yes(monkeypatch):
    monkeypatch.setattr(talk.cli, "ask_user", lambda q: False)
    t = make(lambda task, ask: "sent" if ask("Send it?") else "left it")
    t.hear("Halo, send it")
    t.hear("yes")
    finish(t)
    assert t.speaker.said[-1] == "left it"


def test_a_failed_turn_does_not_end_the_conversation():
    def broken(task, ask):
        raise RuntimeError("no login")
    t = make(broken)
    assert "no login" in t.turn("open Notes")


def test_words_follow_the_sound():
    levels = [0.0] * 2 + [1.0] * 10 + [0.0] * 6 + [1.0] * 10
    marks = speaker.word_times("Hello there. All done", levels)
    assert [m[0] for m in marks] == ["Hello", "there.", "All", "done"]
    assert marks[0][1] == pytest.approx(0.1) and marks[2][1] == pytest.approx(0.9, abs=0.06)
    assert all(a[2] <= b[1] + 0.001 for a, b in zip(marks, marks[1:]))


def test_a_bad_download_is_thrown_away(monkeypatch, tmp_path):
    import io
    monkeypatch.setattr(speaker.cfg, "VOICE_DIR", tmp_path)
    monkeypatch.setattr(speaker.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"nope"))
    with pytest.raises(RuntimeError):
        speaker.fetch("voices-v1.0.bin")
    assert list(tmp_path.iterdir()) == []


def test_a_sentence_ends_at_the_pause_and_a_click_is_not_one():
    tone = (np.sin(np.arange(ears.CHUNK) * 2 * np.pi * 600 / ears.RATE) * 6000).astype(np.int16)
    hush = np.zeros(ears.CHUNK, np.int16)
    s = ears.Sentences()
    out = [s.feed(c) for c in [hush] * 5 + [tone] * 10 + [hush] * 14]
    assert sum(o is not None for o in out) == 1
    assert not any(o is not None for o in [s.feed(c) for c in [tone] + [hush] * 20])
