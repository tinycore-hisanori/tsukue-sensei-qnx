import json, os
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "decks")
F = 'font-family="sans-serif"'

# ---------- shared little pictures ----------
def train(x, y, c="#3a7be0", s=1.0):
    return (f'<g transform="translate({x} {y}) scale({s})">'
            f'<rect x="0" y="0" width="120" height="56" rx="14" fill="{c}"/>'
            f'<rect x="96" y="8" width="20" height="40" rx="8" fill="{c}"/>'
            '<rect x="12" y="10" width="22" height="18" rx="3" fill="#dff1ff"/>'
            '<rect x="42" y="10" width="22" height="18" rx="3" fill="#dff1ff"/>'
            '<rect x="72" y="10" width="22" height="18" rx="3" fill="#dff1ff"/>'
            '<rect x="0" y="36" width="120" height="6" fill="#ffd166"/>'
            '<circle cx="26" cy="60" r="10" fill="#444"/><circle cx="94" cy="60" r="10" fill="#444"/>'
            '<circle cx="26" cy="60" r="4" fill="#bbb"/><circle cx="94" cy="60" r="4" fill="#bbb"/></g>')

def battery(x, y, rot=0, s=1.0):
    return (f'<g transform="translate({x} {y}) rotate({rot}) scale({s})">'
            '<rect x="-40" y="-16" width="72" height="32" rx="5" fill="#333"/>'
            '<rect x="-40" y="-16" width="30" height="32" rx="5" fill="#e0703a"/>'
            '<rect x="32" y="-7" width="8" height="14" rx="2" fill="#999"/>'
            f'<text x="20" y="7" font-size="20" fill="#fff" text-anchor="middle" {F} font-weight="bold">+</text>'
            f'<text x="-26" y="7" font-size="22" fill="#fff" text-anchor="middle" {F} font-weight="bold">−</text></g>')

def motor(x, y, r=26, arrow=1):
    a = (f'<path d="M{x-r-10} {y-14} A{r+12} {r+12} 0 0 1 {x+r+10} {y-14}" stroke="#2e7d5b" stroke-width="5" fill="none"/>'
         f'<path d="M{x+r+10} {y-14} l-2 -14 l12 8z" fill="#2e7d5b"/>') if arrow > 0 else (
         f'<path d="M{x+r+10} {y-14} A{r+12} {r+12} 0 0 0 {x-r-10} {y-14}" stroke="#c0392b" stroke-width="5" fill="none"/>'
         f'<path d="M{x-r-10} {y-14} l2 -14 l-12 8z" fill="#c0392b"/>')
    return (f'<circle cx="{x}" cy="{y}" r="{r}" fill="#9aa5b1"/><circle cx="{x}" cy="{y}" r="{r-9}" fill="#d5dbe1"/>'
            f'<rect x="{x-4}" y="{y-r-12}" width="8" height="14" fill="#666"/>'
            f'<text x="{x}" y="{y+7}" font-size="18" text-anchor="middle" {F} fill="#333">M</text>' + a)

def svg(w, h, body):
    return f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg">{body}</svg>'

def mark(id_, c):
    return (f'<marker id="{id_}" markerWidth="8" markerHeight="8" refX="4" refY="4" orient="auto">'
            f'<path d="M0,0 L8,4 L0,8z" fill="{c}"/></marker>')

ART_NOTE = svg(320, 240, '<rect x="50" y="20" width="190" height="200" rx="10" fill="#fff" stroke="#3a7be0" stroke-width="5"/>'
    '<path d="M70 70 H220 M70 105 H220 M70 140 H220 M70 175 H220" stroke="#9cc3f0" stroke-width="4"/>'
    '<rect x="70" y="35" width="90" height="20" rx="4" fill="#ffd166"/>'
    '<g transform="rotate(35 250 150)"><rect x="235" y="60" width="26" height="140" fill="#2e7d5b"/>'
    '<path d="M235 200 L248 228 L261 200z" fill="#f4d19b"/></g>')

