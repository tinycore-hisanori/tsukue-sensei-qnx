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
from common import listen, send, event, cfg, CAM_PORT, WATCH_PORT, AI_PORT

D = "/data/tsukue"
USBCAM = f"{D}/usbcam"
PHOTO = cfg("NOTE_IMAGE", f"{D}/cam/latest.jpg")
ACTIVE = int(cfg("CAM_ACTIVE", 8))         # per-mille of the picture that must move to count as "working"
DARK = int(cfg("CAM_DARK", 25))            # mean brightness below this: lens covered or lights off
SNAP_FRAME = str(cfg("CAM_SNAP_FRAME", 1))  # MJPEG frame index (1 = 1920x1080 on the desk camera)

os.makedirs(os.path.dirname(PHOTO), exist_ok=True)
s = listen(CAM_PORT)
watcher = None
last_summary, moved, quiet = time.time(), 0, 0

def start_watch():
    global watcher
    watcher = subprocess.Popen([USBCAM, "-w"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    event("cam", "cam_watch_start", pid=watcher.pid)

def stop_watch():
    global watcher
    if watcher and watcher.poll() is None:
        watcher.send_signal(signal.SIGTERM)
        try:
            watcher.wait(3)
        except subprocess.TimeoutExpired:
            watcher.kill(); watcher.wait()
    watcher = None

def snap(req):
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
    if time.time() - last_summary >= 60:      # one line a minute for the parent page / log
        event("cam", "cam_minute", moving_sec=moved / 2, quiet_sec=quiet / 2)
        last_summary, moved, quiet = time.time(), 0, 0
