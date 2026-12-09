"""ear: listening for tsukue-sensei, all on QNX.

The USB mic (our own libusbdi driver, usbmic) stays open all the time. A capture thread at a
real-time priority reads it into a ring, so no sound is lost while whisper is busy.

Two ways to start talking to the teacher:
  * B button (or POST /api/listen) -> UDP "listen" on EAR_PORT
  * saying the wake word "つくえ先生" -> short bursts of speech are checked by whisper.cpp
    (low priority); if the wake word is there, the teacher answers "なあに？".
    "つくえ先生、○○って何？" in one breath goes straight to the question.
Then: record until the child stops talking -> whisper.cpp -> text -> ai_bridge "voice" ->
the answer is spoken by face_link. Restarted by SLM if it dies.
"""
import array, json, os, queue, re, select, signal, socket, subprocess, threading, time
from common import listen, send, event, cfg, rt_priority, possessed, LIVE_AUDIO_PORT, RTC_AUDIO_PORT, EAR_PORT, AI_PORT, VOICE_PORT, UI_DIR

D = "/data/tsukue"
MIC_PRIO = int(cfg("MIC_PRIO", 22))         # capture: above everything but the voice stream (25)
USBMIC = ["on", "-p", f"{MIC_PRIO}f", f"{D}/usbmic", "-a", str(cfg("MIC_ALT", 3)), "-t", "0"]
MODEL = cfg("STT_MODEL", f"{D}/models/ggml-base-q5_1.bin")          # fast: wake word
Q_MODEL = cfg("STT_Q_MODEL", f"{D}/models/ggml-small-q5_1.bin")    # accurate: the question itself
RAW = "/tmp/ear.raw"
START_LEVEL = int(cfg("EAR_START", 1500))   # loudness that counts as "talking"
END_SILENCE = float(cfg("EAR_SILENCE", 0.9))  # seconds of quiet that end the question
MAX_SEC, WAIT_SEC = 8.0, 4.0
STT_PRIO = int(cfg("STT_PRIO", 8))          # below the 10 of ordinary processes, far below the voice (25)
WAKE = str(cfg("WAKE_WORD", "1")) == "1"
WAKE_MIN, WAKE_MAX = 0.4, 4.0               # a burst of speech this long may be "つくえ先生"
WAKE_A = re.compile(r"(つく[えべへいめけ]|ツク[エベヘイメケ]|机|突く|付く|尽く)")   # whisper often hears "つくべ"
WAKE_B = re.compile(r"(せんせ|先生|センセ)")
chunks = queue.Queue(maxsize=600)           # (time, pcm 0.1 s, peak) from the capture thread

