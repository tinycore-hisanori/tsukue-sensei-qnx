# デモ動画の台本（3分未満）／ Demo video script (under 3 min)

**撮影のルール（規約より）**
- 実機（QNX 8.0 の Pi 4）で動いているところを映す。
- YouTube に公開でアップする。
- 他社の商標・著作物・音楽は入れない。
  - 画面に Roblox、マイクラ、プラレールなどを出さない。設定の「興味」は「ゲーム・電車」にしておく。
  - BGM は自作か、使ってよい音源だけにする。
- 子どもの顔は映さない。映すのは手元とノートだけ。
- ナレーションは英語（字幕でも可）。先生の声と画面は日本語のままにして、英語字幕を付ける。

**撮る前の準備**
- `SPEED` は `1`。手が止まったと判断するまでの時間（`STALL_SEC`）は、撮影中は短いまま（約12秒）にしておく。撮影が終わったら 60 に戻す。
- 休憩を解除しておく（憑依ページの「休憩」タブ →「▶ 休憩おわり」）。
- カメラは、ノートと手元だけが写る向きに置く。
- 憑依ページを開くのは、**モバイル回線のスマホ**（Wi-Fiを切る）で `https://tsukue.kitakuarcade.com/possess`。家の外からつながっていることが伝わる。
- PCに SSH のタブを開いておき、`pidin` と `kill` を見せられるようにする。

---

| 時間 | 映像 | 英語ナレーション（字幕） | メモ |
|---|---|---|---|
| 0:00–0:12 | 暗い机。Pi の電源を入れる → M5Stack の顔が起きる → 画面にスライド | "AI tutors are smart, but kids don't open them. A two-year study found almost no effect — students hardly used the AI." | 出典を下に小さく（NBER w35620） |
| 0:12–0:25 | 引きの絵：Pi 4、M5Stack、カメラ、マイク、モニター | "So this tutor lives on the desk and starts the lesson itself. Claude is its brain. QNX 8.0 on a Raspberry Pi 4 is its body — and the body never stops." | テロップ「Brain: Claude / Body: QNX 8.0 on Raspberry Pi 4」 |
| 0:25–0:42 | 理科のスライド（回路＝電車の環状線）。先生がしゃべり、口が動く | "Slides read aloud by an on-device Japanese voice, ported to QNX. A circuit is explained as a loop railway." | 先生の声に英語字幕 |
| 0:42–1:02 | 手元：ノートに書く → 手が止まる → 先生「どこで止まってる？」→ ノートを撮影 → ヒント | "Our own USB camera driver watches the desk. When the pencil stops, the teacher nudges, photographs the notebook, and asks the AI for one hint — never the answer." | |
| 1:02–1:17 | 「つくえ先生！」→「なあに？」→ 質問 → 先生が答える | "Just call it. Our USB mic driver and whisper.cpp — running on the Pi — hear the wake word and the question." | 子どもの声は親が代わりに録ってもよい |
| 1:17–1:55 | スマホ（モバイル回線）：憑依ページ → 机の映像と声が届く → 文章を打つ → 先生がロボット声でしゃべる → 顔の色を変える →「教科」で社会に切り替え | "A parent can step in from anywhere. Live video and audio go out over WebRTC straight from QNX — H.264 and Opus over DTLS-SRTP, no media server. Type, and the teacher says it." | テロップ「WebRTC natively on QNX 8.0」。左上の「WebRTC/HLS」表示を映す |
| 1:55–2:25 | PC の SSH：`pidin -p tsukue_rtc`（12r と 13r）→ `tools/stress_demo.sh` の結果（max_wait 0.0 ms と 32 ms）→ `kill <ai_bridge の pid>` → 授業は続き、約1秒で戻る | "This is why QNX. Real-time priorities keep the voice smooth even with the CPU flooded. Every part is a separate process under the System Launch and Monitor — kill the AI and it is back in a second." | 審査の一番の見せ場 |
| 2:25–2:42 | LAN を抜く → 先生は授業を続け、時刻も正しい | "Pull the network and the brain is gone — but the body keeps teaching, and the clock is right thanks to an RTC on I2C." | |
| 2:42–2:57 | 再び机。先生「今日はここまで。よくがんばったね」→ 眠い顔 | "A tutor that shows up every day — built like an appliance, on QNX." | ロゴとリポジトリの URL |

**合計：約2分57秒**（2:59 を超えないように、最後の場面で調整する）

---

## 撮影で使うコマンド（PC の SSH タブ、`su` してから）

```sh
# 1:55 優先度を見せる（tsukue_rtc は憑依中だけ動く。12r＝映像、13r＝音声）
pidin -p tsukue_rtc
pidin -p $(pidin arg | grep app/face_link.py | grep -v grep | awk '{print $1}')   # 音声送りのスレッドが 25f

# CPU を8本のループで埋めても先生の声が途切れない（最後の audio_stats の max_wait_ms と underruns を映す）
sh /data/tsukue/tools/stress_demo.sh 8 20

# AI を止めても約1秒で戻る
pidin arg | grep ai_bridge     # pid を確かめて
kill <pid>; sleep 2; pidin arg | grep ai_bridge   # 別の pid で戻っている
```

- 比べる映像を撮りたいときは、先にリアルタイム優先度なしの結果（32ms）を撮っておく。やり方は `stress_demo.sh` の先頭のコメントを見る。
- **M5Stack の声が出ないとき：** Pi の電源を入れ直した直後に、まれに口は動くのに声が出なくなります。M5Stack 側面の赤いボタンを1回押せば直ります。冒頭の電源オンの場面のあとで、声が出ているか確かめてから続ける。

## 撮影チェックリスト

- [ ] 画面とセリフに商標が出ていない（Roblox、プラレール、山手線など）
- [ ] 子どもの顔が映っていない
- [ ] スマホ画面にパスワードが映っていない（ログインを済ませてから撮る）
- [ ] `kill` の場面で ai_bridge が戻ることを、先に確かめておく
- [ ] LAN を抜く場面のあと、挿し直して時刻・AI・トンネルが戻ることを確かめておく
- [ ] 電源オンの直後に、M5Stack から声が出ている（出なければ赤いボタン）
- [ ] 撮影後に `STALL_SEC` を 60 に戻す
- [ ] 英語字幕を付けた
- [ ] 3分未満に収まっている
