"""lesson_sched: runs the timetable, rings the chime, guarantees breaks.
Independent of the AI: even if ai_bridge is dead, lessons and breaks continue.
If this process itself is killed, SLM restarts it and it RESUMES where the
timetable should be (start time is persisted), instead of starting over.
SPEED compresses time for demos (SPEED=60 -> 1 min = 1 s)."""
import json, os, time
from common import event, send, cfg, WATCH_PORT

SPEED = float(cfg("SPEED", "1"))
CONF = cfg("SCHEDULE", "/data/tsukue/app/schedule.json")
STATE = "/data/tsukue/state.json"
OVERRIDE = "/data/tsukue/ui/lesson_override.json"   # 憑依ページの「教科」ボタン: {subject, topic, at}


def override_for(seg_start):
    """The subject a parent picked during this lesson, if any (it lasts until the next chime)."""
    try:
        o = json.load(open(OVERRIDE))
        if o.get("subject") and o.get("at", 0) >= seg_start:
            return o
    except (OSError, ValueError):
        pass
    return None

with open(CONF) as f:
    plan = json.load(f)

# Build the day as a list of segments: (kind, period, minutes)
segs = []
for i, p in enumerate(plan["periods"], 1):
    segs.append(("lesson", i, p["minutes"]))
    segs.append(("break", i, plan["break_minutes"]))

day = time.strftime("%Y%m%d")
try:
    st = json.load(open(STATE))
    if st.get("day") != day:
        raise ValueError
    start = st["start"]; resumed = True
except (OSError, ValueError, KeyError):
    start = time.time(); resumed = False
    json.dump({"day": day, "start": start}, open(STATE, "w"))

def elapsed_min():
    return (time.time() - start) * SPEED / 60

event("sched", "sched_start", pid=os.getpid(), speed=SPEED, resumed=resumed,
      at_min=round(elapsed_min(), 1))

t = 0.0
for kind, i, minutes in segs:
    end = t + minutes
    if elapsed_min() >= end:          # this segment is already over
        t = end; continue
    p = plan["periods"][i - 1]
    seg_start = start + t * 60 / SPEED            # wall-clock time this segment began
    if kind == "lesson":
        state = {"state": "lesson", "period": i, "subject": p["subject"], "topic": p.get("topic", "")}
        o = override_for(seg_start)
        if o:
            state.update(subject=o["subject"], topic=o.get("topic", ""))
        if elapsed_min() < t + 0.01:  # fresh start of the segment
            event("sched", "chime", label="start")
        event("sched", "lesson_start", resumed=elapsed_min() > t + 0.01, **state)
        send(WATCH_PORT, "lesson_state", **state)
    else:
        event("sched", "chime", label="end")
        event("sched", "break_start", period=i, minutes=minutes)
        send(WATCH_PORT, "lesson_state", state="break", period=i)
    while elapsed_min() < end:        # sleep in short steps; keep watch informed
        time.sleep(min(1.0, (end - elapsed_min()) * 60 / SPEED))
        if kind == "lesson":
            o = override_for(seg_start)
            if o and (o["subject"], o.get("topic", "")) != (state["subject"], state["topic"]):
                state.update(subject=o["subject"], topic=o.get("topic", ""))
                event("sched", "lesson_start", switched=True, **state)   # the face says 「◯◯をはじめるよ！」
            send(WATCH_PORT, "lesson_state", **state)
    t = end

event("sched", "day_end")
send(WATCH_PORT, "lesson_state", state="off")
while True:            # stay alive so SLM does not treat normal finish as a crash
    time.sleep(3600)