# ================= 理科「電流のはたらき」 =================
rail = '<rect x="0" y="196" width="320" height="10" fill="#8d6e63"/>' + ''.join(
    f'<rect x="{x}" y="206" width="14" height="10" fill="#a1887f"/>' for x in range(6, 320, 30))
q_art = svg(320, 240, rail + train(40, 128, "#3a7be0", 1.2) +
    battery(250, 60, 180, 0.9) +
    '<path d="M196 92 Q180 118 170 126" stroke="#c0392b" stroke-width="5" fill="none" stroke-dasharray="8 6"/>'
    f'<text x="262" y="118" font-size="46" fill="#c0392b" {F} font-weight="bold">?</text>')

loop_art = svg(320, 240,
    '<rect x="40" y="40" width="240" height="160" rx="30" fill="none" stroke="#e0703a" stroke-width="8"/>' +
    '<rect x="105" y="26" width="110" height="30" fill="#fdf6ec"/>' + battery(160, 40, 0, 1.0) +
    '<circle cx="160" cy="200" r="32" fill="#fdf6ec"/>' + motor(160, 200, 26, 1).replace('<path d="M', '<path opacity="0" d="M', 0) +
    ''.join(f'<path d="{d}" fill="#3a7be0"/>' for d in [
        "M282 105 l-12 -2 l10 16 l12 -16z", "M110 198 l2 -12 l-16 10 l16 10z",
        "M38 140 l-10 -14 l22 0z", "M215 40 l12 -10 l0 20z"]) +
    f'<text x="160" y="132" font-size="26" text-anchor="middle" fill="#3a7be0" {F} font-weight="bold">わ</text>')
# fix: arrows above drawn crudely; simpler explicit arrows
loop_art = svg(320, 240,
    '<defs>' + mark("lb", "#3a7be0") + '</defs>'
    '<rect x="40" y="40" width="240" height="160" rx="30" fill="none" stroke="#e0703a" stroke-width="8"/>'
    '<rect x="108" y="22" width="104" height="36" fill="#fdf6ec"/>' + battery(160, 40, 0, 1.0) +
    '<rect x="122" y="168" width="76" height="66" fill="#fdf6ec"/>' +
    f'<circle cx="160" cy="200" r="26" fill="#9aa5b1"/><circle cx="160" cy="200" r="17" fill="#d5dbe1"/>'
    f'<text x="160" y="207" font-size="18" text-anchor="middle" {F} fill="#333">M</text>'
    '<path d="M262 80 L262 150" stroke="#3a7be0" stroke-width="5" marker-end="url(#lb)"/>'
    '<path d="M100 182 L64 182" stroke="#3a7be0" stroke-width="5" marker-end="url(#lb)"/>'
    '<path d="M58 160 L58 90" stroke="#3a7be0" stroke-width="5" marker-end="url(#lb)"/>'
    f'<text x="160" y="128" font-size="24" text-anchor="middle" fill="#3a7be0" {F} font-weight="bold">電流</text>')

yamanote_art = svg(320, 240,
    '<ellipse cx="160" cy="120" rx="120" ry="85" fill="none" stroke="#7cc46b" stroke-width="12"/>'
    '<ellipse cx="160" cy="120" rx="120" ry="85" fill="none" stroke="#fff" stroke-width="2" stroke-dasharray="10 10"/>' +
    train(220, 44, "#7cc46b", 0.6) + train(40, 160, "#7cc46b", 0.6) +
    '<rect x="128" y="102" width="64" height="36" rx="6" fill="#fff" stroke="#999" stroke-width="3"/>'
    f'<text x="160" y="127" font-size="18" text-anchor="middle" {F} fill="#555">駅</text>')

