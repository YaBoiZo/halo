"""Halo: a model that sees your Mac's screen and drives it with the real mouse and keyboard."""
import sys

__version__ = "1.0.0"
if sys.platform != "darwin":
    raise ImportError("Halo runs on macOS only.")
from halo import mac_win32

mac_win32.install()     # the hands were written against user32: this answers those calls with macOS APIs
