# Devpost 提出チェックリスト（つくえ先生）

締切：**2026-12-15 14:00 EST ＝ 日本時間 12/16（水）04:00**。余裕を見て、日本時間 12/16 の 01:00 までに提出する。

## フォームに入れるもの

| 欄 | 入れる内容 |
|---|---|
| Project name | Tsukue-Sensei — a desk AI tutor on QNX |
| Elevator pitch（200字以内） | A desk tutor that starts the lesson itself, watches the notebook through its own USB camera driver, and lets a parent step in live over WebRTC — all running on QNX 8.0 on a Raspberry Pi 4. |
| About the project | `docs/DEVPOST.md` の「Inspiration」から「What's next」までを貼る（Markdown のままで可） |
| Built with | qnx, raspberry-pi, c, c++, python, libusbdi, webrtc, openh264, opus, openssl, whisper.cpp, open-jtalk, hls, nginx, cloudflare, claude, m5stack |
| Try it out（リンク） | GitHub：https://github.com/tinycore-hisanori/tsukue-sensei-qnx<br>Codelab（WebRTC）：…/blob/main/docs/codelab/webrtc-on-qnx8.md<br>Codelab（UVC）：…/blob/main/docs/codelab/uvc-webcam-on-qnx8.md |
| Video | YouTube の公開 URL（3分未満） |
| 部門 | Robotics & Medical。追加で Best Use of QNX-specific Technologies と Best Codelab/Tutorial にもチェック |

## 画像（ギャラリー）の候補

1. 机の全体：Pi 4、M5Stack の顔、カメラ、マイク、スライドの画面
2. スライド（理科「電流のはたらき」の環状線のたとえ）
3. 憑依ページをスマホで開いたところ（左上に「WebRTC」と表示された状態。パスワードは映さない）
4. `pidin` の画面：`tsukue_rtc` の 12r と 13r、`face_link` の 25f
5. `stress_demo.sh` の結果：max_wait 0.0 ms と 32 ms の比較
6. 構成図（README の Architecture）

## 提出の直前にすること

- [ ] GitHub リポジトリを **Public** にする（Settings → General → Danger Zone → Change visibility）
- [ ] README の動画リンクを YouTube の URL に差し替える
- [ ] Devpost のプレビューで、リンクがすべて開くか確かめる
- [ ] 提出したあと、確認メールが届いているか確かめる

## 提出したあと（任意）

- [ ] `STALL_SEC` を 60 に戻す
- [ ] Pi の root のパスワードを初期値から変える
- [ ] 外から開くページのパスワードを、審査用に共有しないか確かめる（共有しない場合は、動画で見せれば十分）
