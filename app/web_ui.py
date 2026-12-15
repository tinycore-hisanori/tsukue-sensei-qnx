"""web_ui: pages served from the Pi on the home network.
  /        child page: current lesson, teacher's message, 3 buttons
  /slides  slide deck for the small monitor (理科・社会), with quizzes.
           No touch panel needed: physical buttons send UDP commands to UI_PORT.
  /parent  parent page: today's summary from the event log
  /plan    parent page: grade / goal (school, entrance exam, both) -> learning plan
LAN only (no login yet) -- do not expose this port to the internet."""
import urllib.request, urllib.error, html, json, os, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from common import send, event, cfg, listen, possessed, set_possess, paused, set_pause, LIVE_AUDIO_PORT, AI_PORT, CAM_PORT, UI_DIR, UI_PORT, VOICE_PORT, EAR_PORT
import threading

PORT = int(cfg("WEB_PORT", "8080"))
LOG_DIR = "/data/tsukue/log"

CHILD = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>つくえ先生</title>
<style>
body{font-family:sans-serif;margin:0;background:#fdf8ef;color:#333}
header{background:#2e7d5b;color:#fff;padding:14px 18px;font-size:20px}
#now{padding:18px;font-size:22px}
#msg{margin:0 18px;padding:18px;background:#fff;border-radius:16px;font-size:24px;line-height:1.6;min-height:90px;box-shadow:0 2px 6px #0002}
#stall{margin:12px 18px;color:#b35400;font-size:18px;min-height:24px}
.btns{display:flex;gap:12px;padding:18px;flex-wrap:wrap}
button{flex:1;min-width:140px;font-size:22px;padding:18px;border:0;border-radius:14px;color:#fff}
#hint{background:#e0703a}#analogy{background:#3a7be0}#review{background:#7a52c7}
</style>
<header>つくえ先生</header>
<div id="now">…</div>
<div id="msg">こんにちは！ はじまるまで待っててね。</div>
<div id="stall"></div>
<div class="btns">
<button id="hint" onclick="ask('hint')">わからない</button>
<button id="analogy" onclick="ask('analogy')">たとえて！</button>
<button id="review" onclick="ask('review')">ノート見て</button>
</div>
<script>
const label={lesson:"じゅぎょう中",break:"休み時間",off:"今日はおしまい"};
async function tick(){try{const n=await (await fetch('/api/now')).json();
document.getElementById('now').textContent=(n.period?n.period+'時間目 ':'')+(n.subject||'')+' '+(n.topic||'')+' ／ '+(label[n.state]||n.state);
if(n.message)document.getElementById('msg').textContent=n.message;
document.getElementById('stall').textContent=n.stall?'先生: 手が止まってるかな？':'';}catch(e){}}
async function ask(k){document.getElementById('msg').textContent='先生が考え中…';await fetch('/api/ask?kind='+k,{method:'POST'});}
setInterval(tick,2000);tick();
</script></html>"""


SLIDES = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>つくえ先生 スライド</title>
<style>
html,body{margin:0;height:100%;background:#fdf8ef;font-family:sans-serif;color:#333}
#bar{display:flex;justify-content:space-between;align-items:center;background:#2e7d5b;color:#fff;padding:8px 16px;font-size:18px}
#stage{height:calc(100% - 110px);display:flex;align-items:center;justify-content:center;padding:10px 24px;box-sizing:border-box}
.card{width:100%;max-width:1000px}
h1{font-size:40px;margin:0 0 18px;color:#2e7d5b}
.big{font-size:44px;line-height:1.5;text-align:center}
ul{font-size:32px;line-height:1.7;margin:0;padding-left:1.2em}
table{width:100%;border-collapse:separate;border-spacing:0 10px;font-size:30px}
td{padding:10px 16px;background:#fff;border-radius:12px}
td.arrow{background:none;text-align:center;color:#e0703a;width:60px}
th{font-size:22px;color:#777;text-align:left;padding:0 16px}
.tl td:first-child{color:#3a7be0;font-weight:bold;white-space:nowrap}
.choices{display:flex;gap:16px;flex-wrap:wrap;margin-top:20px}
.choices button{flex:1;min-width:200px;font-size:30px;padding:22px;border:0;border-radius:16px;background:#3a7be0;color:#fff}
.ok{background:#2e9d5b!important}.ng{background:#c0392b!important}
#explain{font-size:28px;margin-top:16px;min-height:40px}
.note{background:#fff;border:2px dashed #999;border-radius:12px;padding:16px 24px;font-size:30px;line-height:1.8}
svg{width:100%;max-height:60vh}
.row{display:flex;gap:28px;align-items:center}.row>.txt{flex:1;min-width:0}
.art{flex:0 0 40%}.art svg{width:100%;height:auto;max-height:62vh}
#nav{display:flex;gap:12px;padding:8px 16px}
#nav button{flex:1;font-size:24px;padding:12px;border:0;border-radius:12px;background:#ddd}
</style>
<div id="bar"><span id="ttl">スライド</span><span id="pg"></span></div>
<div id="stage"><div class="card" id="card">準備中…</div></div>
<div id="nav"><button onclick="go(-1)">◀ まえ</button><button onclick="go(1)">つぎ ▶</button></div>
<script>
let deck=null,i=0,stamp=0;
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function render(){if(!deck||!deck.slides||!deck.slides.length)return;
 const s=deck.slides[i];document.getElementById('ttl').textContent=deck.title||'';
 document.getElementById('pg').textContent=(i+1)+' / '+deck.slides.length;let h='';
 if(s.type==='question')h=`<div class="big">🤔<br>${esc(s.text)}</div>`;
 else if(s.type==='points')h=`<h1>${esc(s.title)}</h1><ul>${(s.items||[]).map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`;
 else if(s.type==='analogy')h=`<h1>${esc(s.title)}</h1><table><tr><th>${esc(s.left)}</th><th></th><th>${esc(s.right)}</th></tr>${(s.pairs||[]).map(p=>`<tr><td>${esc(p[0])}</td><td class="arrow">＝</td><td>${esc(p[1])}</td></tr>`).join('')}</table>`;
 else if(s.type==='timeline')h=`<h1>${esc(s.title)}</h1><table class="tl">${(s.items||[]).map(p=>`<tr><td>${esc(p[0])}</td><td>${esc(p[1])}</td></tr>`).join('')}</table>`;
 else if(s.type==='diagram')h=`<h1>${esc(s.title)}</h1>${s.svg||''}`;
 else if(s.type==='quiz')h=`<h1>クイズ！</h1><div class="big" style="text-align:left">${esc(s.q)}</div><div class="choices">${(s.choices||[]).map((c,n)=>`<button onclick="quiz(this,${n})">${esc(c)}</button>`).join('')}</div><div id="explain"></div>`;
 else if(s.type==='note')h=`<h1>${esc(s.title)}</h1><div class="note">${(s.lines||[]).map(esc).join('<br>')}</div>`;
 else h=`<div class="big">${esc(s.text||'')}</div>`;
 if(s.art&&s.type!=='diagram')h=`<div class="row"><div class="txt">${h}</div><div class="art">${s.art}</div></div>`;
 document.getElementById('card').innerHTML=h;
 fetch('/api/slide_seen?n='+i,{method:'POST'});}
function quiz(b,n){const s=deck.slides[i],ok=n===s.answer;b.classList.add(ok?'ok':'ng');
 document.getElementById('explain').textContent=(ok?'せいかい！ ':'ざんねん… ')+(s.explain||'');
 fetch('/api/quiz?ok='+(ok?1:0)+'&n='+i,{method:'POST'});}
function go(d){if(!deck)return;i=Math.max(0,Math.min(deck.slides.length-1,i+d));render();}
let cseq=-1;
async function ctl(){try{const a=await (await fetch('/api/control?since='+Math.max(cseq,0))).json();
 if(cseq<0){cseq=a.length?a[a.length-1].seq:0;return;}
 for(const c of a){cseq=c.seq;
  if(c.cmd==='next')go(1);else if(c.cmd==='prev')go(-1);
  else if(c.cmd.startsWith('choice')){const b=document.querySelectorAll('.choices button')[+c.cmd.slice(6)];if(b)b.click();}
  else if(c.cmd.startsWith('btn'))btn('ABC'.indexOf(c.cmd[3]));}}catch(e){}}
// M5Stack A/B/C: on an unanswered quiz = choice 1/2/3, otherwise A=back, B=hint, C=next
function btn(k){const s=deck&&deck.slides[i];
 if(s&&s.type==='quiz'&&!document.querySelector('.choices .ok,.choices .ng')){const b=document.querySelectorAll('.choices button')[k];if(b){b.click();return;}}
 if(k===0)go(-1);else if(k===2)go(1);else fetch('/api/listen',{method:'POST'});}
setInterval(ctl,300);
document.addEventListener('keydown',e=>{if(e.key==='ArrowRight'||e.key===' ')go(1);if(e.key==='ArrowLeft')go(-1);});
async function poll(){try{const d=await (await fetch('/api/slides')).json();if(d.t&&d.t!==stamp){deck=d;stamp=d.t;i=0;render();}}catch(e){}}
setInterval(poll,3000);poll();
</script></html>"""

PLAN_FORM = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>学習計画</title>
<style>body{font-family:sans-serif;margin:16px;color:#333;max-width:720px}label{display:block;margin:12px 0 4px}
input,select{font-size:18px;padding:6px;width:100%%;box-sizing:border-box}button{margin-top:16px;font-size:20px;padding:12px 20px}
td{padding:4px 8px;border-bottom:1px solid #ddd}.m{color:#fff;border-radius:6px;padding:2px 6px;font-size:13px}
.school{background:#2e7d5b}.exam{background:#c0392b}.review{background:#888}</style>
<h2>学習計画の設定</h2>
<form method="post" action="/api/profile">
<label>学年</label><select name="grade">%(grades)s</select>
<label>目標</label><select name="goal">%(goals)s</select>
<label>苦手な教科（読点区切り）</label><input name="weak" value="%(weak)s">
<label>好きなもの（たとえ話に使う・読点区切り）</label><input name="interests" value="%(interests)s">
<label>1日の勉強時間（分）</label><input name="minutes_per_day" type="number" value="%(minutes)s">
<label>教科書の会社（わかれば）</label><input name="publisher" value="%(publisher)s">
<button>保存して計画を作る</button></form>
<h3>いまの計画（%(source)s）</h3><table>%(plan_rows)s</table>
<h3>きょうの時間割</h3><table>%(today_rows)s</table>
<p style="color:#777">新しい計画は、次に時間割が始まるとき（翌日、または再起動後）から反映されます。</p></html>"""

def plan_page():
    def load(p, d):
        try:
            return json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            return d
    prof = load("/data/tsukue/profile.json", {"grade": 4, "goal": "both", "weak": [], "interests": ["Roblox"], "minutes_per_day": 90, "publisher": ""})
    plan = load("/data/tsukue/plan.json", {"subjects": [], "source": "未作成"})
    sched = load("/data/tsukue/app/schedule.json", {"periods": []})
    e = html.escape
    opt = lambda vals, cur: "".join(f'<option value="{v}"{" selected" if str(v) == str(cur) else ""}>{lab}</option>' for v, lab in vals)
    label = {"school": "学校", "exam": "受験", "review": "復習"}
    rows = "".join(f"<tr><td>{e(s['subject'])}</td><td><span class='m school'>学校</span> {e(s.get('school_unit',''))}</td>"
                   f"<td>{('<span class=\"m exam\">受験</span> ' + e(s['exam_unit'])) if s.get('exam_unit') else ''}</td>"
                   f"<td><span class='m review'>復習</span> {e(s.get('review_unit',''))}</td></tr>" for s in plan.get("subjects", []))
    today = "".join(f"<tr><td>{i}時間目</td><td>{e(p['subject'])}</td><td>{e(p['topic'])}</td>"
                    f"<td><span class='m {p.get('mode','school')}'>{label.get(p.get('mode'),'')}</span></td><td>{p['minutes']}分</td></tr>"
                    for i, p in enumerate(sched.get("periods", []), 1))
    return PLAN_FORM % dict(
        grades=opt([(g, f"小学{g}年") for g in range(1, 7)], prof.get("grade", 4)),
        goals=opt([("school", "学校の授業についていく"), ("exam", "中学受験"), ("both", "両方")], prof.get("goal", "both")),
        weak=e("、".join(prof.get("weak", []))), interests=e("、".join(prof.get("interests", []))),
        minutes=prof.get("minutes_per_day", 90), publisher=e(prof.get("publisher", "")),
        source={"ai": "AIが作成", "rule": "学習指導要領の順番で自動作成"}.get(plan.get("source"), plan.get("source", "")),
        plan_rows=rows, today_rows=today)

POSSESS = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,interactive-widget=resizes-content"><title>つくえ先生 憑依モード</title>
<link rel="manifest" href="/api/possess/pwa/manifest.webmanifest" crossorigin="use-credentials">
<meta name="theme-color" content="#b5462e">
<meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="つくえ先生"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="apple-touch-icon" href="/api/possess/pwa/apple-touch-icon.png"><link rel="icon" href="/api/possess/pwa/icon-192.png">
<style>
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{font-family:sans-serif;background:#f6f3ec;color:#333;height:100dvh;overflow:hidden;
 display:grid;grid-template-columns:1fr;grid-template-rows:auto auto auto 1fr auto;
 grid-template-areas:"hd" "live" "ctl" "feed" "form"}
header{grid-area:hd;padding:8px 12px;background:#2e7d5b;color:#fff;display:flex;justify-content:space-between;align-items:center;gap:8px}
header.on{background:#b5462e}
#st{font-size:15px}
#sw{font-size:14px;padding:7px 12px;border:0;border-radius:18px;background:#fff;color:#333;white-space:nowrap}
#live{grid-area:live;position:relative;background:#000;display:none}
#live img,#live video{width:100%;height:36dvh;object-fit:contain;display:block;background:#000}#live video{display:none}
#via{position:absolute;left:8px;top:8px;font-size:11px;color:#fff;background:#0008;padding:1px 6px;border-radius:6px}
#mode{position:absolute;right:8px;top:8px;font-size:12px;padding:4px 10px;border:0;border-radius:12px;background:#fffd}
#snd{position:absolute;right:8px;bottom:8px;font-size:14px;padding:7px 12px;border:0;border-radius:16px;background:#fff}
#ctl{grid-area:ctl;background:#fff;border-bottom:1px solid #ddd}
#tabs{display:flex;border-bottom:1px solid #eee}
#tabs button{flex:1;font-size:13px;padding:7px 0;border:0;background:none;color:#777;border-bottom:3px solid transparent}
#tabs button.sel{color:#b5462e;font-weight:bold;border-bottom-color:#b5462e}
.bar{display:none;gap:6px;padding:7px 10px;overflow-x:auto;scrollbar-width:thin}
.bar.sel{display:flex}
.bar button{white-space:nowrap;font-size:14px;padding:6px 10px;border:1px solid #ccc;border-radius:14px;background:#fafafa}
.sw{width:32px;height:32px;border-radius:50%;border:2px solid #999;flex:none}
#feed{grid-area:feed;overflow-y:auto;overscroll-behavior:contain;padding:6px 12px 10px;min-height:0}
.m{max-width:82%;margin:8px 0;padding:9px 12px;border-radius:14px;line-height:1.45;word-break:break-all}
.kid{background:#fff;border:1px solid #ddd}.me{background:#d8f0e1;margin-left:auto}.ai{background:#eee;margin-left:auto;color:#666}
.sys{font-size:12px;color:#888;text-align:center;max-width:100%}.t{font-size:11px;color:#999;display:block}
form{grid-area:form;background:#fff;border-top:1px solid #ddd;padding:6px 10px 8px;margin:0}
.row{display:flex;gap:8px;align-items:stretch}
textarea{flex:1;font-size:17px;height:52px;border-radius:10px;border:1px solid #bbb;padding:6px 8px;resize:none;font-family:inherit}
#go{flex:none;width:96px;font-size:15px;border:0;border-radius:10px;background:#b5462e;color:#fff}
.emo{display:flex;gap:6px;margin-top:6px}.emo label{flex:1;text-align:center;padding:4px 0;border:1px solid #bbb;border-radius:10px;font-size:13px}
.emo input{display:none}.emo input:checked+span{font-weight:bold;color:#b5462e}
/* PC / tablet landscape: video + controls on the left, conversation on the right */
@media (min-width:900px){
 body{grid-template-columns:minmax(0,3fr) minmax(340px,2fr);grid-template-rows:auto auto 1fr auto;
  grid-template-areas:"hd hd" "live feed" "ctl feed" "ctl form"}
 #live img,#live video{height:auto;max-height:calc(100dvh - 190px)}
 #ctl{border-bottom:0;border-right:1px solid #ddd;align-self:stretch}
 .bar{flex-wrap:wrap;overflow:visible}
 #feed{border-left:1px solid #ddd}
 form{border-left:1px solid #ddd}
}
</style>
<header id="hd"><b id="st">AI先生がしゃべっています</b><button id="sw">憑依する</button></header>
<div id="live"><video id="vid" autoplay playsinline muted></video><img id="cam" alt="カメラ"><span id="via"></span><button id="mode" type="button">⇄ HLS</button><button id="snd">🔊 音を聞く</button></div>
<div id="ctl">
 <div id="tabs"><button type="button" data-b="qk" class="sel">定型文</button><button type="button" data-b="faces">表情</button><button type="button" data-b="colors">色</button><button type="button" data-b="voices">声</button><button type="button" data-b="lessons">教科</button><button type="button" data-b="pause">休憩</button></div>
 <div class="bar sel" id="qk"></div>
 <div class="bar" id="faces"></div>
 <div class="bar" id="colors"></div>
 <div class="bar" id="voices"></div>
 <div class="bar" id="lessons"></div>
 <div class="bar" id="pause"></div>
</div>
<div id="feed"></div>
<form id="f">
 <div class="row">
  <textarea id="tx" placeholder="先生の声でしゃべります（Enterで送信・Shift+Enterで改行）"></textarea>
  <button id="go">しゃべらせる</button>
 </div>
 <div class="emo">
  <label><input type="radio" name="emo" value="neutral" checked><span>ふつう</span></label>
  <label><input type="radio" name="emo" value="happy"><span>うれしい</span></label>
  <label><input type="radio" name="emo" value="sad"><span>かなしい</span></label>
  <label><input type="radio" name="emo" value="angry"><span>おこる</span></label>
 </div>
</form>
<script>
let since=0,on=false,ac=null,reader=null;const mine=new Set();
const Q=["がんばってるね！","いま何をしてるの？","あと5分で休けいだよ","よくできました！","ちょっと休もうか","おやつあるよ"];
const F=[["neutral","😐 ふつう"],["happy","😊 にこにこ"],["sad","😢 かなしい"],["doubt","🤔 はてな"],["angry","😠 おこる"],["sleepy","😪 ねむい"]];
const C=["#000","#fdb8c0","#9edcea","#2c8a50","#ffe000","#000088"];
const V=[["teacher","🗣 先生の声"],["high","⬆ たかい声"],["low","⬇ ひくい声"],["slow","🐢 ゆっくり"],["fast","🐇 はやくち"],["robot","🤖 ロボット"]];
let style='teacher';
for(const [k,l] of V){const b=document.createElement('button');b.type='button';b.textContent=l;b.dataset.k=k;
 b.onclick=()=>{style=k;for(const x of voices.children)x.style.fontWeight=x.dataset.k==k?'bold':'normal';
  for(const x of voices.children)x.style.borderColor=x.dataset.k==k?'#b5462e':'#ccc'};voices.appendChild(b)}
voices.children[0].click();
for(const q of Q){const b=document.createElement('button');b.type='button';b.textContent=q;b.onclick=()=>{tx.value=q;tx.focus()};qk.appendChild(b)}
for(const [k,l] of F){const b=document.createElement('button');b.type='button';b.textContent=l;b.onclick=()=>post('/api/possess/face?f='+k);faces.appendChild(b)}
C.forEach((c,i)=>{const b=document.createElement('button');b.type='button';b.className='sw';b.style.background=c;b.title='色 '+i;b.onclick=()=>post('/api/possess/color?c='+i);colors.appendChild(b)});
function post(u,body){return fetch(u,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body||''})}
function add(cls,txt,t){const d=document.createElement('div');d.className='m '+cls;
 d.innerHTML='<span class="t">'+new Date(t*1000).toLocaleTimeString().slice(0,5)+'</span>';d.appendChild(document.createTextNode(txt));
 const stick=feed.scrollHeight-feed.scrollTop-feed.clientHeight<80;
 feed.appendChild(d);if(stick)feed.scrollTop=feed.scrollHeight}
for(const t of tabs.children)t.onclick=()=>{for(const x of tabs.children){x.classList.toggle('sel',x===t);
 document.getElementById(x.dataset.b).classList.toggle('sel',x===t)}};
tx.addEventListener('keydown',e=>{if(e.key=='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(pointer:fine)').matches){e.preventDefault();f.requestSubmit()}});
let pc=null;
function mjpeg(){vid.style.display='none';cam.style.display='block';cam.src='/api/possess/cam.mjpg?'+Date.now();via.textContent='MJPEG'}
async function webrtc(tries,g){if(g===undefined)g=gen;         // WebRTC from tsukue_rtc on QNX; MJPEG if it does not come up
 try{if(g!==gen)return;stopRtc();pc=new RTCPeerConnection();pc.addTransceiver('video',{direction:'recvonly'});pc.addTransceiver('audio',{direction:'recvonly'});
  pc.ontrack=e=>{if(g!==gen)return;if(e.streams[0])vid.srcObject=e.streams[0];else{if(!vid.srcObject)vid.srcObject=new MediaStream();vid.srcObject.addTrack(e.track)}vid.style.display='block';cam.style.display='none';cam.src='';via.textContent='WebRTC'};
  const me=pc;pc.onconnectionstatechange=()=>{if(me===pc&&me.connectionState=='failed'&&on)setTimeout(()=>on&&me===pc&&g===gen&&webrtc(2,g),3000)};
  await pc.setLocalDescription(await pc.createOffer());
  await new Promise(r=>{if(pc.iceGatheringState=='complete')return r();pc.onicegatheringstatechange=()=>pc.iceGatheringState=='complete'&&r();setTimeout(r,1500)});
  const r=await fetch('/api/possess/whep',{method:'POST',headers:{'Content-Type':'application/sdp'},body:pc.localDescription.sdp});
  if(!r.ok)throw new Error('whep '+r.status);
  await pc.setRemoteDescription({type:'answer',sdp:await r.text()});
  setTimeout(()=>{if(g===gen&&on&&pc&&pc.connectionState!='connected')mjpeg()},8000);
 }catch(e){if(g!==gen)return;clog({webrtc:String(e),tries});if(tries<4&&on)setTimeout(()=>webrtc(tries+1,g),1500);else mjpeg()}}
const lan=/^(localhost|127\\.|10\\.|192\\.168\\.|172\\.(1[6-9]|2\\d|3[01])\\.)|\\.local$/.test(location.hostname);
let hlsp=null,want=(()=>{try{return localStorage.getItem('tsukue_stream')||(lan?'webrtc':'hls')}catch(e){return lan?'webrtc':'hls'}})();  // outside the home: HLS (no TURN needed)
function modeLabel(){mode.textContent=want=='hls'?'⇄ WebRTC':'⇄ HLS'}
modeLabel();
mode.onclick=()=>{want=want=='hls'?'webrtc':'hls';try{localStorage.setItem('tsukue_stream',want)}catch(e){};modeLabel();if(on)start()};
let gen=0;                            // bumped on every switch: stale retries of the other mode give up
function start(){gen++;stopRtc();cam.src='';if(want=='hls')hlsPlay(0,gen);else webrtc(0,gen)}
function loadHlsJs(){return window.Hls?Promise.resolve():new Promise((ok,ng)=>{const sc=document.createElement('script');
 sc.src='https://cdn.jsdelivr.net/npm/hls.js@1/dist/hls.min.js';sc.onload=ok;sc.onerror=ng;document.head.appendChild(sc)})}
async function hlsPlay(tries,g){if(g===undefined)g=gen;        // HLS (fMP4) packaged by tsukue_rtc: works through any proxy, ~2-4 s behind
 const url='/api/possess/hls/index.m3u8';
 const shown=()=>{vid.style.display='block';cam.style.display='none';via.textContent='HLS'};
 try{await loadHlsJs()}catch(e){clog({hls:'hls.js load failed'})}
 if(g!==gen)return;
 if(window.Hls&&Hls.isSupported()){
  hlsp=new Hls({liveSyncDurationCount:2,liveMaxLatencyDurationCount:5,maxLiveSyncPlaybackRate:1.3,manifestLoadingRetryDelay:1000,manifestLoadingMaxRetry:20});
  const me=hlsp;hlsp.on(Hls.Events.MANIFEST_PARSED,()=>{if(me!==hlsp)return;shown();vid.play().catch(()=>{})});
  hlsp.on(Hls.Events.ERROR,(e,d)=>{if(d.fatal||d.type=='mediaError')clog({hls:d.details,type:d.type,fatal:d.fatal,err:String(d.error||d.reason||''),ver:Hls.version});
  if(d.fatal&&me===hlsp&&g===gen){stopRtc();if(on&&tries<5)setTimeout(()=>g===gen&&hlsPlay(tries+1,g),2000);else if(on)mjpeg()}});
  hlsp.loadSource(url);hlsp.attachMedia(vid);
 }else if(vid.canPlayType('application/vnd.apple.mpegurl')){vid.src=url;shown();vid.play().catch(()=>{})}
 else{clog({hls:'no MSE and no native HLS'});mjpeg()}}
if('serviceWorker' in navigator)navigator.serviceWorker.register('/api/possess/pwa/sw.js',{scope:'/'}).catch(e=>clog({sw:String(e)}));
fetch('/api/possess/subjects').then(r=>r.json()).then(list=>{for(const x of list){const b=document.createElement('button');
 b.type='button';b.textContent=x.subject+(x.topic?'「'+x.topic+'」':'');
 b.onclick=async()=>{let ok=false;try{const r=await post('/api/possess/lesson?subject='+encodeURIComponent(x.subject));ok=r.ok}catch(e){}
  add('sys',ok?'授業を「'+x.subject+'」に切りかえました（次のチャイムまで・休み時間は休み）':'切りかえは憑依中だけできます',Date.now()/1000)};
 lessons.appendChild(b)}}).catch(()=>{});
for(const [m,l] of [[10,'☕ 10分休憩'],[30,'☕ 30分休憩'],[60,'☕ 60分休憩'],[0,'▶ 休憩おわり']]){const b=document.createElement('button');
 b.type='button';b.textContent=l;b.onclick=async()=>{let ok=false;try{ok=(await post('/api/possess/pause?min='+m)).ok}catch(e){}
  add('sys',ok?(m?m+'分休憩：「どこで止まってる？」は出しません':'休憩おわり：見守りを再開します'):'送れませんでした',Date.now()/1000)};pause.appendChild(b)}
function clog(o){try{o.ua=navigator.userAgent.slice(0,120);navigator.sendBeacon('/api/possess/clientlog',JSON.stringify(o))}catch(e){}}
function stopRtc(){if(pc){pc.close();pc=null}if(hlsp){hlsp.destroy();hlsp=null}vid.removeAttribute('src');vid.srcObject=null;vid.muted=true;snd.textContent='🔊 音を聞く'}
function show(s){if(s!==on){if(s){live.style.display='block';const g0=++gen;setTimeout(()=>g0===gen&&start(),1500)}else{live.style.display='none';gen++;stopRtc();cam.src='';stopSound()}}
 on=s;hd.className=s?'on':'';st.textContent=s?'憑依中：あなたが先生です':'AI先生がしゃべっています';sw.textContent=s?'AI先生にもどす':'憑依する'}
async function poll(){try{const r=await fetch('/api/possess/feed?since='+since);const j=await r.json();show(j.on);
 for(const e of j.events){since=Math.max(since,e.t);
  if(e.kind=='heard')add('kid','👦 '+(e.text||'（聞き取れなかった）'),e.t);
  else if(e.kind=='possess_say'){mine.add(e.text);add('me','🧑 '+e.text,e.t);}
  else if(e.kind=='voice'&&!mine.has(e.text))add('ai','🤖 '+e.text,e.t);
  else if(e.kind=='listening')add('sys','「つくえ先生」と呼ばれた',e.t);
  else if(e.kind=='stall')add('sys','手が止まっている（'+e.action+'）',e.t);
  else if(e.kind=='possess_on')add('sys','憑依しました',e.t);
  else if(e.kind=='possess_off')add('sys','AI先生にもどりました',e.t);}
}catch(x){} setTimeout(poll,1500)}
function stopSound(){try{reader&&reader.cancel()}catch(x){};reader=null;snd.textContent='🔊 音を聞く'}
snd.onclick=async()=>{
 if(via.textContent=='WebRTC'||via.textContent=='HLS'){vid.muted=!vid.muted;if(!vid.muted)vid.play();snd.textContent=vid.muted?'🔊 音を聞く':'🔇 音を止める';return}  // Opus over WebRTC
 if(reader){stopSound();return}
 ac=ac||new (window.AudioContext||window.webkitAudioContext)();await ac.resume();snd.textContent='🔇 音を止める';
 const r=await fetch('/api/possess/audio');reader=r.body.getReader();let t=0,rest=new Uint8Array(0);
 while(reader){let x;try{x=await reader.read()}catch(e){break}if(x.done)break;
  const a=new Uint8Array(rest.length+x.value.length);a.set(rest);a.set(x.value,rest.length);
  const n=Math.floor(a.length/2);rest=a.slice(n*2);if(!n)continue;
  const b=ac.createBuffer(1,n,16000),ch=b.getChannelData(0),dv=new DataView(a.buffer,0,n*2);
  for(let i=0;i<n;i++)ch[i]=dv.getInt16(i*2,true)/32768;
  const src=ac.createBufferSource();src.buffer=b;src.connect(ac.destination);
  if(t<ac.currentTime||t>ac.currentTime+1.0)t=ac.currentTime+0.2;src.start(t);t+=n/16000}
 stopSound()};
sw.onclick=async()=>{await post('/api/possess?on='+(on?0:1))};
f.onsubmit=async ev=>{ev.preventDefault();const t=tx.value.trim();if(!t)return;
 const emo=document.querySelector('input[name=emo]:checked').value;
 await post('/api/possess/say','text='+encodeURIComponent(t)+'&emo='+emo+'&style='+style);tx.value=''};
since=Date.now()/1000-1800;poll();
</script></html>"""

def today_events():
    path = os.path.join(LOG_DIR, time.strftime("events-%Y%m%d.jsonl"))
    out = []
    try:
        for line in open(path, encoding="utf-8", errors="replace"):
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out

def parent_page():
    ev = [e for e in today_events() if e.get("kind") != "sensor"]
    cnt = lambda k, **f: sum(1 for e in ev if e.get("kind") == k and all(e.get(a) == b for a, b in f.items()))
    hhmm = lambda t: time.strftime("%H:%M:%S", time.localtime(t or 0))
    rows = []
    labels = {"lesson_start": "授業はじまり", "break_start": "休み時間", "stall": "手が止まった",
              "resumed": "また書きはじめた", "help_pressed": "ボタンを押した", "ai_reply": "先生の返事",
              "device_lost": "機材がとぎれた", "device_back": "機材がもどった", "day_end": "今日の授業おわり",
              "slides_ready": "スライドができた", "quiz_answer": "クイズに答えた", "button": "ボタン"}
    for e in ev:
        k = e.get("kind")
        if k not in labels:
            continue
        detail = e.get("subject", "") + " " + e.get("topic", "") if k == "lesson_start" else \
                 e.get("action", "") if k == "stall" else e.get("req", "") + " " + e.get("text", "") if k == "ai_reply" else \
                 e.get("button", "") if k == "help_pressed" else \
                 e.get("cmd", "") if k == "button" else \
                 ("せいかい" if e.get("ok") else "まちがい") if k == "quiz_answer" else \
                 (e.get("topic", "") + f" ({e.get('provider', '')})") if k == "slides_ready" else e.get("dev", "")
        rows.append(f"<tr><td>{hhmm(e.get('t'))}</td><td>{labels[k]}</td><td>{html.escape(str(detail))}</td></tr>")
    restarts = sum(1 for e in ev if e.get("kind") in ("watch_start", "ai_start", "sched_start", "logger_start"))
    return f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>きょうの報告</title>
<style>body{{font-family:sans-serif;margin:16px;color:#333}}td{{padding:4px 8px;border-bottom:1px solid #ddd;vertical-align:top}}
.k{{display:inline-block;margin:6px 10px 6px 0;padding:10px 14px;background:#f1f5f2;border-radius:10px}}</style>
<h2>きょうの報告（{time.strftime('%Y-%m-%d')}）</h2>
<div class="k">授業 {cnt('lesson_start')} コマ</div>
<div class="k">手が止まった {cnt('stall', action='nudge')} 回</div>
<div class="k">ヒントを出した {cnt('ai_reply', req='hint')} 回</div>
<div class="k">先生に話しかけた {cnt('heard')} 回</div>
<div class="k">ボタンを押した {cnt('help_pressed')} 回</div>
<div class="k">機材がとぎれた {cnt('device_lost')} 回</div>
<div class="k">スライドを見た {cnt('slide_seen')} 枚</div>
<div class="k">クイズ 正解 {cnt('quiz_answer', ok=True)} ／ {cnt('quiz_answer')} 問</div>
<div class="k">プロセス起動・復活 {restarts} 回</div>
<table>{''.join(rows[-200:])}</table></html>"""

def slide_at(n):
    try:
        with open(os.path.join(UI_DIR, "slides.json")) as f:
            return json.load(f)["slides"][int(n)]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return {}

def narration(sl):
    """What the teacher says for a slide: the AI's "say", or words built from the slide itself."""
    if sl.get("say"):
        return sl["say"]
    t = sl.get("type")
    if t == "question":
        return sl.get("text", "")
    if t == "points":
        return sl.get("title", "") + "。" + "。".join(sl.get("items", []))
    if t == "analogy":
        return sl.get("title", "") + "。" + "。".join(f"{a}は、{b}" for a, b in sl.get("pairs", []))
    if t == "timeline":
        return sl.get("title", "") + "。" + "。".join(f"{a}、{b}" for a, b in sl.get("items", []))
    if t == "quiz":
        return "クイズだよ。" + sl.get("q", "") + " " + "、".join(sl.get("choices", []))
    if t == "note":
        return sl.get("title", "") + "。" + "。".join(sl.get("lines", []))
    return sl.get("title", "")

def _jload(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def lesson_subjects():
    """Subjects for the 「教科」 buttons: today's plan + units with hand-made decks."""
    out = []
    plan = _jload("/data/tsukue/plan.json", {"subjects": []})
    for s_ in [x.get("subject") for x in plan.get("subjects", [])] + list(cfg("PIN_UNITS", {}).keys()) + ["国語", "算数", "理科", "社会"]:
        if s_ and s_ not in out:
            out.append(s_)
    return [{"subject": s_, "topic": lesson_topic(s_)} for s_ in out]


def lesson_topic(subj):
    pin = cfg("PIN_UNITS", {}).get(subj)
    if pin:
        return pin
    for x in _jload("/data/tsukue/plan.json", {"subjects": []}).get("subjects", []):
        if x.get("subject") == subj:
            return x.get("school_unit") or x.get("review_unit") or ""
    return ""


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        for k, v in (headers or {"Cache-Control": "no-store"}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            self._send(200, CHILD)
        elif p == "/slides":
            self._send(200, SLIDES)
        elif p == "/api/slides":
            try:
                self._send(200, open(os.path.join(UI_DIR, "slides.json"), "rb").read(), "application/json")
            except OSError:
                self._send(200, b'{}', "application/json")
        elif p == "/api/control":
            since = int(parse_qs(urlparse(self.path).query).get("since", ["0"])[0] or 0)
            with _lock:
                new = [{"seq": a, "cmd": c} for a, c in CMDS if a > since]
            self._send(200, json.dumps(new).encode(), "application/json")
        elif p == "/plan":
            self._send(200, plan_page())
        elif p == "/parent":
            self._send(200, parent_page())
        elif p == "/possess":
            self._send(200, POSSESS)
        elif p == "/api/possess/subjects":
            self._send(200, json.dumps(lesson_subjects(), ensure_ascii=False), "application/json")
        elif p.startswith("/api/possess/pwa/"):   # PWA: manifest, service worker, icons (app/pwa/)
            name = p[len("/api/possess/pwa/"):]
            types = {".webmanifest": "application/manifest+json", ".js": "text/javascript", ".png": "image/png"}
            ext = os.path.splitext(name)[1]
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pwa", name)
            if "/" in name or ext not in types or not os.path.isfile(path):
                return self._send(404, b"", "text/plain")
            hdr = {"Cache-Control": "no-cache" if ext != ".png" else "max-age=86400"}
            if name == "sw.js":
                hdr["Service-Worker-Allowed"] = "/"   # lets it control /possess from under /api/possess/pwa/
            with open(path, "rb") as f:
                return self._send(200, f.read(), types[ext], hdr)
        elif p.startswith("/api/possess/hls/"):   # HLS from tsukue_rtc (127.0.0.1:5709/hls/...)
            name = p[len("/api/possess/hls/"):]
            if not possessed() or "/" in name or ".." in name:
                return self._send(409, b"not possessed\n", "text/plain")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:5709/hls/{name}", timeout=5) as r:
                    self._send(200, r.read(), r.headers.get("Content-Type", "application/octet-stream"))
            except urllib.error.HTTPError as e:
                self._send(e.code, b"", "text/plain")
            except OSError:
                self._send(503, b"", "text/plain")
        elif p == "/api/possess/cam.mjpg":
            self.stream_cam()
        elif p == "/api/possess/audio":
            self.stream_audio()
        elif p == "/api/possess/feed":
            since = float(parse_qs(urlparse(self.path).query).get("since", ["0"])[0] or 0)
            kinds = ("heard", "possess_say", "voice", "listening", "stall", "possess_on", "possess_off")
            evs = [e for e in today_events() if e.get("t", 0) > since and e.get("kind") in kinds]
            self._send(200, json.dumps({"on": possessed(), "events": evs[-100:]}, ensure_ascii=False).encode(), "application/json")
        elif p == "/api/now":
            try:
                self._send(200, open(os.path.join(UI_DIR, "now.json"), "rb").read(), "application/json")
            except OSError:
                self._send(200, b'{"state":"off"}', "application/json")
        else:
            self._send(404, "not found")

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/quiz":
            n = q.get("n", ["?"])[0]
            event("web", "quiz_answer", ok=q.get("ok", ["0"])[0] == "1", slide=n)
            sl = slide_at(n)
            if sl.get("explain"):            # face_link says "せいかい！/おしい！" first, then this
                send(VOICE_PORT, "say", text=sl["explain"], emo="neutral")
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/slide_seen":
            n = q.get("n", ["?"])[0]
            event("web", "slide_seen", slide=n)
            words = narration(slide_at(n))
            if words:                          # the teacher explains the slide; a new slide cuts the old talk
                send(VOICE_PORT, "say", text=words, emo="neutral", replace=True)
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/possess/pause":      # 「休憩」: stop the stall nudges for N minutes (0 = back to work)
            try:
                mins = max(0, min(180, int(parse_qs(u.query).get("min", ["0"])[0])))
            except ValueError:
                mins = 0
            set_pause(mins)
            event("web", "pause_on" if mins else "pause_off", minutes=mins)
            return self._send(200, json.dumps({"ok": True, "minutes": mins}), "application/json")
        if u.path == "/api/possess/lesson":     # 「教科」タブ: switch the current lesson (until the next chime)
            subj = parse_qs(u.query).get("subject", [""])[0].strip()[:12]
            if not possessed() or not subj:
                return self._send(409, b'{"ok":false}', "application/json")
            topic = lesson_topic(subj)
            with open(os.path.join(UI_DIR, "lesson_override.json"), "w") as f:
                json.dump({"subject": subj, "topic": topic, "at": time.time()}, f, ensure_ascii=False)
            event("web", "lesson_switch", subject=subj, topic=topic)
            return self._send(200, json.dumps({"ok": True, "subject": subj, "topic": topic}, ensure_ascii=False), "application/json")
        if u.path == "/api/possess/clientlog":   # the possess page reports player trouble (HLS/WebRTC) here
            n = int(self.headers.get("Content-Length", 0))
            try:
                info = json.loads(self.rfile.read(min(n, 4096)) or b"{}")
            except ValueError:
                info = {}
            event("web", "client_player", **{k: str(v)[:200] for k, v in info.items()} if isinstance(info, dict) else {})
            return self._send(204, b"", "text/plain")
        if u.path == "/api/possess/whep":      # WebRTC offer → tsukue_rtc (127.0.0.1:5709) → answer
            n = int(self.headers.get("Content-Length", 0))
            offer = self.rfile.read(min(n, 65536))
            if not possessed():
                return self._send(409, b"not possessed\n", "text/plain")
            try:
                req = urllib.request.Request("http://127.0.0.1:5709/whep", data=offer, method="POST",
                                             headers={"Content-Type": "application/sdp"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    return self._send(201, r.read(), "application/sdp")
            except urllib.error.HTTPError as e:
                return self._send(e.code, e.read(), "text/plain")
            except OSError as e:
                return self._send(503, str(e).encode(), "text/plain")
        if u.path == "/api/possess":           # 憑依モード on/off
            on = q.get("on", ["0"])[0] == "1"
            set_possess(on)
            event("web", "possess_on" if on else "possess_off")
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/possess/face":
            f = q.get("f", ["neutral"])[0]
            if f in ("neutral", "happy", "sad", "doubt", "angry", "sleepy"):
                set_possess(True)
                event("web", "possess_face", face=f)
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/possess/color":
            c = max(0, min(5, int(q.get("c", ["0"])[0] or 0)))
            with open(os.path.join(UI_DIR, "face.json"), "w") as fh:
                json.dump({"color": c}, fh)
            event("web", "face_color", color=c)
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/possess/say":
            n = int(self.headers.get("Content-Length", 0))
            f = parse_qs(self.rfile.read(n).decode("utf-8"))
            text = f.get("text", [""])[0].strip()[:200]
            emo = f.get("emo", ["neutral"])[0]
            if emo not in ("neutral", "happy", "sad", "angry"):
                emo = "neutral"
            style = f.get("style", ["teacher"])[0]
            if style not in ("teacher", "high", "low", "slow", "fast", "robot"):
                style = "teacher"
            if text:
                set_possess(True)                # every word keeps the parent in control for 10 more minutes
                event("web", "possess_say", text=text, emo=emo, style=style)
                send(VOICE_PORT, "say", text=text, emo=emo, style=style, replace=True, parent=True)
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/listen":            # push-to-talk (M5Stack B button)
            send(EAR_PORT, "listen")
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/make_slides":
            send(AI_PORT, "slides")
            return self._send(200, b'{"ok":true}', "application/json")
        if u.path == "/api/profile":
            n = int(self.headers.get("Content-Length", 0))
            f = parse_qs(self.rfile.read(n).decode("utf-8"))
            g = lambda k, d="": f.get(k, [d])[0].strip()
            split = lambda v: [x.strip() for x in v.replace(",", "、").split("、") if x.strip()]
            prof = {"grade": int(g("grade", "4") or 4), "goal": g("goal", "both"), "weak": split(g("weak")),
                    "interests": split(g("interests")) or ["ゲーム"], "minutes_per_day": int(g("minutes_per_day", "90") or 90),
                    "publisher": g("publisher")}
            with open("/data/tsukue/profile.json", "w", encoding="utf-8") as fh:
                json.dump(prof, fh, ensure_ascii=False)
            event("web", "profile_saved", grade=prof["grade"], goal=prof["goal"])
            import subprocess, sys
            subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "planner.py")], timeout=120)
            self.send_response(303); self.send_header("Location", "/plan"); self.end_headers()
            return
        if u.path == "/api/ask":
            kind = parse_qs(u.query).get("kind", ["hint"])[0]
            if kind in ("hint", "analogy", "review"):
                event("web", "help_pressed", button=kind)
                if kind in ("hint", "review"):          # look at the notebook first (cam.py), then ask
                    send(CAM_PORT, "snap", then=kind)
                else:
                    send(AI_PORT, kind, reason="button")
                return self._send(200, b'{"ok":true}', "application/json")
        self._send(400, "bad request")

    def stream_cam(self):
        """MJPEG for the parent's phone: the newest frame cam.py keeps in LIVE, while possessed."""
        if not possessed():
            return self._send(403, "not possessed")
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store"); self.end_headers()
        last = 0.0
        try:
            while possessed():
                try:
                    st = os.stat(LIVE)
                except OSError:
                    time.sleep(0.3); continue
                if st.st_mtime != last:
                    last = st.st_mtime
                    data = open(LIVE, "rb").read()
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(data) + data + b"\r\n")
                    self.wfile.flush()
                time.sleep(0.05)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def stream_audio(self):
        """Raw 16 kHz / 16-bit mono PCM from the desk mic (ear.py), while possessed."""
        if not possessed():
            return self._send(403, "not possessed")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Cache-Control", "no-store"); self.end_headers()
        with _alock:
            seq = AUDIO[-1][0] if AUDIO else 0
        try:
            while possessed():
                with _alock:
                    _acond.wait(1.0)
                    new = [c for n, c in AUDIO if n > seq]
                    if AUDIO:
                        seq = AUDIO[-1][0]
                if new:
                    self.wfile.write(b"".join(new)); self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def log_message(self, *a):   # keep stdout quiet
        pass

# ---- physical buttons -> slide screen ----
# Any process (micro:bit bridge, M5Stack, test script) sends {"kind":"button","cmd":"next"} to UI_PORT.
# The slide page polls /api/control?since=N and applies new commands.
CMDS = []          # list of (seq, cmd)
_lock = threading.Lock()
def button_listener():
    s = listen(UI_PORT)
    while True:
        data, _ = s.recvfrom(4096)
        try:
            m = json.loads(data)
        except ValueError:
            continue
        cmd = m.get("cmd")
        if cmd in ("next", "prev", "choice0", "choice1", "choice2", "hint", "btnA", "btnB", "btnC"):
            with _lock:
                CMDS.append((len(CMDS) + 1, cmd)); del CMDS[:-50]
            event("web", "button", cmd=cmd, dev=m.get("dev", "?"))
            if cmd == "hint":
                send(AI_PORT, "hint", reason="button")
threading.Thread(target=button_listener, daemon=True).start()

# ---- 憑依モード: live audio from ear.py, live frames from cam.py ----
LIVE = cfg("CAM_LIVE", "/dev/shmem/tsukue_live.jpg")
AUDIO = []         # (seq, 0.1 s of PCM), the last few seconds
_alock = threading.Lock()
_acond = threading.Condition(_alock)
def audio_listener():
    s = listen(LIVE_AUDIO_PORT)
    n = 0
    while True:
        data, _ = s.recvfrom(8192)
        with _alock:
            n += 1
            AUDIO.append((n, data)); del AUDIO[:-50]
            _acond.notify_all()
threading.Thread(target=audio_listener, daemon=True).start()
ThreadingHTTPServer.daemon_threads = True

event("web", "web_start", pid=os.getpid(), http_port=PORT)
ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
