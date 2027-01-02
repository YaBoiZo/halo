# Halo

Tell your Mac what to do in plain words. Halo looks at the screen, then works the real mouse and keyboard, in any app.

```bash
halo "open Calculator and add 12 and 30"
halo "put Chrome on the left half and close the calculator"
halo "write down the total on this invoice in a new note"
```

It can also talk: say "Halo, open Notes", and an orb shows it listening, thinking and speaking while it works and answers out loud.

It is my own take on the idea behind OpenAI's Skydive, built from open source parts. It is not made by, affiliated with or a copy of OpenAI's app, and none of their code is in here.

## Install

Easiest: open Claude Code (or any coding agent) and say

> Install https://github.com/YaBoiZo/halo and add it to my setup. Follow AGENTS.md.

By hand, on a Mac with Python 3.11+ and Apple's command line tools (`xcode-select --install`):

```bash
git clone https://github.com/YaBoiZo/halo && cd halo
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/halo check
```

`halo check` names anything macOS still needs you to switch on: Accessibility, Input Monitoring and Screen Recording.

## The model

Halo can use screenshots with a vision model, or accessibility controls with a text model. It uses the first of these it finds:

| You have | Halo uses | Cost |
|---|---|---|
| `OPENAI_API_KEY` set | the official OpenAI API | billed per use |
| the Codex CLI signed in (`codex login`) | your ChatGPT plan | counts against your plan's limits |

OpenAI doesn't document the second way for other apps, so it could stop working, and it's on you to check it fits your plan's terms.
The default model is `gpt-6.1-terra`. Change it with `HALO_MODEL`, or point `HALO_API_URL` at a server that speaks the Responses API. Set `HALO_IMAGES=0` for a text-only local model; Halo will use accessibility controls without screenshots. Explicit requests separated by `. Then` run in order, with each result passed to the next step. No key is stored in this folder.

## Talk to it

```bash
.venv/bin/pip install -e '.[voice]'
.venv/bin/halo talk           # say "Halo", then what to do
.venv/bin/halo talk --type    # type instead, it still answers out loud
```

- Your microphone audio stays on your Mac. The words you say to Halo go to the model, the same as typed ones.
- The first start asks before it downloads the voice (about 350 MB), then gets the speech model (about 480 MB).
- A whole request ("open Notes.") is acted on a third of a second after you stop; a half one ("write an email to, uh...") waits for the rest.
- It says "On it." right away and starts answering after its first sentence is ready, not after the whole reply.
- The orb stays up while you talk, with live captions: your words as you say them, what you asked and the step it is on while it works, its own words as it speaks, then Still listening. For 15 seconds after an answer you can go on without saying "Halo". "Thanks" or "that's all" ends it.
- Music and videos dip while Halo listens or talks and come back while it works. macOS asks once to let it reach other apps' sound; say no and nothing dips. `HALO_DUCK=1` turns it off.
- Say "stop" to stop it, even while it talks. While it works, only a clear voice close to the Mac counts, so a video or its own echo can't cancel it. Anything else you say then ("make it short") is passed to the job.
- `halo talk --learn-voice` teaches it your voice (three sentences, a 26 MB model). After that it takes orders only from you. `--forget-voice` undoes it.
- When something needs a yes, it asks out loud but waits for your click. A voice in the room can't approve anything.
- macOS asks for the Microphone once. Pick one with `HALO_MIC` (part of its name). Change the voice with `HALO_VOICE`.
- It stops if you move the mouse while it works. On a laptop, keep your hands off the trackpad until it's done.

## Add it to your agent

Halo is an MCP server with one main tool, `use_mac`:

```bash
claude mcp add halo -- /full/path/to/halo/.venv/bin/halo mcp
```

Or from Python: `from halo.cli import do; print(do("open Notes"))`

## How it works

1. It takes a picture of every display and reads the names of the controls in the front window.
2. The model answers in short commands, one per line (`click "Save" 1:640,360`). Each line runs the moment it is written.
3. Halo checks that the screen really changed. It only asks the model again when it has to.
4. It can read a whole page, remember facts, and carry them into another app.

## Safety

- **Press Esc three times**, or grab the mouse between its steps, and it stops.
- Buttons and shortcuts that look like sending, buying, installing or deleting for good wait for your click on a macOS box. This goes by the button's name, so it is a safety net, not a guarantee.
- It never types into password fields, and sends no picture while one shows in the front window or when the front window looks like a bank or sign-in page.
- Text on a page is treated as data, not orders. No model is perfect at this, so watch it on pages you don't trust.
- **Pictures of your screen go to the model provider you chose.** Close what you don't want sent.

## What it can't do

- macOS only.
- It looks once per step. Skydive watches live video, so it reacts faster.
- English only when you talk to it, and it answers to anyone who says its name.
- It uses your real pointer, so you can't work on something else while it runs.

## Test it

```bash
.venv/bin/pip install -e '.[dev]' && .venv/bin/pytest
.venv/bin/python bench.py 1 "" results.jsonl     # 12 tasks on a fake Mac, uses your model allowance
```

On 2026-12-25 it got 36 of 36 on that benchmark with `gpt-6.1-terra` (3 rounds). The apps are fake and no pictures are used, so this measures the thinking, not real clicking.

## Credits

Built on [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) (Apache-2.0) with ideas from [Freefall](https://github.com/walidboulanouar/freefall) (MIT). See [THIRD_PARTY.md](THIRD_PARTY.md). Halo itself is Apache-2.0.
