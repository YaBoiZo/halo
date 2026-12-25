# For the coding agent installing Halo

Goal: Halo works on this Mac and the user's own agent can call it. Do the steps in order. Don't skip the permission step.

1. Check: macOS, Python 3.11+, and `swiftc --version` works. No Swift: ask the user to run `xcode-select --install`. (Halo still works without it, only its on-screen cursor is missing.)
2. Clone to a folder that will stay, then `python3 -m venv .venv && .venv/bin/pip install -e .`
3. Model login. If `OPENAI_API_KEY` is set or `~/.codex/auth.json` exists, there is nothing to do. Otherwise ask the user which they want. Never ask them to paste a key into the chat, and never write one into this repo.
4. Run `.venv/bin/halo check`. It lists the macOS permissions that are off. **Only the user can switch those on.** They belong to the app that runs Halo (Terminal, iTerm, Claude). That app must be restarted after.
5. Connect it:
   - Claude Code: `claude mcp add halo -- <full path>/.venv/bin/halo mcp`
   - Another MCP client: command `<full path>/.venv/bin/halo`, argument `mcp`
   - Their own Python agent: `from halo.cli import do`, then `do("open Notes")`. It blocks until the job is over and returns one short text. Run it in a thread in async code.
6. Prove it: tell the user the pointer will move, then run `.venv/bin/halo "open Calculator and add 12 and 30"`. Expect an answer with 42.

7. Optional, if they want to talk to it: `.venv/bin/pip install -e '.[voice]'`, then the user runs `.venv/bin/halo talk` in their own terminal. It asks before downloading the voice.

## Rules when you call Halo

- Only for something the user asked for. Pass their request whole, in plain words. Don't split it into clicks.
- One job at a time. It uses the real pointer.
- When Halo asks for a yes, a macOS box appears. Only the user may answer. Never click it, script it or work around it.
- Don't remove or loosen the checks in `halo/desktop.py` (`_RISKY`, `must_ask`), `halo/privacy.py` or `halo/killswitch.py` unless the user asks for exactly that.

## Map

| file | what it does |
|---|---|
| `halo/cli.py` | the `halo` command, the readiness check, the yes box |
| `halo/mcp_server.py` | Halo as a tool for agents |
| `halo/pilot.py` | the loop: look, ask the model, run each command, check |
| `halo/desktop.py` | clicking, typing, pictures, what needs a yes |
| `halo/mac_ui.py`, `halo/mac_win32.py` | macOS accessibility, windows and input |
| `halo/model.py`, `halo/config.py` | the model connection and the settings |
| `halo/voice/` | optional: hearing, speaking, the conversation |
| `cursor_mac/` | the on-screen cursor, orb and captions (Swift + Metal) |

Settings (environment): `HALO_MODEL`, `HALO_EFFORT`, `HALO_TIER` (`priority` is faster and uses more), `HALO_API_URL`, `HALO_CURSOR=0` (no cursor), `HALO_CAPTURE=1` (the cursor and orb show up in screen recordings), `HALO_VOICE`, `HALO_VOICE_DIR`, `HALO_HEARING`.
