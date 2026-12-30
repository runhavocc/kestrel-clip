"""FFmpeg replay engine: capture, ring buffer, audio, save, thumbnails, trim, compress."""
import sys
import ctypes, io, queue, re, shutil, socket, subprocess, tempfile, threading, time, urllib.request, zipfile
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
    """Fallback without dxcam. First working (input args, output filter args): ddagrab, then gdigrab."""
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


class CURSORINFO(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("handle", ctypes.c_void_p), ("pos", wintypes.POINT)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("icon", wintypes.BOOL), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
                ("mask", ctypes.c_void_p), ("color", ctypes.c_void_p)]


def cursor_painter():
    """Desktop Duplication frames have no mouse pointer: returns frame -> frame with it drawn on."""
    import numpy as np
    user, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    H, I = ctypes.c_void_p, ctypes.c_int
    for fn, res, args in (
            (user.GetCursorInfo, I, [H]), (user.GetIconInfo, I, [H, H]),
            (user.DrawIconEx, I, [H, I, I, H, I, I, I, H, I]), (gdi.GetObjectW, I, [H, I, H]),
            (gdi.CreateCompatibleDC, H, [H]), (gdi.CreateDIBSection, H, [H, H, I, H, H, I]),
            (gdi.SelectObject, H, [H, H]), (gdi.DeleteObject, I, [H]), (gdi.DeleteDC, I, [H])):
        fn.restype, fn.argtypes = res, args
    shapes = {}

    def load(handle):
        info = ICONINFO()
        if not user.GetIconInfo(handle, ctypes.byref(info)):
            return None
        bitmap = (ctypes.c_long * 8)()  # BITMAP: type, width, height, ...
        gdi.GetObjectW(info.mask, ctypes.sizeof(bitmap), bitmap)
        w, h = bitmap[1], bitmap[2] if info.color else bitmap[2] // 2
        header = (ctypes.c_uint32 * 10)(40, w, -h & 0xFFFFFFFF, 1 | 32 << 16)  # top-down 32-bit
        bits = ctypes.c_void_p()
        dc = gdi.CreateCompatibleDC(None)
        dib = gdi.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0)
        old = gdi.SelectObject(dc, dib)
        renders = []
        for fill in (0, 255):  # drawn over black and over white to recover transparency
            ctypes.memset(bits, fill, w * h * 4)
            user.DrawIconEx(dc, 0, 0, handle, w, h, 0, None, 3)
            gdi.GdiFlush()
            pixels = ctypes.cast(bits, ctypes.POINTER(ctypes.c_ubyte))
            renders.append(np.ctypeslib.as_array(pixels, (h, w, 4))[..., :3].astype(np.int16))
        gdi.SelectObject(dc, old)
        for obj in (dib, info.mask, info.color):
            if obj:
                gdi.DeleteObject(obj)
        gdi.DeleteDC(dc)
        black, white = renders
        keep = white - black  # how much of the screen shows through
        return (info.x, info.y, black.astype(np.uint16), np.clip(keep, 0, 255).astype(np.uint16),
                (keep < 0).any(axis=2))  # pixels that invert what is under them (text I-beam)

    def paint(frame):
        cursor = CURSORINFO(size=ctypes.sizeof(CURSORINFO))
        if not user.GetCursorInfo(ctypes.byref(cursor)) or not cursor.flags & 1:  # hidden in most games
            return frame
        if cursor.handle not in shapes:
            shapes[cursor.handle] = load(cursor.handle)
        if not shapes[cursor.handle]:
            return frame
        hot_x, hot_y, color, keep, invert = shapes[cursor.handle]
        x, y = cursor.pos.x - hot_x, cursor.pos.y - hot_y
        h, w = invert.shape
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + w, frame.shape[1]), min(y + h, frame.shape[0])
        if x0 >= x1 or y0 >= y1:
            return frame
        frame = frame.copy()
        area = frame[y0:y1, x0:x1, :3]
        cut = slice(y0 - y, y1 - y), slice(x0 - x, x1 - x)
        mixed = np.minimum(color[cut] + area * keep[cut] // 255, 255)
        area[...] = np.where(invert[cut][..., None], 255 - area, mixed)
        return frame

    return paint


def accept_audio(server):
    """Wait for FFmpeg to open the audio input; returns the function that writes to it."""
    with server:
        server.settimeout(30)
        conn = server.accept()[0]
    conn.settimeout(None)
    return conn.sendall


class Recorder:
    def __init__(self):
        self.proc = None
        self.stop_flag, self.go = threading.Event(), threading.Event()
        self.threads, self.capture_error, self.t0 = [], "", 0.0
        self.volume = {"system": 1.0, "mic": 0.0}
        self.audio_error = ""
        self.device = {"system": "", "mic": ""}  # "" follows the Windows default

    @property
    def running(self):
        return bool(self.proc and self.proc.poll() is None)

    def _spawn(self, target, *args):
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        self.threads.append(thread)

    def start(self, preset, seconds, codec="h264_nvenc"):
        try:
            self._start(preset, seconds, codec)
        except Exception:
            self.stop()  # release the display if FFmpeg never started
            raise

    def _start(self, preset, seconds, codec):
        w, h, fps, mbps = PRESETS[preset]
        self.seconds = seconds
        self.stop_flag, self.go = threading.Event(), threading.Event()
        self.threads, self.capture_error = [], ""
        ctypes.windll.user32.SetProcessDPIAware()
        frames, ready = queue.Queue(maxsize=fps // 2), queue.Queue()
        self._spawn(self._video, self.stop_flag, self.go, ready, frames, fps)
        try:
            size = ready.get(timeout=15)
        except queue.Empty:
            size = None
        own = isinstance(size, tuple)
        if own:  # frames come from our own wall-clock ticker
            inp = ["-probesize", "32", "-analyzeduration", "0", "-f", "rawvideo", "-pix_fmt", "bgra",
                   "-s", "%dx%d" % size, "-r", str(fps), "-i", "-"]
            out = [] if size == (w, h) else ["-vf", f"scale={w}:{h},format=yuv420p"]
            self.method = "dxcam"
        else:  # dxcam missing or unable to start: let FFmpeg capture
            self.stop_flag.set()
            self.go.set()
            self.stop_flag, self.threads = threading.Event(), []
            inp, out = video_source(w, h, fps)
            self.method = "gdigrab" if "gdigrab" in inp else "ddagrab"
        self.ring = Path(tempfile.mkdtemp(prefix="kclip_"))
        server = socket.create_server(("127.0.0.1", 0))  # audio goes over loopback; stdin is for video
        args = [ffmpeg(), "-hide_banner", "-y", *inp, "-probesize", "32", "-analyzeduration", "0",
                "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", f"tcp://127.0.0.1:{server.getsockname()[1]}",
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
        self.t0 = time.perf_counter()  # video and audio share this clock
        if own:
            self._spawn(self._write, self.stop_flag, frames, self.proc.stdin)
            self.go.set()
        self._spawn(self._audio, self.stop_flag, server, not own)

    def _video(self, stop, go, ready, frames, fps):
        """Queue one BGRA frame per tick of a wall clock, read through dxcam (Desktop Duplication).

        Paced much more evenly than FFmpeg's ddagrab source in frame-timestamp tests at 180 Hz.
        """
        try:
            ctypes.windll.ole32.CoInitialize(None)
            import dxcam
            import numpy as np
            camera = dxcam.create(output_color="BGRA")
            paint = cursor_painter()
        except Exception as e:
            ready.put(e)
            return
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentThread.restype = ctypes.c_void_p
        kernel.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        kernel.SetThreadPriority(kernel.GetCurrentThread(), 2)  # keep ticking while a game is busy
        w, h = camera.width, camera.height
        ready.put((w, h))
        n = 0
        try:
            go.wait()
            camera.start(target_fps=fps, video_mode=True)  # dxcam's high-resolution timer sets the pace
            while not stop.is_set():
                shot = camera.get_latest_frame()
                if shot is None:
                    raise RuntimeError("dxcam stopped capturing")
                behind = (time.perf_counter() - self.t0) * fps - n
                if behind > 2 * fps:  # stalled (PC slept, screen locked): move the clock, audio follows
                    self.t0 += behind / fps
                    behind = 1
                if behind < -1:  # ahead of the audio clock: skip this frame
                    continue
                frame = paint(shot)
                if frame.shape[:2] != (h, w):  # display mode changed: keep the pipe's frame size
                    frame = frame[np.arange(h) * frame.shape[0] // h][:, np.arange(w) * frame.shape[1] // w]
                for _ in range(int(behind) if behind > 2 else 1):  # repeat only to make up real lag
                    while not stop.is_set():
                        try:
                            frames.put(frame, timeout=0.2)
                            break
                        except queue.Full:
                            pass
                    n += 1
        except Exception as e:
            self.capture_error = f"Screen capture failed: {e!r}"
            if self.proc:
                self.proc.terminate()  # so the app notices and shows the error
        finally:
            camera.release()

    def _write(self, stop, frames, pipe):
        """Separate from the ticker, so a busy encoder never delays when a frame is sampled."""
        try:
            while not stop.is_set():
                try:
                    pipe.write(frames.get(timeout=0.2))
                    pipe.flush()
                except queue.Empty:
                    pass
        except (OSError, ValueError):
            pass

    def _audio(self, stop, server, clock_from_connect):
        """Mix loopback + mic on a wall clock, padding silence so audio never stalls video."""
        try:
            write = accept_audio(server)
        except OSError:
            return
        if clock_from_connect:  # FFmpeg opens audio only once ddagrab is already capturing
            self.t0 = time.perf_counter()
        buffers = {"system": bytearray(), "mic": bytearray()}
        sent = 0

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
                            lead = int((time.perf_counter() - self.t0 + AUDIO_DELAY) * RATE) - 960 - sent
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
                # never feed FFmpeg late audio: it holds back video to wait, which freezes frames
                n = int((time.perf_counter() - self.t0) * RATE) - sent
                if n <= 0:
                    continue
                mix = np.zeros(n * 2, "float32")
                for kind, buf in buffers.items():
                    if len(buf) > (n + RATE // 2) * 8:  # drop backlog so it can't drift
                        del buf[:len(buf) - n * 8]
                    a = np.frombuffer(bytes(buf[:n * 8]), "float32")
                    del buf[:n * 8]
                    mix[:a.size] += a * self.volume[kind]
                write(np.clip(mix, -1, 1).tobytes())
                sent += n
        except (OSError, ValueError):
            pass

    def stop(self):
        self.stop_flag.set()
        self.go.set()
        if self.proc:
            self.proc.terminate()
            self.proc.wait(5)
        for thread in self.threads:  # lets dxcam release the display before the next start
            thread.join(2)
        self.threads = []
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            self.proc = None
            shutil.rmtree(self.ring, ignore_errors=True)

    def log(self):
        return self.capture_error or (self.ring / "ffmpeg.log").read_text(errors="replace")[-800:]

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
