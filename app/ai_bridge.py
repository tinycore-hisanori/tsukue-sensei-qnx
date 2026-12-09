"""ai_bridge: the AI teacher. Turns requests into short, kid-friendly replies.

Requests (UDP to AI_PORT):
  context  {subject, topic}         -> remember what the lesson is about
  hint     {reason, question?}      -> one small hint, never the answer
  analogy  {term?}                  -> explain the topic through the child's interests
  review   {}                       -> comment on how the notebook is written
  slides   {subject?, topic?}       -> build a slide deck (auto for 理科/社会 on lesson start)

Providers, tried in order: cloud (Anthropic API) -> local (OpenAI-compatible
server on the spare PC) -> mock. Whatever happens, a reply is produced, so the
lesson never waits on the network. Only standard-library Python is used
(the official SDK does not build on QNX).

Secrets: put the API key in /data/tsukue/secrets/anthropic_key (chmod 600).
"""
import base64, json, os, time, urllib.request, urllib.error
from common import listen, event, cfg, send, rt_priority, possessed, AI_PORT, VOICE_PORT

KEY_FILE = "/data/tsukue/secrets/anthropic_key"
CA = "/etc/ssl/certs/cacert.pem"
os.environ.setdefault("SSL_CERT_FILE", CA)

MODEL = cfg("AI_MODEL", "claude-sonnet-5-5")
LOCAL_URL = cfg("LOCAL_LLM_URL", "")            # e.g. http://192.168.11.50:11434/v1/chat/completions
LOCAL_MODEL = cfg("LOCAL_LLM_MODEL", "qwen2.5vl")
INTERESTS = cfg("INTERESTS", ["Roblox", "ゲーム", "電車"])
NOTE_IMG = cfg("NOTE_IMAGE", "/data/tsukue/cam/latest.jpg")
TIMEOUT = float(cfg("AI_TIMEOUT", "20"))

SYSTEM = (
    "あなたは小学4年生の家庭学習を見守る、やさしい家庭教師『つくえ先生』です。"
    "ルール: (1) 答えそのものは絶対に言わない。考えるための小さなヒントを1つだけ出す。"
    "(2) 小学4年生にわかる言葉で、2〜3文、60文字程度まで。"
    "(3) 責めない。できている点を一言ほめてから次の一歩を示す。"
    "(4) ノートの写真が読み取れないときは、推測せず『もう一度ノートを見せてね』と言う。"
    "(5) 声で読み上げるので、英語や外国の名前はカタカナで書く（例: Roblox→ロブロックス）。"
)

ctx = {"subject": "", "topic": ""}

DAILY_LIMIT = int(cfg("AI_DAILY_LIMIT", "150"))   # cloud calls per day; past this the mock teacher answers
_calls = {"day": "", "n": 0}

def cloud_budget():
    day = time.strftime("%Y-%m-%d")
    if _calls["day"] != day:
        _calls.update(day=day, n=0)
    if _calls["n"] >= DAILY_LIMIT:
        raise RuntimeError("daily limit reached (%d)" % DAILY_LIMIT)
    _calls["n"] += 1

def no_thinking(model):
    """Short spoken replies: no extended thinking (it would eat max_tokens and add delay)."""
    return {"type": "disabled"} if "haiku" in model else {"type": "between_tools"}

def read_key():
    try:
        return open(KEY_FILE).read().strip()
    except OSError:
        return ""

def note_image_b64():
    try:
        if time.time() - os.path.getmtime(NOTE_IMG) > 600:   # ignore stale photos
            return None
        return base64.b64encode(open(NOTE_IMG, "rb").read()).decode()
    except OSError:
        return None

