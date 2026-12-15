"""face_link: Pi <-> M5Stack face over USB serial (/dev/serusb1, devc-serusb).

- Reads the event log and turns events into faces on the M5Stack.
- Speaks: Open JTalk (running on QNX) makes the voice, which is streamed to the
  M5Stack speaker as 16 kHz PCM; the M5Stack moves its mouth with the loudness.
- Other processes can ask it to talk: UDP to VOICE_PORT {"kind":"say","text":..,"emo":..}
- Forwards the M5Stack's 3 buttons (A/B/C) to the slide screen (UI_PORT).
- Watches the M5Stack heartbeat; logs device_lost / device_back.
Restarted by SLM if it dies. Opening the port resets the ESP32, so we keep it open.
"""
import array, hashlib, json, os, queue, select, subprocess, termios, threading, time
from common import send, event, cfg, listen, rt_priority, UI_DIR, UI_PORT, VOICE_PORT, EAR_PORT

DEV = cfg("FACE_DEV", "/dev/serusb1")
BAUD = int(cfg("FACE_BAUD", 921600))          # on QNX the speed value is the baud rate itself
SHOW_TEXT = str(cfg("FACE_SHOW_TEXT", "0")) == "1"   # balloons off: screen too small, the teacher speaks instead
TTS_DIR = "/data/tsukue"
CACHE = "/data/tsukue/voice_cache"
LOG_DIR = "/data/tsukue/log"
BEAT_TIMEOUT = 4.0
REOPEN_AFTER = 10.0      # no heartbeat this long -> reopen /dev/serusb1 (M5Stack was unplugged and replugged)
TTS_PRIO = int(cfg("TTS_PRIO", 15))          # speech synthesis: above ordinary work, below the audio stream
AUDIO_PRIO = int(cfg("AUDIO_PRIO", 25))       # QNX priority of the audio thread (0 = like everyone else)
CHUNK = 4096                                   # bytes per audio packet (0.128 s at 16 kHz / 16 bit)
VOICE_OF = {"happy": "happy", "sad": "sad", "angry": "angry"}   # face -> voice (others: neutral)

# Lines the teacher says often: made once at start-up, so they play at once.
FIXED = [
    ("happy", "{subject}をはじめるよ！"), ("happy", "休けい！ 体をのばそう"),
    ("sleepy", "きょうもおつかれさま"), ("doubt", "どこで止まってる？"),
    ("sad", "ヒントいる？ まんなかのボタンをおしてね"), ("sad", "おうちの人にも伝えておくね"),
    ("happy", "せいかい！"), ("sad", "おしい！ もう一回見てみよう"), ("angry", "あれ？ 機械がはずれたよ"),
    ("happy", "なあに？"), ("neutral", "うーん、ちょっと待ってね。"), ("sad", "あれ、聞こえなかったよ。もう一回ボタンをおしてね。"),
]
SUBJECTS = ["算数", "国語", "理科", "社会"]

# ---------- voice (Open JTalk on QNX) ----------
# Open JTalk spells out English letter by letter, so common words get a katakana reading.
# Add more in settings.json: "YOMI": {"Fortnite": "フォートナイト"}
YOMI = {"Roblox": "ロブロックス", "ROBLOX": "ロブロックス", "Minecraft": "マインクラフト",
        "YouTube": "ユーチューブ", "Nintendo": "ニンテンドー", "Switch": "スイッチ", "Pokemon": "ポケモン",
        "Scratch": "スクラッチ", "AI": "エーアイ", "QNX": "キューエヌエックス", "OK": "オーケー",
        "Discord": "ディスコード", "discord": "ディスコード", "Fortnite": "フォートナイト",
        "Among Us": "アモングアス", "TikTok": "ティックトック", "Google": "グーグル", "iPad": "アイパッド",
        "iPhone": "アイフォン", "LINE": "ライン", "Steam": "スティーム", "Twitch": "ツイッチ",
        "Mario": "マリオ", "Zelda": "ゼルダ", "Splatoon": "スプラトゥーン", "Kirby": "カービィ",
        "roblox": "ロブロックス", "minecraft": "マインクラフト", "youtube": "ユーチューブ"}
YOMI.update(cfg("YOMI", {}) or {})

def yomi(text):
    for w in sorted(YOMI, key=len, reverse=True):     # longer words first
        text = text.replace(w, YOMI[w])
    return text

