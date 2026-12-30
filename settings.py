"""Load and save settings.json."""
import sys
import json
import os
from pathlib import Path

PATH = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent / "settings.json"
DEFAULTS = {"hotkey": "Alt+F10", "seconds": 30, "preset": "1080p 60 FPS - 25 Mbps", "codec": "h264_nvenc",
            "system_device": "", "mic_device": "", "system_volume": 100, "mic_volume": 0, "autostart": False}


def load():
    """Missing, broken or wrong-type values fall back to the defaults."""
    try:
        data = json.loads(PATH.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {k: data[k] if type(data.get(k)) is type(v) else v for k, v in DEFAULTS.items()}


def save(data):
    temp = PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(temp, PATH)