dir_svg = svg(400, 240,
    '<defs>' + mark("ag", "#2e7d5b") + mark("ar", "#c0392b") + '</defs>'
    # left circuit
    '<rect x="20" y="60" width="160" height="120" rx="16" fill="none" stroke="#e0703a" stroke-width="6"/>'
    '<rect x="55" y="44" width="90" height="32" fill="#fdf6ec"/>' + battery(100, 60, 0, 0.9) +
    '<rect x="70" y="150" width="60" height="60" fill="#fdf6ec"/>'
    '<circle cx="100" cy="180" r="22" fill="#9aa5b1"/><circle cx="100" cy="180" r="14" fill="#d5dbe1"/>'
    '<path d="M76 214 A30 30 0 0 0 124 214" stroke="#2e7d5b" stroke-width="5" fill="none" marker-end="url(#ag)"/>'
    f'<text x="100" y="30" font-size="20" text-anchor="middle" {F} fill="#2e7d5b" font-weight="bold">前に進む</text>'
    # right circuit, battery flipped
    '<rect x="220" y="60" width="160" height="120" rx="16" fill="none" stroke="#e0703a" stroke-width="6"/>'
    '<rect x="255" y="44" width="90" height="32" fill="#fdf6ec"/>' + battery(300, 60, 180, 0.9) +
    '<rect x="270" y="150" width="60" height="60" fill="#fdf6ec"/>'
    '<circle cx="300" cy="180" r="22" fill="#9aa5b1"/><circle cx="300" cy="180" r="14" fill="#d5dbe1"/>'
    '<path d="M324 214 A30 30 0 0 1 276 214" stroke="#c0392b" stroke-width="5" fill="none" marker-end="url(#ar)"/>'
    f'<text x="300" y="30" font-size="20" text-anchor="middle" {F} fill="#c0392b" font-weight="bold">後ろに進む</text>'
    f'<text x="200" y="128" font-size="30" text-anchor="middle" {F} fill="#555">⇔</text>')

ser_par_svg = svg(400, 240,
    f'<text x="100" y="26" font-size="22" text-anchor="middle" {F} fill="#3a7be0" font-weight="bold">直列つなぎ</text>'
    '<rect x="20" y="50" width="160" height="130" rx="14" fill="none" stroke="#e0703a" stroke-width="6"/>'
    '<rect x="22" y="36" width="156" height="30" fill="#fdf6ec"/>' + battery(62, 50, 0, 0.75) + battery(138, 50, 0, 0.75) +
    '<rect x="70" y="160" width="60" height="44" fill="#fdf6ec"/>'
    '<circle cx="100" cy="180" r="20" fill="#9aa5b1"/><circle cx="100" cy="180" r="12" fill="#d5dbe1"/>'
    f'<text x="100" y="230" font-size="20" text-anchor="middle" {F} fill="#333">はやい！</text>'
    f'<text x="300" y="26" font-size="22" text-anchor="middle" {F} fill="#2e7d5b" font-weight="bold">へい列つなぎ</text>'
    '<rect x="220" y="50" width="160" height="130" rx="14" fill="none" stroke="#e0703a" stroke-width="6"/>'
    '<path d="M250 50 L250 104 L350 104 L350 50" fill="none" stroke="#e0703a" stroke-width="6"/>'
    '<rect x="266" y="36" width="68" height="30" fill="#fdf6ec"/>' + battery(300, 50, 0, 0.75) +
    '<rect x="266" y="90" width="68" height="30" fill="#fdf6ec"/>' + battery(300, 104, 0, 0.75) +
    '<rect x="270" y="160" width="60" height="44" fill="#fdf6ec"/>'
    '<circle cx="300" cy="180" r="20" fill="#9aa5b1"/><circle cx="300" cy="180" r="12" fill="#d5dbe1"/>'
    f'<text x="300" y="230" font-size="20" text-anchor="middle" {F} fill="#333">1個と同じ・長もち</text>')

