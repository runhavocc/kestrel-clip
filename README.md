<p align="center"><img src="logo.png" width="120" alt="KestrelClip logo"></p>

# KestrelClip

![100% Open Source](https://img.shields.io/badge/100%25-Open%20Source-22d3ee) ![License: GPL v3](https://img.shields.io/badge/License-GPL%20v3-blue) ![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab) ![Platform: Windows 11](https://img.shields.io/badge/Platform-Windows%2011-0078d4)

Open-source instant replay for Windows 11 with FFmpeg and NVENC.

![KestrelClip screenshot](screenshot.png)

## Download (no Python needed)
Get the Windows 64-bit `.zip` from the [latest release](https://github.com/runhavocc/kestrel-clip/releases/latest) and extract it. Keep the Kestrel app folders side by side so they can find each other.

## Install from source
Requires Windows 11, Python 3.10+.

    git clone https://github.com/runhavocc/kestrel-clip.git KestrelClip
    cd KestrelClip
    pip install -r requirements.txt
    launch.bat

Keep the folder name `KestrelClip`: the suite apps find each other as sibling folders.

Open-source instant replay for Windows 11: FFmpeg + NVENC, no telemetry, no account.


- Press **Start Replay Buffer**, then **Alt+F10** to save the last 15-60 s into `clips/`.
- Trim, compress for Discord, or copy the file from the clip viewer.
- Settings are saved to `settings.json` as you change them.
- Needs an NVIDIA GPU. If `ffmpeg` is not found, a release build is downloaded to `bin/`.
- The ring buffer is 2 s segments in `%TEMP%`, so it does write to disk while running.
- Captures the primary monitor. Game and mic audio are mixed into one track; set volumes before starting to include the mic.

License: GPL-3.0.
