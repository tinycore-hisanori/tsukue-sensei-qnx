"""logger: append-only event log (JSON lines). Restarted by SLM if it dies."""
import json, os, time
from common import listen, LOGGER_PORT, UI_DIR

LOG_DIR = "/data/tsukue/log"
os.makedirs(LOG_DIR, exist_ok=True)
path = os.path.join(LOG_DIR, time.strftime("events-%Y%m%d.jsonl"))
s = listen(LOGGER_PORT)
os.makedirs(UI_DIR, exist_ok=True)
NOW = os.path.join(UI_DIR, "now.json")
now = {"state": "off", "subject": "", "topic": "", "period": 0, "message": "", "stall": "", "t": 0}

def update_now(line):
    """Keep a small snapshot of 'what is happening now' for the web UI."""
    try:
        m = json.loads(line)
    except ValueError:
        return
    k = m.get("kind")
    if k == "lesson_start":
        now.update(state="lesson", subject=m.get("subject", ""), topic=m.get("topic", ""),
                   period=m.get("period", 0), stall="")
    elif k == "break_start":
        now.update(state="break", stall="")
    elif k == "day_end":
        now.update(state="off", stall="")
    elif k == "stall":
        now.update(stall=m.get("action", ""))
    elif k == "resumed":
        now.update(stall="")
    elif k == "ai_reply":
        now.update(message=m.get("text", ""))
    else:
        return
    now["t"] = m.get("t", 0)
    tmp = NOW + ".tmp"
    with open(tmp, "w") as g:
        json.dump(now, g, ensure_ascii=False)
    os.replace(tmp, NOW)
# Reopen the file when the date changes (midnight, or when the clock is set by NTP after boot).
f = open(path, "a", buffering=1)
f.write(json.dumps({"t": time.time(), "src": "logger", "kind": "logger_start", "pid": os.getpid()}) + "\n")
while True:
    data, _ = s.recvfrom(65536)
    p = os.path.join(LOG_DIR, time.strftime("events-%Y%m%d.jsonl"))
    if p != path:
        f.close()
        path = p
        f = open(path, "a", buffering=1)
    line = data.decode(errors="replace")
    f.write(line + "\n")
    update_now(line)
