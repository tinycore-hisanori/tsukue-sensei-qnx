"""watch: detects stalls (pencil silent too long) and lost devices.
Escalation: nudge -> suggest_hint -> report. Runs apart from the AI."""
import json, os, time, socket
from common import listen, event, send, cfg, possessed, paused, WATCH_PORT, AI_PORT, CAM_PORT

STALL_SEC = float(cfg("STALL_SEC", "60"))     # silence before first nudge
DEVICE_TIMEOUT = float(cfg("DEVICE_TIMEOUT", "10"))
LEVELS = ["nudge", "suggest_hint", "report"]

s = listen(WATCH_PORT)
s.settimeout(0.5)
state = "off"
last_active = time.time()
level = 0
last_seen = {}       # device -> last packet time
lost = set()
event("watch", "watch_start", pid=os.getpid())

while True:
    try:
        data, _ = s.recvfrom(4096)
        m = json.loads(data)
        if m["kind"] == "lesson_state":
            if m["state"] != state:          # only a real change resets the stall timer
                state = m["state"]; last_active = time.time(); level = 0
            if m.get("subject"):
                send(AI_PORT, "context", subject=m["subject"], topic=m.get("topic", ""))
        elif m["kind"] == "sensor":
            dev = m.get("dev", "?")
            last_seen[dev] = time.time()
            if dev in lost:
                lost.discard(dev); event("watch", "device_back", dev=dev)
            if m.get("active"):
                if level > 0:
                    event("watch", "resumed", after_level=LEVELS[level - 1])
                last_active = time.time(); level = 0
    except socket.timeout:
        pass
    now = time.time()
    for dev, t in last_seen.items():
        if dev not in lost and now - t > DEVICE_TIMEOUT:
            lost.add(dev); event("watch", "device_lost", dev=dev, silent_sec=round(now - t, 1))
    if possessed() or paused():               # 憑依中・休憩中は「どこで止まってる？」を出さない
        last_active, level = now, 0
    elif state == "lesson" and level < len(LEVELS) and now - last_active > STALL_SEC * (level + 1):
        event("watch", "stall", action=LEVELS[level], silent_sec=round(now - last_active, 1))
        if LEVELS[level] == "suggest_hint":       # ask the AI teacher for a gentle hint
            send(CAM_PORT, "snap", then="hint", reason="stall")   # photo of the notebook, then a hint
        level += 1