meter_art = svg(320, 240,
    '<rect x="50" y="40" width="220" height="160" rx="18" fill="#fff" stroke="#555" stroke-width="5"/>'
    '<path d="M80 150 A80 80 0 0 1 240 150" fill="none" stroke="#999" stroke-width="4"/>'
    + ''.join(f'<path d="M{160+70*c:.0f} {150-70*s:.0f} L{160+82*c:.0f} {150-82*s:.0f}" stroke="#555" stroke-width="3"/>'
              for c, s in [(-1, 0), (-0.707, 0.707), (0, 1), (0.707, 0.707), (1, 0)]) +
    '<path d="M160 150 L215 100" stroke="#c0392b" stroke-width="5"/><circle cx="160" cy="150" r="8" fill="#333"/>'
    f'<text x="160" y="186" font-size="20" text-anchor="middle" {F} fill="#555">けん流計</text>')

race_art = svg(320, 240, rail + train(20, 128, "#e0703a", 1.0) +
    '<path d="M150 150 L190 150 M150 166 L200 166 M150 134 L180 134" stroke="#e0703a" stroke-width="4" stroke-linecap="round"/>' +
    battery(80, 60, 0, 0.8) + battery(160, 60, 0, 0.8) +
    f'<text x="250" y="110" font-size="40" {F}>💨</text>')

science = {"subject": "理科", "topic": "電流のはたらき", "title": "理科「電流のはたらき」", "slides": [
  {"type": "question", "text": "プラレールの電池を反対向きに入れたら、電車はどうなる？",
   "art": q_art,
   "say": "プラレールの電車、電池を反対向きに入れたらどうなると思う？ 動かない？ それとも何か変わるかな。"},
  {"type": "points", "title": "電気の通り道「回路」", "items": [
      "電気は かん電池の＋極から出る", "モーターを通って −極にもどる", "ぐるっと1つの「わ」になると流れる", "この流れを「電流」という"],
   "art": loop_art,
   "say": "電気は、かん電池のプラスきょくから出て、モーターを通って、マイナスきょくにもどってくるよ。ぐるっと輪になっていることが大事なんだ。"},
  {"type": "analogy", "title": "電車でたとえると", "left": "電気の回路", "right": "山手線", "pairs": [
      ["回路（電気の通り道）", "ぐるっと回る線路"], ["電流", "線路を走る電車"],
      ["導線が切れる", "線路がとぎれる → 止まる"], ["スイッチ", "ふみきり・ポイント"]],
   "art": yamanote_art,
   "say": "回路は山手線みたいなもの。輪っかの線路がつながっているから電車は走れる。どこか一か所でも線路がとぎれたら止まっちゃうよね。"},
  {"type": "diagram", "title": "電池の向きを変えると？", "svg": dir_svg,
   "say": "電池の向きを反対にすると、電流の向きが反対になる。だからモーターも反対に回って、電車はバックするんだ。"},
  {"type": "diagram", "title": "電池2こ、どうつなぐ？", "svg": ser_par_svg,
   "say": "直列つなぎは電流が大きくなって、モーターが速く回る。へい列つなぎは電池1こと同じくらいの速さだけど、長もちするよ。"},
  {"type": "points", "title": "電流の大きさと向きをはかる", "items": [
      "「けん流計」を回路のと中につなぐ", "はりのふれる向き ＝ 電流の向き", "はりのふれる大きさ ＝ 電流の大きさ"],
   "art": meter_art,
   "say": "電流は目に見えないから、けんりゅうけいではかるよ。はりがどっちにふれるかで向き、どれだけふれるかで大きさがわかるんだ。"},
  {"type": "quiz", "q": "かん電池2こを直列つなぎにすると、実験のモーターカーはどうなる？",
   "choices": ["速く走る", "同じ速さ", "止まる"], "answer": 0,
   "explain": "直列つなぎは電流が大きくなるから、モーターが速く回るよ。",
   "art": race_art,
   "say": "クイズだよ。かん電池2こを直列つなぎにすると、モーターカーはどうなる？ 速く走る、同じ速さ、止まる。"},
  {"type": "note", "title": "ノートにこう書こう", "lines": [
      "日付と『電流のはたらき』を見出しに", "・回路は＋極→モーター→−極の「わ」",
      "・電池の向きを変えると、電流もモーターも逆", "・直列＝速い　へい列＝同じ速さで長もち", "・回路の図をかいて、電流の向きに矢印"],
   "art": ART_NOTE,
   "say": "ノートには、回路の図をかいて、電流の向きに矢印をつけよう。直列は速い、へい列は長もち、もわすれずにね。"},
]}

