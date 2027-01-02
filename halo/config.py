"""Settings, all from environment variables. No key is ever stored in this folder."""
import os
from pathlib import Path

# OPENAI_API_KEY set: the official API. Not set: the login the Codex CLI keeps on this Mac.
API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
API_URL = os.getenv("HALO_API_URL", "https://api.openai.com/v1").rstrip("/")
CODEX_AUTH = Path(os.getenv("HALO_CODEX_AUTH", "~/.codex/auth.json")).expanduser()

PILOT_MODEL = os.getenv("HALO_MODEL", "gpt-6.1-terra")
PILOT_EFFORT = os.getenv("HALO_EFFORT", "low")     # "none" picked submenus it could not steer and gave up
PILOT_TIER = os.getenv("HALO_TIER", "priority")     # ChatGPT's fast lane, uses more of your allowance; "" is the normal one
PILOT_IMAGES = os.getenv("HALO_IMAGES", "1") == "1"
PILOT_STEP_TIMEOUT_S = float(os.getenv("HALO_STEP_TIMEOUT_S", "25"))
SHOW_CURSOR = os.getenv("HALO_CURSOR", "1") == "1"

# halo talk (optional, needs the "voice" extra)
VOICE_DIR = Path(os.getenv("HALO_VOICE_DIR", "~/.halo/voice")).expanduser()
VOICE = os.getenv("HALO_VOICE", "af_heart")         # any Kokoro voice
VOICE_SPEED = float(os.getenv("HALO_VOICE_SPEED", "1.05"))
HEARING = os.getenv("HALO_HEARING", "small.en")     # any faster-whisper model

# short names -> the app's name in /Applications
HANDS_APPS = {"chrome": "Google Chrome", "notepad": "TextEdit", "calc": "Calculator", "code": "Visual Studio Code",
              "explorer": "Finder", "wt": "Terminal"}
