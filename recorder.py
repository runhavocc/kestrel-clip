"""FFmpeg replay engine: capture, ring buffer, audio, save, thumbnails, trim, compress."""
import sys
import ctypes, io, re, shutil, subprocess, tempfile, threading, time, urllib.request, zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
CLIPS = ROOT / "clips"
NOWIN = subprocess.CREATE_NO_WINDOW
RATE, SEG = 48000, 2
AUDIO_DELAY = 0.1  # capture headroom inside the audio stream; save() shifts it back out
PRESETS = {f"{h}p {f} FPS - {m} Mbps": (h * 16 // 9, h, f, m) for h, f, m in (
    (1080, 60, 15), (1080, 60, 25), (1080, 60, 40), (1080, 120, 35), (1080, 120, 50), (720, 60, 8))}
URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


def ffmpeg():
    local = ROOT / "bin" / "ffmpeg.exe"
    found = str(local) if local.exists() else shutil.which("ffmpeg")
    if found:
        return found
    data = urllib.request.urlopen(URL, timeout=120).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if n.endswith("bin/ffmpeg.exe"))
        local.parent.mkdir(exist_ok=True)
        local.write_bytes(z.read(name))
    return str(local)


def run(*args):
    return subprocess.run([ffmpeg(), "-hide_banner", "-y", *map(str, args)], capture_output=True,
                          text=True, errors="replace", creationflags=NOWIN)


def must(*args):
    r = run(*args)
    if r.returncode:
        raise RuntimeError(r.stderr[-600:])


def video_source(w, h, fps):
    """First working (input args, output filter args): GPU ddagrab, CPU scale, then gdigrab."""
    dda = f"ddagrab=framerate={fps}:draw_mouse=1"
    u = ctypes.windll.user32
    u.SetProcessDPIAware()
    options = [(["-f", "lavfi", "-i", f"{dda},scale_d3d11={w}:{h}:format=nv12"], []),
               (["-f", "lavfi", "-i", f"{dda},hwdownload,format=bgra,scale={w}:{h},format=yuv420p"], []),
               (["-f", "gdigrab", "-framerate", str(fps), "-i", "desktop"],
                ["-vf", f"scale={w}:{h},format=yuv420p"])]
    if (u.GetSystemMetrics(0), u.GetSystemMetrics(1)) == (w, h):
        options.insert(0, (["-f", "lavfi", "-i", dda], []))
    errors = ""
    for inp, out in options:
        r = run(*inp, *out, "-frames:v", "10", "-c:v", "h264_nvenc", "-f", "null", "-")
        if not r.returncode:
            return inp, out
        errors = r.stderr[-600:]
    raise RuntimeError("No capture method works with NVENC:\n" + errors)


