"""cam: the desk camera for tsukue-sensei, all on QNX.

Runs our own UVC driver (native/usbcam, libusbdi) in watch mode: 320x240 YUYV frames are
compared block by block and every 0.5 s usbcam prints how much of the picture moved.
That movement is the "is the child working?" signal for watch.py (same packets the
micro:bit / fake sensor sent): active=True while hands and pencil move.

On "snap" (UDP CAM_PORT, sent by the web UI's hint/review buttons or by watch.py on a stall)
the watcher is paused, one 1920x1080 JPEG of the notebook is taken, and the request is
passed on to ai_bridge, which sends the photo to the AI teacher.
"""
import json, os, select, signal, subprocess, time
from common import listen, send, event, cfg, possessed, CAM_PORT, WATCH_PORT, AI_PORT

D = "/data/tsukue"
USBCAM = f"{D}/usbcam"
PHOTO = cfg("NOTE_IMAGE", f"{D}/cam/latest.jpg")
ACTIVE = int(cfg("CAM_ACTIVE", 8))         # per-mille of the picture that must move to count as "working"
DARK = int(cfg("CAM_DARK", 25))            # mean brightness below this: lens covered or lights off
SNAP_FRAME = str(cfg("CAM_SNAP_FRAME", 1))  # MJPEG frame index (1 = 1920x1080 on the desk camera)

LIVE = cfg("CAM_LIVE", "/dev/shmem/tsukue_live.jpg")   # 憑依モード: newest frame for the parent's phone
LIVE_FPS = str(cfg("CAM_LIVE_FPS", 3))     # JPEG stills while possessed (snaps + MJPEG fallback)
RTC = f"{D}/tsukue_rtc"                      # native WebRTC sender (H.264 over DTLS-SRTP), WHEP on :5709
RTC_FPS = str(cfg("RTC_FPS", 15))
RTC_KBPS = str(cfg("RTC_KBPS", 700))
MJPEG_FRAME = str(cfg("CAM_LIVE_FRAME", 3))   # MJPEG frame index for the live view (3 = 640x480 on the desk camera)
mode = "watch"                               # "watch" (motion, YUYV) or "live" (MJPEG for the parent)
last_size, last_check = 0, 0.0

os.makedirs(os.path.dirname(PHOTO), exist_ok=True)
s = listen(CAM_PORT)
watcher = None
last_summary, moved, quiet = time.time(), 0, 0

def start_watch():
    global watcher
    if mode == "watch":
        watcher = subprocess.Popen([USBCAM, "-w"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, bufsize=1, start_new_session=True)
    else:   # 憑依: raw YUY2 → tsukue_rtc (WebRTC + JPEG stills + the same "M" motion lines)
        cmd = (f"{USBCAM} -Y -r {RTC_FPS} -f {MJPEG_FRAME} | "
               f"{RTC} -v -l 127.0.0.1 -p 5709 -r {RTC_FPS} -b {RTC_KBPS} -J {LIVE} -j {LIVE_FPS}")
        watcher = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=open("/tmp/tsukue_rtc.log", "a"),
                                   text=True, bufsize=1, start_new_session=True)
    event("cam", "cam_watch_start", pid=watcher.pid, mode=mode)

def stop_watch():
    global watcher
    if watcher and watcher.poll() is None:
        try:
            os.killpg(watcher.pid, signal.SIGTERM)  # the whole pipeline (usbcam | tsukue_rtc)
        except OSError:
            watcher.send_signal(signal.SIGTERM)
        try:
            watcher.wait(3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(watcher.pid, signal.SIGKILL)
            except OSError:
                watcher.kill()
            watcher.wait()
    watcher = None

def snap(req):
    if mode == "live":                       # the parent is watching: use the live frame, don't stop the view
        try:
            with open(LIVE, "rb") as a, open(PHOTO + ".tmp", "wb") as b:
                b.write(a.read())
            os.replace(PHOTO + ".tmp", PHOTO)
            event("cam", "note_photo", ok=True, sec=0, bytes=os.path.getsize(PHOTO), err="live frame")
        except OSError as e:
            event("cam", "note_photo", ok=False, sec=0, bytes=0, err=str(e))
        if req.get("then"):
            send(AI_PORT, req["then"], reason=req.get("reason", "button"))
        return
    stop_watch()
    time.sleep(0.3)                          # let the driver let go of the camera
    t0 = time.time()
    r = subprocess.run([USBCAM, "-f", SNAP_FRAME, "-s", "8", "-t", "8", "-o", PHOTO],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    ok = r.returncode == 0 and os.path.exists(PHOTO)
    event("cam", "note_photo", ok=ok, sec=round(time.time() - t0, 2),
          bytes=os.path.getsize(PHOTO) if ok else 0, err=r.stderr.strip()[-120:] if not ok else "")
    start_watch()
    then = req.get("then")
    if then:                                 # hint / review: ai_bridge picks up the fresh photo
        send(AI_PORT, then, reason=req.get("reason", "button"))

event("cam", "cam_start", pid=os.getpid(), active_permille=ACTIVE)
start_watch()
while True:
    fds = [s] + ([watcher.stdout] if watcher else [])
    r, _, _ = select.select(fds, [], [], 1.0)
    if s in r:
        data, _ = s.recvfrom(4096)
        try:
            m = json.loads(data)
        except ValueError:
            continue
        if m.get("kind") == "snap":
            snap(m)
            continue
    if time.time() - last_check >= 1.0:      # 憑依モード started/ended? switch the camera
        last_check = time.time()
        want = "live" if possessed() else "watch"
        if want != mode:
            stop_watch(); time.sleep(0.3)
            mode = want
            start_watch()
            continue
    if watcher and watcher.stdout in r:
        line = watcher.stdout.readline()
        if not line:                          # usbcam ended (unplugged?): try again shortly
            stop_watch(); event("cam", "cam_watch_end"); time.sleep(2); start_watch(); continue
        parts = line.split()
        if len(parts) == 3 and parts[0] == "M":
            change, light = int(parts[1]), int(parts[2])
            active = change >= ACTIVE and light >= DARK
            send(WATCH_PORT, "sensor", dev="cam_desk", active=active, motion=change, light=light)
            moved += active; quiet += not active
        elif len(parts) == 2 and parts[0] == "R":   # WebRTC session state from tsukue_rtc
            event("cam", "rtc", state=parts[1])
        elif len(parts) == 2 and parts[0] == "J":   # live: a bigger/smaller JPEG means the picture changed
            size = int(parts[1])
            change = abs(size - last_size) * 1000 // max(last_size, 1) if last_size else 0
            last_size = size
            active = change >= 15                      # ~1.5 % size change between frames
            send(WATCH_PORT, "sensor", dev="cam_desk", active=active, motion=change, light=-1)
            moved += active; quiet += not active
    if time.time() - last_summary >= 60:      # one line a minute for the parent page / log
        event("cam", "cam_minute", moving_sec=moved / 2, quiet_sec=quiet / 2)
        last_summary, moved, quiet = time.time(), 0, 0