# ================= 社会「都道府県の名前と位置」 =================
# A very simplified Japan: blocks per region, placed roughly where they are.
REG = [  # name, color, polygon points (viewBox 400x240)
  ("北海道", "#9cc3f0", "300,10 360,14 372,40 340,62 310,56 296,34"),
  ("東北",   "#7cc46b", "300,70 330,70 334,128 306,132 296,100"),
  ("関東",   "#ffd166", "300,136 332,134 336,162 304,166"),
  ("中部",   "#f4a261", "236,124 296,108 300,164 262,176 240,160"),
  ("近畿",   "#e76f51", "206,150 238,150 246,186 214,196 200,172"),
  ("中国",   "#b39ddb", "130,140 200,140 202,166 136,168"),
  ("四国",   "#80cbc4", "150,180 200,178 198,198 154,200"),
  ("九州",   "#f48fb1", "90,170 128,168 134,214 100,226 86,200"),
]
LBL = {"北海道": (334, 40), "東北": (316, 104), "関東": (318, 154), "中部": (268, 146),
       "近畿": (222, 176), "中国": (166, 158), "四国": (176, 194), "九州": (110, 200)}
map_svg = svg(400, 240, '<rect x="0" y="0" width="400" height="240" fill="#e8f4fd" rx="12"/>' + "".join(
    f'<polygon points="{p}" fill="{c}" stroke="#fff" stroke-width="3"/>' for _, c, p in REG) + "".join(
    f'<text x="{x}" y="{y}" font-size="13" text-anchor="middle" {F} fill="#222" font-weight="bold">{n}</text>'
    for n, (x, y) in LBL.items()) +
    f'<text x="20" y="40" font-size="20" {F} fill="#2e7d5b" font-weight="bold">8つの地方</text>'
    f'<text x="20" y="66" font-size="15" {F} fill="#555">47都道府県は</text>'
    f'<text x="20" y="86" font-size="15" {F} fill="#555">このどれかに入る</text>')

q2_art = svg(320, 240, '<rect x="0" y="0" width="320" height="240" fill="#e8f4fd" rx="12"/>' + "".join(
    f'<polygon points="{" ".join(f"{float(a)*0.8-40:.0f},{float(b)*0.8+30:.0f}" for a, b in (pt.split(",") for pt in p.split()))}" fill="{c}" stroke="#fff" stroke-width="2"/>'
    for _, c, p in REG) +
    f'<text x="70" y="70" font-size="60" {F} fill="#3a7be0" font-weight="bold">?</text>')

def shinkansen(x, y, s=1.0):
    return (f'<g transform="translate({x} {y}) scale({s})">'
            '<path d="M0 50 L0 20 Q0 6 14 6 L140 6 Q200 10 230 50 Z" fill="#fff" stroke="#444" stroke-width="3"/>'
            '<path d="M0 36 L222 36 L230 50 L0 50 Z" fill="#1f5fbf"/>'
            '<path d="M168 12 Q196 18 214 34 L168 34 Z" fill="#334"/>'
            + "".join(f'<rect x="{wx}" y="14" width="18" height="12" rx="2" fill="#9cc3f0"/>' for wx in (16, 44, 72, 100, 128)) +
            '<circle cx="40" cy="54" r="8" fill="#444"/><circle cx="180" cy="54" r="8" fill="#444"/></g>')

