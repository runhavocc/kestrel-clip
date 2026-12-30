<p align="center"><img src="logo.png" width="120" alt="KestrelClip logo"></p>

# KestrelClip

![100% Open Source](https://img.shields.io/badge/100%25-Open%20Source-22d3ee) ![License: GPL v3](https://img.shields.io/badge/License-GPL%20v3-blue) ![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab) ![Platform: Windows 11](https://img.shields.io/badge/Platform-Windows%2011-0078d4) ![Downloads](https://img.shields.io/github/downloads/runhavocc/kestrel-clip/total?color=22d3ee&label=Downloads)

Open-source instant replay for Windows 11 with FFmpeg and NVENC.

<p align="center"><img src="demo.gif" width="960" alt="KestrelClip demo"></p>

**[Download Windows 64-bit `.exe` (No Python Required)](https://github.com/runhavocc/kestrel-clip/releases/latest)**

Extract the zip. To link the suite apps, extract every zip into the same parent folder. Needs an NVIDIA GPU. FFmpeg is downloaded on first use if you don't have it. The build is unsigned, so SmartScreen may warn: choose **More info**, then **Run anyway**.

![KestrelClip screenshot](screenshot.png)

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

## FAQ

### Why does Windows SmartScreen warn on the `.exe`?

The builds are unsigned. Code-signing certificates typically cost $100-300+ a year, and this is a free open-source project. SmartScreen warns about unsigned or little-known downloads; choose **More info**, then **Run anyway**. The full Python source code is in this repository, so you can read it or run the app from source instead.

## Why This vs. Paid/Bloated Apps

| | KestrelClip | Typical paid or account-based clipping app |
|---|---|---|
| Price | Free, no paid tier | Free tier or subscription |
| Account | None | Often required |
| Clips | Stay on your PC | Often tied to cloud upload |
| Telemetry | None | Common |
| Source code | Public, GPL v3 | Usually closed |
| GPU | NVIDIA required | Often supports more vendors |

The right-hand column describes common patterns, not any particular product.

## Part of the Kestrel Suite

| App | What it does | Windows build |
|---|---|---|
| [**Kestrel Launcher**](https://github.com/runhavocc/kestrel-launcher) | Game library that finds installed games and tracks playtime | [Download](https://github.com/runhavocc/kestrel-launcher/releases/latest) |
| [**Kestrel Hub**](https://github.com/runhavocc/kestrel-hub) | One window to launch, stop and theme the suite | [Download](https://github.com/runhavocc/kestrel-hub/releases/latest) |
| [**KestrelClip**](https://github.com/runhavocc/kestrel-clip) | Instant replay with FFmpeg and NVENC | [Download](https://github.com/runhavocc/kestrel-clip/releases/latest) |
| [**KestrelBoost**](https://github.com/runhavocc/kestrel-boost) | Process priority, power plan and RAM tool for gaming | [Download](https://github.com/runhavocc/kestrel-boost/releases/latest) |
| [**KestrelCut**](https://github.com/runhavocc/kestrel-cut) | Local AI prompt video editor | [Download](https://github.com/runhavocc/kestrel-cut/releases/latest) |
