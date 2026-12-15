"""Shared helpers: tiny UDP event bus on localhost."""
import json, socket, time

LOGGER_PORT = 5700   # logger receives every event
WATCH_PORT = 5701    # watch receives sensor packets + lesson state
SCHED_PORT = 5702    # (reserved) sched control
AI_PORT = 5703       # ai_bridge requests
UI_PORT = 5704       # button commands for the slide screen (next/prev/choice)
VOICE_PORT = 5705    # face_link: things for the teacher to say
EAR_PORT = 5706      # ear: "listen now" (push-to-talk)
CAM_PORT = 5707      # cam: "snap" a photo of the notebook
LIVE_AUDIO_PORT = 5708   # 憑依モード: raw 16 kHz mic audio, ear -> web_ui (only while possessed)
RTC_AUDIO_PORT = 5710    # 憑依モード: the same audio, ear -> tsukue_rtc (Opus over WebRTC)
UI_DIR = "/data/tsukue/ui"

_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

def send(port, kind, **data):
    msg = {"t": time.time(), "kind": kind, **data}
    try:
        _sock.sendto(json.dumps(msg).encode(), ("127.0.0.1", port))
    except OSError:
        pass  # receiver may be restarting; never crash the sender

def event(src, kind, **data):
    """Send an event to the logger."""
    send(LOGGER_PORT, kind, src=src, **data)

def listen(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", port))
    return s

_SETTINGS = "/data/tsukue/app/settings.json"
def cfg(key, default):
    """Env var first, then settings.json, then default."""
    import os
    if key in os.environ:
        return os.environ[key]
    try:
        with open(_SETTINGS) as f:
            return json.load(f).get(key, default)
    except (OSError, ValueError):
        return default


def rt_priority(prio, policy="rr"):
    """Set the QNX priority of the *calling thread* (QNX applies sched_setscheduler(0) per thread).
    Threads created afterwards inherit it. prio <= 0 leaves the thread as it is."""
    import os
    if int(prio) <= 0:
        return None
    pol = {"fifo": os.SCHED_FIFO, "rr": os.SCHED_RR}[policy]
    try:
        os.sched_setscheduler(0, pol, os.sched_param(int(prio)))
        return f"{int(prio)}{policy[0]}"
    except OSError as e:
        return f"error: {e}"


# ---- 憑依モード (a parent speaks through the teacher) ----
POSSESS_FILE = UI_DIR + "/possess.json"
POSSESS_IDLE = 600                      # seconds without a word from the parent -> the AI teacher is back

def possessed():
    """True while a parent is speaking through the teacher (the AI stays quiet)."""
    import json, time
    try:
        with open(POSSESS_FILE) as f:
            p = json.load(f)
        return bool(p.get("on")) and time.time() < p.get("until", 0)
    except (OSError, ValueError):
        return False

PAUSE_FILE = UI_DIR + "/pause.json"

def paused():
    """True while the parent has put the desk on a break: no 「どこで止まってる？」 nudges."""
    import json, time
    try:
        with open(PAUSE_FILE) as f:
            return time.time() < json.load(f).get("until", 0)
    except (OSError, ValueError):
        return False

def set_pause(minutes):
    import json, os, time
    os.makedirs(UI_DIR, exist_ok=True)
    tmp = PAUSE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"until": time.time() + minutes * 60 if minutes > 0 else 0}, f)
    os.replace(tmp, PAUSE_FILE)

def set_possess(on, who="parent"):
    import json, os, time
    os.makedirs(UI_DIR, exist_ok=True)
    tmp = POSSESS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"on": bool(on), "until": time.time() + POSSESS_IDLE if on else 0, "who": who}, f)
    os.replace(tmp, POSSESS_FILE)