# Voice styles (憑依モード): Open JTalk options on the same voice, plus a "robot" effect.
#   -fm: pitch shift in half tones, -r: speed, -a: all-pass constant (voice "size")
VOICE_STYLES = {
    "teacher": [],
    "high":    ["-fm", "4"],                  # たかい声
    "low":     ["-fm", "-6", "-a", "0.58"],   # ひくい声
    "slow":    ["-r", "0.8"],                 # ゆっくり
    "fast":    ["-r", "1.3"],                 # はやくち
    "robot":   ["-fm", "-2"],                 # ロボット (plus ring modulation below)
}

def robotize(pcm16k):
    """Ring modulation at 50 Hz: the classic robot voice."""
    import math
    s = array.array("h", pcm16k)
    w = [math.sin(2 * math.pi * 50 * i / 16000) for i in range(320)]
    return array.array("h", (int(x * w[i % 320]) for i, x in enumerate(s))).tobytes()

def synth(text, emo, style="teacher"):
    """Text -> 16 kHz signed 16-bit mono PCM bytes. Cached on disk."""
    text = yomi(text)
    os.makedirs(CACHE, exist_ok=True)
    v = VOICE_OF.get(emo, "neutral")
    if style not in VOICE_STYLES:
        style = "teacher"
    key = hashlib.sha1(f"{v}|{text}".encode() if style == "teacher" else f"{v}|{style}|{text}".encode()).hexdigest()[:16]
    raw = os.path.join(CACHE, key + ".raw")
    if os.path.exists(raw):
        return open(raw, "rb").read()
    wav = f"{raw}.{threading.get_ident()}.wav"
    voice = f"{TTS_DIR}/voice/tohoku-f01-{v}.htsvoice"
    subprocess.run(["on", "-p", f"{TTS_PRIO}r", f"{TTS_DIR}/open_jtalk", "-x", f"{TTS_DIR}/dic", "-m", voice,
                    *VOICE_STYLES[style], "-ow", wav],
                   input=text.encode(), check=True, timeout=30)
    data = open(wav, "rb").read()
    os.remove(wav)
    s = array.array("h", data[44:])            # 48 kHz from Open JTalk -> 16 kHz (average of 3)
    out = array.array("h", ((s[i] + s[i + 1] + s[i + 2]) // 3 for i in range(0, len(s) - 2, 3)))
    pcm = out.tobytes()
    if style == "robot":
        pcm = robotize(pcm)
    with open(raw + ".tmp", "wb") as f:
        f.write(pcm)
    os.replace(raw + ".tmp", raw)
    return pcm

ready = queue.Queue()      # PCM bytes waiting to be sent to the M5Stack
todo = queue.Queue()       # (text, emo) waiting to be synthesized
warm = queue.Queue()       # texts to synthesize ahead of time (slide narration)
cut = threading.Event()    # set when a new slide interrupts what the teacher is saying
gen = [0]                  # bumped on each interrupt; older sentences are dropped

def drain(q):
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return

def warm_worker():
    while True:
        text, emo = warm.get()
        try:
            synth(text, emo)
        except Exception:
            pass

def tts_worker():
    while True:
        text, emo, g, style = todo.get()
        t0 = time.time()
        try:
            pcm = synth(text, emo, style)
            if g != gen[0]:                     # interrupted while we were making it
                continue
            ready.put(pcm)
            event("face", "voice", text=text, emo=emo, style=style, sec=round(len(pcm) / 32000, 1),
                  synth_ms=int((time.time() - t0) * 1000))
        except Exception as e:                  # never let a bad sentence kill the voice
            event("face", "voice_error", text=text, error=str(e))

def prewarm():
    for emo, t in FIXED:
        for s in (SUBJECTS if "{subject}" in t else [""]):
            try:
                synth(t.format(subject=s), emo)
            except Exception:
                pass
    event("face", "voice_cache_ready")

def say_listener():
    s = listen(VOICE_PORT)
    while True:
        try:
            m = json.loads(s.recvfrom(65536)[0])
        except ValueError:
            continue
        if m.get("kind") == "prewarm":
            for t in m.get("texts", []):
                warm.put((t, "neutral"))
            continue
        if m.get("text"):
            if m.get("replace"):               # new slide: drop what is queued or playing
                gen[0] += 1
                drain(todo)
                drain(ready)
                cut.set()
            todo.put((m["text"], m.get("emo", "neutral"), gen[0], m.get("style", "teacher")))

# ---------- serial ----------
def open_port():
    fd = os.open(DEV, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = 0
    a[1] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[3] = 0
    a[4] = a[5] = BAUD
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd

def write_all(fd, data):
    view = memoryview(data)
    while view:
        select.select([], [fd], [], 1.0)
        try:
            n = os.write(fd, view)
        except BlockingIOError:
            continue
        view = view[n:]

def put(fd, text):
    if text.startswith("S ") and not SHOW_TEXT:
        return
    write_all(fd, (text.replace("\n", " ") + "\n").encode())

def react(m):
    """Event -> (face, words to say)."""
    k = m.get("kind")
    if k == "possess_on":                      # the child should know when a parent is listening
        return "happy", "おうちの人と、つながったよ。"
    if k == "possess_off":
        return "neutral", "つくえ先生にもどるね。"
    if k == "possess_say":                     # 憑依モード: the words come by VOICE_PORT, the face from here
        return {"happy": "happy", "sad": "sad", "angry": "angry"}.get(m.get("emo"), "neutral"), None
    if k == "pause_on":
        return "sleepy", f"休けいしよう。{m.get('minutes', '')}分たったら、また声をかけるね。" if m.get("minutes") else "休けいしよう。"
    if k == "pause_off":
        return "happy", "さあ、つづきをやろう！"
    if k == "lesson_start":
        return "happy", f"{m.get('subject','')}をはじめるよ！"
    if k == "break_start":
        return "happy", "休けい！ 体をのばそう"
    if k == "day_end":
        return "sleepy", "きょうもおつかれさま"
    if k == "stall":
        return {"nudge": ("doubt", "どこで止まってる？"),
                "suggest_hint": ("sad", "ヒントいる？ まんなかのボタンをおしてね"),
                "report": ("sad", "おうちの人にも伝えておくね")}.get(m.get("action"), (None, None))
    if k == "resumed":
        return "neutral", None
    if k == "listening":
        return "happy", None
    if k == "heard":
        return "doubt", None                      # thinking
    if k == "heard_nothing":
        return "sad", None
    if k in ("quiz", "quiz_answer"):
        ok = str(m.get("ok")) in ("1", "True", "true")
        return ("happy", "せいかい！") if ok else ("sad", "おしい！ もう一回見てみよう")
    if k == "ai_reply" and m.get("text"):
        return "neutral", m["text"]
    if k == "device_lost" and m.get("src") != "face":
        return "angry", "あれ？ 機械がはずれたよ"
    return None, None

class LogTail:
    def __init__(self):
        self.path, self.f = None, None
    def lines(self):
        p = os.path.join(LOG_DIR, time.strftime("events-%Y%m%d.jsonl"))
        if p != self.path:
            try:
                self.f = open(p)
                self.f.seek(0, 2)
                self.path = p
            except OSError:
                return []
        out = []
        while True:
            l = self.f.readline()
            if not l:
                break
            out.append(l)
        return out

def face_color():
    try:
        with open(os.path.join(UI_DIR, "face.json")) as f:
            return int(json.load(f).get("color", 0))
    except (OSError, ValueError, TypeError):
        return 0

def stats_event(st):
    event("face", "audio_stats", packets=st["packets"], sec=round(st["packets"] * 0.128, 2),
          max_wait_ms=round(st["max_wait_ms"], 1), underruns=st["underruns"], audio_prio=AUDIO_PRIO)

BTN = {"A": "btnA", "B": "btnB", "C": "btnC"}

def run():
    fd = open_port()
    # Start the M5Stack fresh: it runs on its own battery while the Pi is off, and its speaker
    # was once found silent (mouth moving, no sound) until a reset. Old firmware ignores "R".
    put(fd, "R")
    time.sleep(3.5)
    try:
        os.read(fd, 4096)                     # drop the boot chatter
    except OSError:
        pass
    prio = rt_priority(AUDIO_PRIO, "fifo")     # this thread streams the voice: it must never wait for whisper/AI
    event("face", "face_start", pid=os.getpid(), dev=DEV, baud=BAUD, audio_prio=prio)
    tail, buf = LogTail(), b""
    last_beat, lost, revert_at = time.time(), False, 0
    pcm, pos, credit = None, 0, 0             # audio being streamed; credit = packets M5 can take now
    st = None                                 # stats of the utterance being streamed
    k_at = 0.0                                # when the last "K" (room for one more packet) arrived
    face = "neutral"
    put(fd, f"C {face_color()}")
    put(fd, "F neutral")
    put(fd, "I")                              # which firmware is on the M5Stack? (old firmware: no answer)
    while True:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            chunk = os.read(fd, 512)
            if not chunk:
                raise OSError("port closed")
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                s = raw.decode(errors="replace").strip()
                if s == "H" or s == "R" or s.startswith("R "):
                    last_beat = time.time()
                    if lost:
                        lost = False
                        event("face", "device_back", dev="m5face")
                    if s.startswith("R"):           # (re)booted; new firmware says its version: "R 2026-12-09b"
                        event("face", "face_ready", version=s[2:] or "old")
                        put(fd, f"C {face_color()}")
                        put(fd, "F " + face)
                        put(fd, "I")
                        pcm = None
                elif s.startswith("I m5face"):
                    last_beat = time.time()
                    event("face", "m5_version", info=s[9:])
                elif s == "K":
                    credit += 1
                    k_at = time.monotonic()
                elif s == "U":                # M5Stack: speaker ran dry in the middle of a sentence
                    if st and st["packets"] > 2:
                        st["underruns"] += 1
                    last_beat = time.time()   # K also proves the M5Stack is alive
                elif s.startswith("B ") and s[2:] in BTN:
                    send(UI_PORT, "button", cmd=BTN[s[2:]], dev="m5face")
        if not lost and time.time() - last_beat > BEAT_TIMEOUT:
            lost = True
            event("face", "device_lost", dev="m5face")
        if lost and time.time() - last_beat > REOPEN_AFTER:
            # Unplugged and plugged back in: devc-serusb gives a new port, our fd still points at the old
            # one. Close and open again (run() is restarted by the loop below).
            os.close(fd)
            raise OSError("m5face silent, reopening the port")

        # stream audio: 2 packets up front, then one more per "K"
        if cut.is_set():
            cut.clear()
            pcm = None
        if pcm is None and not ready.empty():
            if st:
                stats_event(st)
            pcm, pos, credit = ready.get(), 0, 2
            send(EAR_PORT, "speaking", sec=round(len(pcm) / 32000 + 0.4, 2))   # ear: don't take the teacher's voice for the child's
            st = {"packets": 0, "max_wait_ms": 0.0, "underruns": 0, "t0": time.monotonic(), "end": 0}
        while pcm is not None and credit > 0:
            part = pcm[pos:pos + CHUNK]
            if not part:
                pcm = None
                st["end"] = time.monotonic()
                break
            if k_at and st["packets"] >= 2:   # how long the packet waited after the M5Stack asked for it
                st["max_wait_ms"] = max(st["max_wait_ms"], (time.monotonic() - k_at) * 1000)
            write_all(fd, f"A {len(part)}\n".encode() + part)
            pos += len(part)
            credit -= 1
            st["packets"] += 1
        if pcm is None and st and st["end"] and time.monotonic() - st["end"] > 0.6:
            stats_event(st)
            st = None

        for l in tail.lines():
            try:
                m = json.loads(l)
            except ValueError:
                continue
            k = m.get("kind")
            if k == "possess_face":           # 憑依モード: the parent picks the face; it stays until changed
                face = m.get("face", "neutral")
                put(fd, "F " + face)
                revert_at = 0
                continue
            if k == "face_color":
                put(fd, f"C {int(m.get('color', 0))}")
                continue
            f, words = react(m)
            if f:
                face = f
                put(fd, "F " + f)
                revert_at = time.time() + 8 if f != "neutral" else 0
            if words:
                todo.put((words, f or "neutral", gen[0], "teacher"))
        if revert_at and time.time() > revert_at:
            revert_at = 0
            face = "neutral"
            put(fd, "F neutral")

threading.Thread(target=tts_worker, daemon=True).start()
threading.Thread(target=warm_worker, daemon=True).start()
threading.Thread(target=say_listener, daemon=True).start()
threading.Thread(target=prewarm, daemon=True).start()
last_err = None
while True:
    try:
        run()
    except OSError as e:                          # unplugged / driver not up yet
        if str(e) != last_err:
            last_err = str(e)
            event("face", "face_port_error", error=last_err)
        time.sleep(3)