def start_stt(model=MODEL):
    p = subprocess.Popen(["on", "-p", f"{STT_PRIO}r", f"{D}/stt", "-m", model, "-s", "-t", "4"],   # QNX: start whisper at a low priority
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = p.stdout.readline().strip()          # "READY" once the model is loaded
    event("ear", "stt_ready" if line == "READY" else "stt_fail", pid=p.pid, model=os.path.basename(model))
    return p

def capture():
    """Real-time thread: keep the mic open and hand 0.1 s pieces to the main loop."""
    prio = rt_priority(MIC_PRIO, "fifo")
    while True:
        mic = subprocess.Popen(USBMIC, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        event("ear", "mic_open", pid=mic.pid, prio=prio)
        fd, rest = mic.stdout.fileno(), b""
        live = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        live_on, live_check = False, 0.0
        while True:
            data = os.read(fd, 3200)
            if not data:
                break
            data = rest + data
            n = len(data) // 3200 * 3200
            for i in range(0, n, 3200):
                c = data[i:i + 3200]
                if time.time() - live_check > 1.0:
                    live_check, live_on = time.time(), possessed()
                if live_on:                        # 憑依モード: the parent hears the desk
                    live.sendto(c, ("127.0.0.1", LIVE_AUDIO_PORT))
                    live.sendto(c, ("127.0.0.1", RTC_AUDIO_PORT))   # → tsukue_rtc → Opus → WebRTC
                s = array.array("h", c)
                try:
                    chunks.put_nowait((time.time(), c, max(abs(x) for x in s)))
                except queue.Full:                 # main loop far behind: drop the oldest
                    try:
                        chunks.get_nowait()
                    except queue.Empty:
                        pass
            rest = data[n:]
        mic.wait()
        event("ear", "mic_closed", code=mic.returncode)
        time.sleep(2)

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

def transcribe(stt, pcm, words=""):
    with open(RAW, "wb") as f:
        f.write(tidy(pcm))
    stt.stdin.write(RAW + ("\t" + words if words else "") + "\n")
    stt.stdin.flush()
    return unloop(stt.stdout.readline().strip())

def is_wake(text):
    """Whisper (base) hears a short "つくえ先生" in many ways: つくべ先生, 作り先生, くれせんせ...
    So: "先生/せんせ" near the start of a short burst counts as a call. Returns what came after it
    (a question said in the same breath), or None."""
    t = re.sub(r"[\s、。,.!！?？「」()（）]", "", text)
    b = WAKE_B.search(t)
    if not b:
        return None
    if b.start() > 5 and not WAKE_A.search(t[:b.start()]):
        return None
    return t[b.end():].lstrip("いイー")

class Ear:
    def __init__(self):
        self.sock = listen(EAR_PORT)
        self.sock.setblocking(False)
        self.stt = start_stt()
        self.stt_q = start_stt(Q_MODEL) if os.path.exists(Q_MODEL) and Q_MODEL != MODEL else None
        self.mute_until = 0.0                # the teacher is talking: don't listen to her
        self.burst, self.quiet = bytearray(), 0.0

    def poll_udp(self):
        """Handle UDP messages; returns True if the B button asked to listen."""
        want = False
        while True:
            try:
                m = json.loads(self.sock.recv(4096) or b"{}")
            except BlockingIOError:
                return want
            except ValueError:
                continue
            if m.get("kind") == "listen":
                want = True
            elif m.get("kind") == "speaking":   # sent by face_link when a sentence starts playing
                self.mute_until = max(self.mute_until, time.time() + float(m.get("sec", 0)) + 0.4)

    def next_chunk(self, timeout=0.1):
        try:
            return chunks.get(timeout=timeout)
        except queue.Empty:
            return None

    def flush(self):
        while not chunks.empty():
            chunks.get_nowait()
        self.burst, self.quiet = bytearray(), 0.0

    def record_question(self, t0):
        """After "なあに？": record until the child stops talking (b"" if nobody spoke)."""
        pcm, talking, quiet = bytearray(), False, 0.0
        while time.time() - t0 < MAX_SEC + 6:
            self.poll_udp()
            c = self.next_chunk(0.5)
            if not c:
                continue
            t, data, peak = c
            if t < self.mute_until or t < t0 + 1.2:   # the teacher's own "なあに？"
                continue
            pcm += data
            if peak >= START_LEVEL:
                talking, quiet = True, 0.0
            elif talking:
                quiet += 0.1
                if quiet >= END_SILENCE:
                    break
            sec = len(pcm) / 32000
            if (not talking and sec > WAIT_SEC) or sec > MAX_SEC:
                break
        return bytes(pcm) if talking else b""

    def ask(self, text, how, t0, rec_sec, stt_ms, words):
        p = possessed()
        event("ear", "heard", text=text, how=how, rec_sec=rec_sec, stt_ms=stt_ms,
              total_ms=int((time.time() - t0) * 1000), lesson=words, possessed=p)
        if p:                                  # 憑依モード: the parent reads this on the phone and answers
            return
        if text:
            send(VOICE_PORT, "say", text="うーん、ちょっと待ってね。", emo="neutral")
            send(AI_PORT, "voice", text=text)
        else:
            send(VOICE_PORT, "say", text="ごめんね、うまく聞き取れなかったよ。", emo="sad")

    def conversation(self, how):
        t0 = time.time()
        event("ear", "listening", how=how)
        send(VOICE_PORT, "say", text="なあに？", emo="happy", replace=True)
        pcm = self.record_question(t0)
        if not pcm:
            event("ear", "heard_nothing")
            send(VOICE_PORT, "say", text="あれ、聞こえなかったよ。もう一回よんでね。", emo="sad")
        else:
            if self.stt_q is not None and self.stt_q.poll() is not None:
                self.stt_q = start_stt(Q_MODEL)
            if self.stt.poll() is not None:
                self.stt = start_stt()
            t1, words = time.time(), lesson_words()
            text = transcribe(self.stt_q or self.stt, pcm, words)
            self.ask(text, how, t0, round(len(pcm) / 32000, 1), int((time.time() - t1) * 1000), words)
        self.poll_udp()                       # button presses made while busy are dropped
        self.flush()

    def check_wake(self, pcm):
        if self.stt.poll() is not None:
            self.stt = start_stt()
        t1 = time.time()
        text = transcribe(self.stt, pcm)       # no prompt: a prompt with the wake word makes whisper "hear" it
        ms = int((time.time() - t1) * 1000)
        rest = is_wake(text)
        event("ear", "wake_check", text=text[:40], wake=rest is not None, stt_ms=ms, sec=round(len(pcm) / 32000, 1))
        if rest is None:
            return
        if len(rest) >= 4:                     # "つくえ先生、○○って何？" all in one breath
            self.ask(rest, "wake+question", t1, round(len(pcm) / 32000, 1), ms, lesson_words())
            self.flush()
        else:
            self.flush()
            self.conversation("wake")

    def run(self):
        event("ear", "ear_start", pid=os.getpid(), wake_word=WAKE)
        while True:
            if self.poll_udp():
                self.conversation("button")
                continue
            c = self.next_chunk(0.1)
            if not c or not WAKE:
                continue
            t, data, peak = c
            if t < self.mute_until:
                self.burst, self.quiet = bytearray(), 0.0
                continue
            if peak >= START_LEVEL:
                self.burst += data
                self.quiet = 0.0
            elif self.burst:
                self.burst += data
                self.quiet += 0.1
                if self.quiet >= 0.5:          # the burst ended
                    pcm, self.burst, self.quiet = bytes(self.burst), bytearray(), 0.0
                    if WAKE_MIN <= len(pcm) / 32000 <= WAKE_MAX + 0.5:
                        self.check_wake(pcm)
            if len(self.burst) / 32000 > WAKE_MAX + 4:   # long talk (TV, chatting): not a call
                self.burst, self.quiet = bytearray(), 0.0

threading.Thread(target=capture, daemon=True).start()
Ear().run()