shin_art = svg(320, 240, '<rect x="0" y="182" width="320" height="8" fill="#8d6e63"/>' + shinkansen(30, 120, 1.15) +
    '<circle cx="255" cy="55" r="28" fill="#ffd166"/>'
    '<path d="M40 110 L280 110" stroke="#ccc" stroke-width="3" stroke-dasharray="10 8"/>')

game_map_art = svg(320, 240, '<rect x="10" y="10" width="300" height="220" rx="16" fill="#e8f4fd"/>'
    '<rect x="30" y="30" width="120" height="80" rx="12" fill="#7cc46b"/><rect x="170" y="30" width="120" height="80" rx="12" fill="#ffd166"/>'
    '<rect x="30" y="130" width="120" height="80" rx="12" fill="#f4a261"/><rect x="170" y="130" width="120" height="80" rx="12" fill="#b39ddb"/>'
    + "".join(f'<circle cx="{x}" cy="{y}" r="9" fill="#fff" stroke="#333" stroke-width="3"/>'
              for x, y in [(70, 70), (110, 60), (210, 80), (250, 55), (60, 170), (120, 180), (220, 160), (260, 190)]) +
    '<path d="M110 60 L210 80 L220 160 L120 180 L60 170" fill="none" stroke="#c0392b" stroke-width="4" stroke-dasharray="8 6"/>'
    '<path d="M240 40 l8 16 l18 2 l-13 12 l4 18 l-17 -9 l-17 9 l4 -18 l-13 -12 l18 -2z" fill="#e0703a"/>')

inland_art = svg(320, 240, '<rect x="0" y="0" width="320" height="240" fill="#9cc3f0" rx="12"/>'
    '<path d="M30 200 Q60 60 180 40 Q290 30 290 120 Q280 210 160 214 Q80 220 30 200z" fill="#c8e6a0"/>'
    '<path d="M110 160 Q130 100 190 100 Q230 110 220 150 Q200 180 150 180z" fill="#ffd166" stroke="#e0703a" stroke-width="4"/>'
    f'<text x="168" y="148" font-size="22" text-anchor="middle" {F} fill="#333" font-weight="bold">海なし</text>'
    f'<text x="60" y="40" font-size="22" {F} fill="#1f5fbf">うみ</text>')


STOPS = [("東京", "東京都"), ("新横浜", "神奈川県"), ("静岡", "静岡県"), ("名古屋", "愛知県"),
         ("岐阜羽島", "岐阜県"), ("米原", "滋賀県"), ("京都", "京都府"), ("新大阪", "大阪府")]
PC = ["#ffd166", "#ffd166", "#f4a261", "#f4a261", "#f4a261", "#e76f51", "#e76f51", "#e76f51"]
route_svg = svg(400, 240, '<rect x="0" y="0" width="400" height="240" rx="12" fill="#e8f4fd"/>'
    '<path d="M28 150 L372 150" stroke="#1f5fbf" stroke-width="8" stroke-linecap="round"/>' + '<g transform="translate(370 0) scale(-1 1)">' + shinkansen(20, 22, 0.5) + '</g>' +
    f'<text x="20" y="40" font-size="14" {F} fill="#555">← 西（大阪）</text>'
    f'<text x="380" y="80" font-size="14" text-anchor="end" {F} fill="#555">東（東京）→</text>' + "".join(
    f'<circle cx="{372-k*49.1:.0f}" cy="150" r="9" fill="#fff" stroke="#1f5fbf" stroke-width="4"/>'
    f'<text x="{372-k*49.1:.0f}" y="{128 if k%2==0 else 118}" font-size="13" text-anchor="middle" {F} fill="#1f5fbf" font-weight="bold">{st}</text>'
    f'<rect x="{372-k*49.1-24:.0f}" y="{170 if k%2==0 else 198}" width="48" height="22" rx="6" fill="{PC[k]}"/>'
    f'<text x="{372-k*49.1:.0f}" y="{186 if k%2==0 else 214}" font-size="11" text-anchor="middle" {F} fill="#222">{pr}</text>'
    for k, (st, pr) in enumerate(STOPS)))