def build_prompt(kind, req):
    base = f"いまの授業: {ctx['subject']}「{ctx['topic']}」。"
    if kind == "hint":
        q = req.get("question", "")
        why = "鉛筆が止まっています。" if req.get("reason") == "stall" else "子どもが『わからない』ボタンを押しました。"
        return base + why + (f"質問: {q}。" if q else "") + "ノートの写真を見て、次の一歩のヒントを1つ出してください。"
    if kind == "analogy":
        term = req.get("term") or ctx["topic"]
        return (base + f"『{term}』を、この子が好きなもの（{'、'.join(INTERESTS)}）の"
                "どれか1つにたとえて、覚えやすく説明してください。たとえは1つだけ。")
    if kind == "voice":
        return (base + f"子どもが声で話しかけてきました:「{req.get('text', '')}」"
                "（音声認識なので聞き間違いがあるかもしれません）。勉強の質問なら、答えは言わずに"
                "考えるためのヒントを1つ。雑談なら短く受け止めて、勉強にやさしく戻してください。")
    if kind == "review":
        return base + ("ノートの書き方を見てください。日付、見出し、余白、筆算の桁そろえのうち、"
                       "できている点を1つほめ、直すとよい点を1つだけ伝えてください。")
    return base

def ask_cloud(prompt, img):
    key = read_key()
    if not key:
        raise RuntimeError("no api key")
    content = [{"type": "text", "text": prompt}]
    if img:
        content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}})
    cloud_budget()
    body = {"model": MODEL, "max_tokens": 400, "thinking": no_thinking(MODEL), "system": SYSTEM,
            "messages": [{"role": "user", "content": content}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "x-api-key": key,
                                          "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        out = json.load(r)
    return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text").strip()

def ask_local(prompt, img):
    if not LOCAL_URL:
        raise RuntimeError("no local llm configured")
    content = [{"type": "text", "text": prompt}]
    if img:
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}})
    body = {"model": LOCAL_MODEL, "max_tokens": 300,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}]}
    req = urllib.request.Request(LOCAL_URL, data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        out = json.load(r)
    return out["choices"][0]["message"]["content"].strip()

MOCK = {
    "hint": "ここまで書けてえらいね。まず、わられる数のいちばん左の数字を見てみよう。",
    "analogy": "鎌倉幕府は、Roblox でいうと『サーバーの管理者』が貴族から武士に交代したようなものだよ。",
    "review": "日付がきちんと書けているね。次は、筆算の位をたてにそろえてみよう。",
}

def answer(kind, req):
    prompt = build_prompt(kind, req)
    img = note_image_b64() if kind in ("hint", "review") else None
    for name, fn in (("cloud", ask_cloud), ("local", ask_local)):
        try:
            t0 = time.time()
            text = fn(prompt, img)
            if text:
                return name, text, round(time.time() - t0, 2)
        except (OSError, urllib.error.URLError, RuntimeError, ValueError, KeyError) as e:
            event("ai", "ai_provider_fail", provider=name, error=str(e)[:120])
    if kind == "voice":                      # offline: at least show that the teacher heard
        return "mock", f"「{req.get('text', '')}」って聞こえたよ。どこで止まっているか、もう少し教えてね。", 0.0
    return "mock", MOCK.get(kind, "いいね、その調子！"), 0.0


# ---------------- slides (science / social studies) ----------------
import re
SLIDE_SUBJECTS = cfg("SLIDE_SUBJECTS", ["理科", "社会"])
SLIDES_FILE = os.path.join(cfg("UI_DIR", "/data/tsukue/ui"), "slides.json")
SLIDE_SYS = (
    "あなたは小学生向けの授業スライドを作る先生です。暗記ではなく『なるほど！』と思える流れにします。"
    "出力はJSONだけ。説明文やコードブロックは付けない。形式: "
    '{"title":"…","slides":[ … ]}。slides は6〜8枚。使える type: '
    '{"type":"question","text":"つかみの問い"}, '
    '{"type":"analogy","title":"…","left":"ほんもの","right":"たとえ","pairs":[["…","…"]]}, '
    '{"type":"points","title":"…","items":["…"]}, '
    '{"type":"timeline","title":"…","items":[["年や順番","できごと"]]}, '
    '{"type":"diagram","title":"…","svg":"<svg viewBox=\\"0 0 400 240\\">…</svg>"}, '
    '{"type":"quiz","q":"…","choices":["…","…","…"],"answer":0,"explain":"…"}, '
    '{"type":"note","title":"ノートにこう書こう","lines":["…"]}。'
    "どのスライドにも次の2つを必ず付ける: "
    '"say": 先生が声で話す解説（話し言葉、2〜3文、80文字以内。画面の文字をそのまま読むのではなく、例や問いかけで補う。quiz では問題と選択肢を読む。英語や外国の名前はカタカナで書く。例: Roblox→ロブロックス）、'
    '"art": そのスライドの内容を表すイラストか図のSVG（<svg viewBox=\\"0 0 320 240\\">、丸・四角・線・多角形で描いた'
    'やさしい色のかわいい絵。文字は5文字以内のラベルだけ。2000文字以内）。'
    "ルール: 1行は30文字以内。たとえは子どもの好きなものを使う。SVG は図形と短い文字だけ"
    "（script・画像・外部リンクは禁止）。最後は必ず quiz と note で終える。"
)

def clean_svg(svg):
    svg = re.sub(r"(?is)<script.*?</script>", "", svg or "")
    svg = re.sub(r'(?i)\son\w+\s*=\s*"[^"]*"', "", svg)
    svg = re.sub(r"(?i)(href|xlink:href)\s*=\s*\"[^\"]*\"", "", svg)
    return svg if svg.strip().lower().startswith("<svg") else ""

ART_QUESTION = ('<svg viewBox="0 0 320 240"><circle cx="120" cy="140" r="70" fill="#ffd166"/>'
    '<circle cx="98" cy="125" r="8" fill="#333"/><circle cx="142" cy="125" r="8" fill="#333"/>'
    '<path d="M100 165 Q120 150 140 165" stroke="#333" stroke-width="5" fill="none"/>'
    '<ellipse cx="240" cy="70" rx="60" ry="45" fill="#fff" stroke="#3a7be0" stroke-width="5"/>'
    '<path d="M200 100 L180 130 L215 108z" fill="#fff" stroke="#3a7be0" stroke-width="5"/>'
    '<text x="240" y="92" font-size="60" text-anchor="middle" fill="#3a7be0" font-weight="bold">?</text></svg>')
ART_TARGET = ('<svg viewBox="0 0 320 240"><circle cx="150" cy="125" r="95" fill="#e0703a"/>'
    '<circle cx="150" cy="125" r="68" fill="#fff"/><circle cx="150" cy="125" r="42" fill="#e0703a"/>'
    '<circle cx="150" cy="125" r="16" fill="#fff"/><path d="M290 20 L156 120" stroke="#2e7d5b" stroke-width="8"/>'
    '<path d="M290 20 L270 22 L288 40z" fill="#2e7d5b"/></svg>')
ART_NOTE = ('<svg viewBox="0 0 320 240"><rect x="50" y="20" width="190" height="200" rx="10" fill="#fff" stroke="#3a7be0" stroke-width="5"/>'
    '<path d="M70 70 H220 M70 105 H220 M70 140 H220 M70 175 H220" stroke="#9cc3f0" stroke-width="4"/>'
    '<rect x="70" y="35" width="90" height="20" rx="4" fill="#ffd166"/>'
    '<g transform="rotate(35 250 150)"><rect x="235" y="60" width="26" height="140" fill="#2e7d5b"/>'
    '<path d="M235 200 L248 228 L261 200z" fill="#f4d19b"/></g></svg>')

def mock_deck(subject, topic):
    if "鎌倉" not in topic:                      # generic offline deck for any unit
        return {"title": f"{subject}「{topic}」", "slides": [
            {"type": "question", "text": f"「{topic}」って、どんなことだろう？", "art": ART_QUESTION,
             "say": f"きょうは{subject}の「{topic}」だよ。どんなことか、まずは予想してみよう。"},
            {"type": "points", "title": "きょうのめあて", "items": [f"{topic}の大事なところを3つ見つける", "ノートに図でまとめる"],
             "art": ART_TARGET, "say": "きょうのめあては2つ。大事なところを3つ見つけて、ノートに図でまとめよう。"},
            {"type": "note", "title": "ノートにこう書こう", "lines": ["日付と単元名を見出しに", "わかったことを3つ", "ぎもんを1つ"],
             "art": ART_NOTE, "say": "ノートには、日付と単元名を見出しにして、わかったことを3つ、ぎもんを1つ書こう。"},
        ]}
    return {"title": f"{subject}「{topic}」", "slides": [
        {"type": "question", "text": "800年前の日本で、いちばん強かったのはだれだろう？", "art": ART_QUESTION, "say": "800年前の日本で、いちばん強かったのはだれだと思う？ 天皇かな、武士かな。"},
        {"type": "analogy", "title": "Roblox でたとえると", "left": "鎌倉時代", "right": "Roblox", "say": "Roblox でたとえると、将軍はサーバーの管理者。御家人は管理者を手伝うメンバーだよ。",
         "pairs": [["天皇・貴族", "ゲームを作った会社"], ["将軍（源頼朝）", "サーバーの管理者"],
                   ["御家人（武士）", "管理者を手伝うメンバー"], ["土地", "もらえるアイテム"]]},
        {"type": "points", "title": "鎌倉幕府ってなに？", "items": [
            "武士がはじめて作った政府", "場所は鎌倉（いまの神奈川県）", "リーダーは源頼朝"]},
        {"type": "timeline", "title": "流れをつかもう", "items": [
            ["1185年ごろ", "源氏が平氏に勝つ"], ["1192年", "頼朝が征夷大将軍になる"], ["1221年", "承久の乱"]]},
        {"type": "diagram", "title": "ご恩と奉公", "svg":
            '<svg viewBox="0 0 400 240"><rect x="140" y="10" width="120" height="50" rx="10" fill="#2e7d5b"/>'
            '<text x="200" y="42" font-size="20" fill="#fff" text-anchor="middle">将軍</text>'
            '<rect x="140" y="170" width="120" height="50" rx="10" fill="#e0703a"/>'
            '<text x="200" y="202" font-size="20" fill="#fff" text-anchor="middle">御家人</text>'
            '<path d="M170 62 L170 166" stroke="#2e7d5b" stroke-width="6" marker-end="url(#a)"/>'
            '<path d="M230 168 L230 64" stroke="#e0703a" stroke-width="6" marker-end="url(#b)"/>'
            '<defs><marker id="a" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8z" fill="#2e7d5b"/></marker>'
            '<marker id="b" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8z" fill="#e0703a"/></marker></defs>'
            '<text x="60" y="120" font-size="18" fill="#2e7d5b">ご恩：土地</text>'
            '<text x="245" y="120" font-size="18" fill="#e0703a">奉公：戦う</text></svg>'},
        {"type": "quiz", "say": "クイズだよ。鎌倉幕府をひらいたのはだれ？ 源頼朝、織田信長、聖徳太子。", "q": "鎌倉幕府をひらいたのはだれ？", "choices": ["源頼朝", "織田信長", "聖徳太子"],
         "answer": 0, "explain": "源頼朝が1192年に征夷大将軍になったよ。"},
        {"type": "note", "title": "ノートにこう書こう", "lines": [
            "日付と『鎌倉幕府』を見出しに", "・武士がはじめて作った政府", "・将軍＝源頼朝", "・ご恩（土地）と奉公（戦う）の図"]},
    ]}

def parse_deck(text):
    m = re.search(r"\{.*\}", text, re.S)
    deck = json.loads(m.group(0))
    for sl in deck.get("slides", []):
        if sl.get("type") == "diagram":
            sl["svg"] = clean_svg(sl.get("svg", ""))
        if sl.get("art"):
            sl["art"] = clean_svg(sl["art"])
    return deck

DECK_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "decks")

