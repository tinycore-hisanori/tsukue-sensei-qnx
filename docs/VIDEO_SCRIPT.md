# デモ動画の台本（3分未満）／ Demo video script (under 3 min)

**撮影のルール（規約より）**
- 実機（QNX 8.0 の Pi 4）で動いているところを映す。
- YouTube に公開でアップする。
- 他社の商標・著作物・音楽は入れない。
  - 画面に Roblox やマイクラ、プラレールなどを出さない。設定の「興味」は「ゲーム・電車」にしておく。
  - BGM は自作か、使ってよい音源だけ。
- 子どもの顔は映さない。映すのは手元とノートだけ。
- ナレーションは英語（字幕でも可）。先生の声と画面は日本語のままで、英語字幕を付ける。

**撮る前の準備**
- `settings.json` の `SPEED` を `1` に戻し、`INTERESTS` を `["ゲーム","電車"]` にする。
- カメラはノートを斜め上から映す向きに置く。
- スライドは「電流のはたらき」を固定する（PIN_UNITS）。
- 2つ目のターミナル（SSH）を開いておき、`pidin arg` と `kill` を見せられるようにする。

---

| 時間 | 映像 | 英語ナレーション（字幕） | メモ |
|---|---|---|---|
| 0:00–0:15 | 暗い机。Pi の電源を入れる → M5Stack の顔が起きる → 画面にスライド | "AI tutors are smart. But kids don't open them. A two-year study found almost no effect, because students hardly used the AI." | 研究の出典を下に小さく（NBER w35620） |
| 0:15–0:30 | 引きの絵：Pi 4、M5Stack、カメラ、マイク、モニター | "So this tutor lives on the desk and starts the lesson by itself. Everything runs on QNX 8.0 on a Raspberry Pi 4." | 「QNX 8.0 / Raspberry Pi 4」をテロップで |
| 0:30–0:55 | スライド1枚目〜回路のたとえ。先生がしゃべり、口が動く。C ボタンでめくる | "Slides with diagrams, read aloud by an on-device Japanese voice — Open JTalk, ported to QNX. Lessons are explained with what the child likes: a circuit is a loop railway." | 先生の声に英語字幕 |
| 0:55–1:20 | 手元：ノートに書く → 手が止まる → 先生が首をかしげて声かけ → カメラでノート撮影 → ヒントを話す | "A webcam watches the desk — through our own USB video driver written on QNX's libusbdi. When the pencil stops, the teacher nudges, then photographs the notebook and asks the AI for one hint — never the answer." | 画面の隅に動き量のグラフを出すと分かりやすい（任意） |
| 1:20–1:45 | B ボタン →「なあに？」→ 子どもの声で質問 → 先生が答える | "Press B and just ask. Our own USB microphone driver records, whisper.cpp — also ported to QNX — turns it into text on the Pi, and the answer comes back in about two seconds." | 子どもの声は親が代わりに録っても可 |
| 1:45–2:20 | ターミナル：`pidin arg` → `kill <ai_bridge の pid>` → チャイム・スライド・見張りは続く → 約1秒で `ai_bridge` が戻る。続けて LAN を抜く → 「わからない」は内蔵の返事 | "This is why QNX. Every part is a separate process under the System Launch and Monitor. Kill the AI — the lesson keeps going and the AI is back in a second. Pull the network — the tutor still teaches, and the clock is right thanks to an RTC on I2C." | ここが審査の一番の見せ場 |
| 2:20–2:40 | 保護者ページ（スマホかPC）：時間割、クイズ、止まった回数、質問した内容 | "Parents get the day: lessons, quiz results, where the child got stuck, and what they asked." | |
| 2:40–2:55 | 再び机。先生が「今日はここまで。よくがんばったね」→ 眠い顔 | "A tutor that shows up every day — built like an appliance, on QNX." | ロゴ・リポジトリ URL |

**合計：約2分55秒**（2:59を超えないように最後を調整）

---

## 撮影チェックリスト

- [ ] `SPEED=1`、`fake_sensor` は使っていない（SLM は cam）
- [ ] 画面とセリフに商標が出ない（Roblox、プラレール、山手線など）
- [ ] 子どもの顔が映らない
- [ ] `kill` の場面で ai_bridge が戻ることを先に確認しておく
- [ ] LAN を抜く場面のあと、挿し直して時刻と AI が戻ることを確認しておく
- [ ] 英語字幕
- [ ] 3分未満