class Recorder:
    def __init__(self):
        self.proc = None
        self.stop_flag = threading.Event()
        self.volume = {"system": 1.0, "mic": 0.0}
        self.audio_error = ""
        self.device = {"system": "", "mic": ""}  # "" follows the Windows default

    @property
    def running(self):
        return bool(self.proc and self.proc.poll() is None)

    def start(self, preset, seconds, codec="h264_nvenc"):
        w, h, fps, mbps = PRESETS[preset]
        self.seconds = seconds
        inp, out = video_source(w, h, fps)
        self.method = "gdigrab" if "gdigrab" in inp else "ddagrab"
        self.ring = Path(tempfile.mkdtemp(prefix="kclip_"))
        args = [ffmpeg(), "-hide_banner", "-y", *inp,
                "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0",
                *out, "-c:v", codec, "-preset", "p4", "-tune", "ll", "-b:v", f"{mbps}M",
                "-maxrate", f"{mbps}M", "-bufsize", f"{mbps * 2}M", "-rc", "vbr", "-cq", "20",
                # constant frame rate, one IDR per second so segments split cleanly
                "-fps_mode", "cfr", "-r", str(fps), "-g", str(fps), "-keyint_min", str(fps),
                "-sc_threshold", "0", "-no-scenecut", "1", "-forced-idr", "1",
                "-force_key_frames", "expr:gte(t,n_forced)", "-c:a", "aac", "-b:a", "192k", "-f", "segment",
                "-segment_time", str(SEG), "-segment_wrap", str(seconds // SEG + 4), str(self.ring / "s%03d.ts")]
        with open(self.ring / "ffmpeg.log", "wb") as log:
            self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=log,
                                         creationflags=NOWIN | subprocess.ABOVE_NORMAL_PRIORITY_CLASS)
        self.stop_flag = threading.Event()
        threading.Thread(target=self._audio, args=(self.stop_flag, self.proc.stdin), daemon=True).start()

    def _audio(self, stop, pipe):
        """Mix loopback + mic on a wall clock, padding silence so audio never stalls video."""
        buffers = {"system": bytearray(), "mic": bytearray()}
        start, sent = time.perf_counter(), 0

        def pump(kind):
            try:
                ctypes.windll.ole32.CoInitialize(None)
                import soundcard as sc
                default = sc.default_speaker() if kind == "system" else sc.default_microphone()
                loop = kind == "system"
                try:
                    dev = sc.get_microphone(self.device[kind] or default.id, include_loopback=loop)
                except IndexError:  # saved device is unplugged
                    dev = sc.get_microphone(default.id, include_loopback=loop)
                with dev.recorder(RATE, channels=2, blocksize=960) as r:
                    first = True
                    while not stop.is_set():
                        data = r.record(960).astype("float32").tobytes()
                        if first:  # place the first samples AUDIO_DELAY after their capture time
                            lead = int((time.perf_counter() - start + AUDIO_DELAY) * RATE) - 960 - sent
                            buffers[kind] += bytes(max(lead, 0) * 8)
                            first = False
                        buffers[kind] += data
            except Exception as e:
                self.audio_error = f"{kind} audio: {e}"

        threading.Thread(target=pump, args=("system",), daemon=True).start()
        if self.volume["mic"] > 0:
            threading.Thread(target=pump, args=("mic",), daemon=True).start()
        import numpy as np
        try:
            while not stop.is_set():
                time.sleep(0.02)
                # never feed FFmpeg late audio: it holds back ddagrab to wait, which freezes frames
                n = int((time.perf_counter() - start) * RATE) - sent
                if n <= 0:
                    continue
                mix = np.zeros(n * 2, "float32")
                for kind, buf in buffers.items():
                    if len(buf) > (n + RATE // 2) * 8:  # drop backlog so it can't drift
                        del buf[:len(buf) - n * 8]
                    a = np.frombuffer(bytes(buf[:n * 8]), "float32")
                    del buf[:n * 8]
                    mix[:a.size] += a * self.volume[kind]
                pipe.write(np.clip(mix, -1, 1).tobytes())
                sent += n
        except (OSError, ValueError):
            pass

    def stop(self):
        self.stop_flag.set()
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc = None
            shutil.rmtree(self.ring, ignore_errors=True)

    def log(self):
        return (self.ring / "ffmpeg.log").read_text(errors="replace")[-800:]

    def save(self, title, seconds=None):
        """Join the newest segments and keep the last N seconds, without stopping capture."""
        seconds = seconds or self.seconds
        segs = sorted(self.ring.glob("s*.ts"), key=lambda p: p.stat().st_mtime_ns)
        segs = segs[-(seconds // SEG + 2):]
        if not segs:
            raise RuntimeError("Nothing buffered yet")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for s in segs:  # copy first: the ring keeps overwriting
                shutil.copy2(s, tmp / s.name)
            (tmp / "list.txt").write_text("".join(f"file '{s.name}'\n" for s in segs))
            join = ["-fflags", "+genpts", "-f", "concat", "-safe", "0", "-i", tmp / "list.txt"]
            must(*join, "-itsoffset", -AUDIO_DELAY, *join, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                 "-avoid_negative_ts", "make_zero", tmp / "all.mp4")
            CLIPS.mkdir(exist_ok=True)
            name = re.sub(r'[\\/:*?"<>|]+', "", title).strip()[:60] or "Desktop"
            out = CLIPS / f"{name}_{datetime.now():%Y-%m-%d_%H-%M-%S}.mp4"
            must("-fflags", "+genpts", "-sseof", f"-{seconds}", "-i", tmp / "all.mp4", "-c", "copy",
                 "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", out)
        thumbnail(out)
        return out


def audio_devices():
    """Listed on a side thread so soundcard's COM setup doesn't clash with Qt's."""
    found = {"system": [], "mic": []}

    def work():
        ctypes.windll.ole32.CoInitialize(None)
        import soundcard as sc
        found["system"] = [(d.name, d.id) for d in sc.all_speakers()]
        found["mic"] = [(d.name, d.id) for d in sc.all_microphones()]

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(10)
    return found


def window_title():
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    buf = ctypes.create_unicode_buffer(256)
    u.GetWindowTextW(u.GetForegroundWindow(), buf, 256)
    return buf.value


def info(path):
    """(duration seconds, 'WxH', fps) parsed from ffmpeg, so ffprobe isn't needed."""
    text = run("-i", path).stderr
    d = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    v = re.search(r"Video:.*?(\d{3,5}x\d{3,5}).*?([\d.]+) fps", text)
    secs = int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]) if d else 0
    return secs, v[1] if v else "?", round(float(v[2])) if v else 0


def thumbnail(clip):
    jpg = clip.with_suffix(".jpg")
    if not jpg.exists():
        run("-ss", "1", "-i", clip, "-frames:v", "1", "-vf", "scale=320:-2", jpg)
    return jpg


def trim(clip, a, b):
    out = clip.with_name(f"{clip.stem}_trim_{datetime.now():%H%M%S}.mp4")
    must("-ss", a, "-i", clip, "-t", b - a, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "19", "-c:a", "aac", out)
    thumbnail(out)
    return out


def compress(clip, megabytes):
    """Two-pass x264 aimed just under the size limit."""
    out = clip.with_name(f"{clip.stem}_discord.mp4")
    total = megabytes * 1024 * 1024 * 8 * 0.94 / max(info(clip)[0], 1)
    video = int(min(total - 128_000, 50_000_000))
    if video < 100_000:
        raise RuntimeError("Clip is too long for that size; trim it first")
    scale = ["-vf", "scale=-2:'min(720,ih)'"] if video < 6_000_000 else []
    with tempfile.TemporaryDirectory() as tmp:
        common = ["-i", clip, *scale, "-c:v", "libx264", "-preset", "medium", "-b:v", video,
                  "-pix_fmt", "yuv420p", "-passlogfile", Path(tmp) / "p"]
        must(*common, "-pass", "1", "-an", "-f", "null", "NUL")
        must(*common, "-pass", "2", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", out)
    thumbnail(out)
    return out
