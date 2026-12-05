"""ear: push-to-talk listening for tsukue-sensei, all on QNX.

B button (or POST /api/listen) -> UDP "listen" on EAR_PORT ->
  the teacher says "なあに？" -> record from the USB mic with usbmic (own libusbdi driver)
  until the child stops talking -> whisper.cpp (stt, model kept loaded) -> text ->
  ai_bridge "voice" request -> the answer is spoken by face_link.
Restarted by SLM if it dies.
"""
import array, json, os, select, signal, subprocess, time
from common import listen, send, event, cfg, EAR_PORT, AI_PORT, VOICE_PORT, UI_DIR

D = "/data/tsukue"
USBMIC = [f"{D}/usbmic", "-a", str(cfg("MIC_ALT", 3)), "-t", "12"]
MODEL = cfg("STT_MODEL", f"{D}/models/ggml-base-q5_1.bin")
RAW = "/tmp/ear.raw"
START_LEVEL = int(cfg("EAR_START", 1500))   # loudness that counts as "talking"
END_SILENCE = float(cfg("EAR_SILENCE", 0.9))  # seconds of quiet that end the question
MAX_SEC, WAIT_SEC = 8.0, 4.0
STT_PRIO = int(cfg("STT_PRIO", 8))          # below the 10 of ordinary processes, far below the voice (25)

def start_stt():
    p = subprocess.Popen(["on", "-p", f"{STT_PRIO}r", f"{D}/stt", "-m", MODEL, "-s", "-t", "4"],   # QNX: start whisper at a low priority
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = p.stdout.readline().strip()          # "READY" once the model is loaded
    event("ear", "stt_ready" if line == "READY" else "stt_fail", pid=p.pid)
    return p

def lesson_words():
    """Words of the current lesson, given to Whisper so unit names are heard right."""
    try:
        with open(os.path.join(UI_DIR, "now.json")) as f:
            n = json.load(f)
        words = f"{n.get('subject', '')}、{n.get('topic', '')}".strip("、")
    except (OSError, ValueError):
        words = ""
    try:                                   # the slide deck may be about a different unit
        with open(os.path.join(UI_DIR, "slides.json")) as f:
            t = json.load(f).get("topic", "")
        if t and t not in words:
            words = (words + "、" + t).strip("、")
    except (OSError, ValueError):
        pass
    return words

def tidy(pcm):
    """Cut the quiet before and after the question and bring the voice to a steady loudness."""
    s = array.array("h", pcm)
    step = 1600                                        # 0.1 s
    loud = [i for i in range(0, len(s), step) if max((abs(x) for x in s[i:i + step]), default=0) >= START_LEVEL]
    if not loud:
        return pcm
    a, b = max(0, loud[0] - 3 * step), min(len(s), loud[-1] + 4 * step)
    s = s[a:b]
    peak = max(abs(x) for x in s) or 1
    g = min(4.0, 20000 / peak)
    if g > 1.05:
        s = array.array("h", (max(-32767, min(32767, int(x * g))) for x in s))
    return s.tobytes()

def unloop(text, limit=60):
    """Whisper sometimes repeats one phrase over and over: keep it once, and keep it short."""
    t = text.strip()
    for size in range(2, len(t) // 2 + 1):
        unit = t[:size]
        reps = len(t) // size
        if reps >= 2 and (unit * (reps + 1)).startswith(t):
            t = unit
            break
    return t[:limit]

def record(mic, skip_until):
    """Record until the child stops talking. Returns PCM bytes (16 kHz mono) or b"" if nobody spoke.
    Sound before skip_until (the teacher saying "なあに？") is thrown away."""
    pcm, talking, quiet, t0 = bytearray(), False, 0.0, time.time()
    try:
        while True:
            r, _, _ = select.select([mic.stdout], [], [], 0.5)
            if not r:
                if time.time() - t0 > MAX_SEC + 2:
                    break
                continue
            chunk = os.read(mic.stdout.fileno(), 3200)     # 0.1 s
            if not chunk:
                break
            if time.time() < skip_until:
                t0 = time.time()
                continue
            pcm += chunk
            s = array.array("h", chunk[: len(chunk) // 2 * 2])
            peak = max((abs(x) for x in s), default=0)
            if peak >= START_LEVEL:
                talking, quiet = True, 0.0
            elif talking:
                quiet += len(s) / 16000
                if quiet >= END_SILENCE:
                    break
            elapsed = len(pcm) / 32000
            if (not talking and elapsed > WAIT_SEC) or elapsed > MAX_SEC:
                break
    finally:
        mic.send_signal(signal.SIGINT)                     # usbmic cleans up the USB pipe on SIGINT
        try:
            mic.wait(timeout=3)
        except subprocess.TimeoutExpired:
            mic.kill()
    return bytes(pcm) if talking else b""

def main():
    s = listen(EAR_PORT)
    stt = start_stt()
    event("ear", "ear_start", pid=os.getpid())
    while True:
        m = json.loads(s.recvfrom(4096)[0] or b"{}")
        if m.get("kind") != "listen":
            continue
        t0 = time.time()
        mic = subprocess.Popen(USBMIC, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)   # opens in ~1 s
        event("ear", "listening")
        send(VOICE_PORT, "say", text="なあに？", emo="happy", replace=True)
        pcm = record(mic, skip_until=t0 + 1.4)             # the mic warms up while the teacher talks
        rec_sec = round(len(pcm) / 32000, 1)
        if not pcm:
            event("ear", "heard_nothing")
            send(VOICE_PORT, "say", text="あれ、聞こえなかったよ。もう一回ボタンをおしてね。", emo="sad")
            drain(s)
            continue
        with open(RAW, "wb") as f:
            f.write(tidy(pcm))
        if stt.poll() is not None:
            stt = start_stt()
        t1 = time.time()
        words = lesson_words()
        stt.stdin.write(RAW + ("\t" + words if words else "") + "\n")
        stt.stdin.flush()
        raw_text = stt.stdout.readline().strip()
        text = unloop(raw_text)
        event("ear", "heard", text=text, looped=(text != raw_text), rec_sec=rec_sec, stt_ms=int((time.time() - t1) * 1000),
              total_ms=int((time.time() - t0) * 1000), lesson=words)
        if text:
            send(VOICE_PORT, "say", text="うーん、ちょっと待ってね。", emo="neutral")
            send(AI_PORT, "voice", text=text)
        else:
            send(VOICE_PORT, "say", text="ごめんね、うまく聞き取れなかったよ。", emo="sad")
        drain(s)                                           # ignore button presses made while busy

def drain(sock):
    sock.setblocking(False)
    try:
        while True:
            sock.recv(4096)
    except BlockingIOError:
        pass
    finally:
        sock.setblocking(True)

main()