def ready_deck(subject, topic):
    """Hand-made decks in app/decks/*.json (with "subject" and "topic"): no API call, checked content."""
    try:
        names = sorted(n for n in os.listdir(DECK_DIR) if n.endswith(".json"))
    except OSError:
        return None
    for n in names:
        try:
            d = json.load(open(os.path.join(DECK_DIR, n)))
        except (OSError, ValueError):
            continue
        t = d.get("topic", "")
        if d.get("subject") == subject and t and (t == topic or t in topic or topic in t):
            return d
    return None

def make_slides(subject, topic):
    prompt = (f"科目: {subject}、単元: {topic}。この子の好きなもの: {'、'.join(INTERESTS)}。"
              "小学生向けのスライドを作ってください。")
    deck, provider = ready_deck(subject, topic), "ready"
    for name, fn in () if deck else (("cloud", ask_cloud_sys), ("local", ask_local_sys)):
        try:
            deck = parse_deck(fn(prompt, SLIDE_SYS, 8000)); provider = name; break
        except Exception as e:            # bad JSON or network: fall through
            event("ai", "ai_provider_fail", provider=name, error=("slides: " + str(e))[:120])
    if not deck:
        deck, provider = mock_deck(subject, topic), "mock"
    deck.update(subject=subject, topic=topic, provider=provider, t=time.time())
    tmp = SLIDES_FILE + ".tmp"
    os.makedirs(os.path.dirname(SLIDES_FILE), exist_ok=True)
    with open(tmp, "w") as f:
        json.dump(deck, f, ensure_ascii=False)
    os.replace(tmp, SLIDES_FILE)
    event("ai", "slides_ready", subject=subject, topic=topic, provider=provider, n=len(deck.get("slides", [])))
    send(VOICE_PORT, "prewarm", texts=[sl.get("say", "") for sl in deck.get("slides", []) if sl.get("say")])