social = {"subject": "社会", "topic": "都道府県の名前と位置", "title": "社会「都道府県の名前と位置」", "slides": [
  {"type": "question", "text": "日本には、都道府県がいくつあるかな？",
   "art": q2_art,
   "say": "日本には、都道府県がいくつあると思う？ 10こ？ 30こ？ 予想してから次を見てね。"},
  {"type": "points", "title": "47都道府県", "items": [
      "全部で47こ（1都・1道・2府・43県）", "都＝東京都　道＝北海道", "府＝大阪府・京都府", "それ以外の43こが「県」"],
   "art": q2_art.replace('>?</text>', '>47</text>').replace('x="70" y="70" font-size="60"', 'x="40" y="70" font-size="56"'),
   "say": "日本の都道府県は47こ。都は東京都、道は北海道、府は大阪府と京都府。のこりの43こが県だよ。"},
  {"type": "diagram", "title": "日本は8つの地方に分かれる", "svg": map_svg,
   "say": "47の都道府県は、北海道、東北、関東、中部、近畿、中国、四国、九州の8つの地方に分けられるよ。ぼくらの東京都は関東地方だね。"},
  {"type": "analogy", "title": "ゲームのマップでたとえると", "left": "日本地図", "right": "ゲームのマップ", "pairs": [
      ["地方（8つ）", "エリア・ワールド"], ["都道府県（47）", "ステージ"],
      ["県庁所在地", "ステージの拠点の町"], ["新幹線", "ファストトラベル"]],
   "art": game_map_art,
   "say": "日本地図をゲームのマップにたとえると、地方はワールド、都道府県はステージ、県庁所在地は拠点の町。新幹線はファストトラベルだね。"},
  {"type": "diagram", "title": "東海道新幹線で東京から新大阪へ", "svg": route_svg,
   "say": "東海道新幹線で東京から新大阪まで行くと、8つの都府県を通るよ。駅の名前と県の名前をセットで覚えると、位置もわかるんだ。"},
  {"type": "points", "title": "海に面していない県は8つ", "items": [
      "栃木・群馬・埼玉（関東）", "山梨・長野・岐阜（中部）", "滋賀・奈良（近畿）", "地図で「海なし県」をさがそう"],
   "art": inland_art,
   "say": "海に面していない県は8つだけ。関東の栃木、群馬、埼玉。中部の山梨、長野、岐阜。近畿の滋賀と奈良。地図でさがしてみよう。"},
  {"type": "quiz", "q": "東海道新幹線で東京から新大阪まで行くとき、通らない県はどれ？",
   "choices": ["神奈川県", "長野県", "滋賀県"], "answer": 1,
   "explain": "長野県は通らないよ。長野へは北陸新幹線で行くんだ。",
   "art": shin_art,
   "say": "クイズだよ。東海道新幹線で東京から新大阪まで行くとき、通らない県はどれ？ 神奈川県、長野県、滋賀県。"},
  {"type": "note", "title": "ノートにこう書こう", "lines": [
      "日付と『都道府県の名前と位置』を見出しに", "・47都道府県＝1都1道2府43県", "・8つの地方の名前",
      "・東海道新幹線の駅と県を順番に", "・白地図に海なし県をぬる"],
   "art": ART_NOTE,
   "say": "ノートには、47都道府県と8つの地方を書こう。東海道新幹線の駅と県を順番に書いて、白地図に海なし県をぬってみてね。"},
]}

for d in (science, social):
    for sl in d["slides"]:
        assert len(sl["say"]) <= 90, (sl["say"], len(sl["say"]))
    fn = os.path.join(OUT, {"理科": "g4_rika_denryu.json", "社会": "g4_shakai_todofuken.json"}[d["subject"]])
    json.dump(d, open(fn, "w"), ensure_ascii=False, indent=1)
    print(fn, len(d["slides"]))