def ask_cloud_sys(prompt, system, max_tokens):
    key = read_key()
    if not key:
        raise RuntimeError("no api key")
    cloud_budget()
    body = {"model": MODEL, "max_tokens": max_tokens, "thinking": no_thinking(MODEL), "system": system,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json", "x-api-key": key,
                                          "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.load(r)
    return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")

def ask_local_sys(prompt, system, max_tokens):
    if not LOCAL_URL:
        raise RuntimeError("no local llm configured")
    body = {"model": LOCAL_MODEL, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    req = urllib.request.Request(LOCAL_URL, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["choices"][0]["message"]["content"]

slides_for = None   # (subject, topic) of the deck on screen

s = listen(AI_PORT)
AI_PRIO = rt_priority(int(cfg("AI_PRIO", 9)))     # the AI may be slow; it must not slow the lesson
event("ai", "ai_start", pid=os.getpid(), prio=AI_PRIO, model=MODEL, has_key=bool(read_key()), local=bool(LOCAL_URL))
last_req = 0.0
while True:
    data, _ = s.recvfrom(65536)
    try:
        m = json.loads(data)
    except ValueError:
        continue
    k = m.get("kind")
    if k == "context":
        ctx["subject"], ctx["topic"] = m.get("subject", ""), m.get("topic", "")
        if ctx["subject"] in SLIDE_SUBJECTS and slides_for != (ctx["subject"], ctx["topic"]):
            slides_for = (ctx["subject"], ctx["topic"])
            make_slides(*slides_for)
        continue
    if k == "slides":                       # manual request from the web UI
        make_slides(m.get("subject") or ctx["subject"] or "社会", m.get("topic") or ctx["topic"] or "鎌倉幕府")
        continue
    if k not in ("hint", "analogy", "review", "voice"):
        continue
    if possessed():                         # 憑依モード: the parent answers, not the AI
        event("ai", "ai_skip", req=k, why="possessed", text=m.get("text", ""))
        continue
    if k != "voice" and time.time() - last_req < 5:   # rate limit buttons; a spoken question always gets an answer
        continue
    last_req = time.time()
    provider, text, sec = answer(k, m)
    event("ai", "ai_reply", req=k, provider=provider, sec=sec, text=text)
