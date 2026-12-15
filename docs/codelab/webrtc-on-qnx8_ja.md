# Codelab：QNX 8.0 の上で直接、映像と音声を WebRTC でブラウザに送る

**QNX 8.0 で動く Raspberry Pi 4 から、USB カメラとマイクの映像・音声を、スマホのブラウザへそのまま送ります（H.264 ＋ Opus、DTLS-SRTP）。間に変換サーバーや Linux の機械は置きません。C++ で約1,100行です。**

英語版：[webrtc-on-qnx8.md](webrtc-on-qnx8.md)

| | |
|---|---|
| レベル | 上級。C/C++ と少しのネットワークの知識があり、SDP を見たことがある人向け |
| 時間 | 2〜3時間（完成したコードをビルドして動かすだけなら30分） |
| 動かすもの | QNX 8.0（QNX Everywhere のイメージ）の Raspberry Pi 4 |
| 開発用PC | Windows か Linux の QNX SDP 8.0（`qcc` / `q++`、GNU make）。CMake は要りません |
| 用意するもの | UVC の USB カメラ（[カメラの Codelab](uvc-webcam-on-qnx8_ja.md) 参照）、あれば USB マイク、同じ LAN にいるスマホか PC |
| 完成したコード | [`native/webrtc/`](../../native/webrtc/) の `src/tsukue_rtc.cpp`、`src/hls_mux.h`、`build.mk`（MIT） |

## 作るもの

`tsukue_rtc` は、カメラのコマを標準入力から受け取り、ブラウザに配信する1つのプログラムです。

```sh
usbcam -Y -r 15 -f 3 | tsukue_rtc -l 0.0.0.0 -p 5709     # カメラ → WebRTC（＋HLS）を :5709 で
tsukue_rtc -T 640x480 -H -l 0.0.0.0                       # カメラなし：テスト模様と、/ にテスト用ページ
```

スマホで `http://<pi>:5709/` を開くと、約0.3秒遅れでライブ映像が映ります。同じ映像は **HLS**（`/hls/index.m3u8`）でも出せます。HLS は VLC でも見られ、どんな HTTPS の中継も通ります。

```
 USBカメラ ──MJPEG──► usbcam ──stdin──► tsukue_rtc ───────────────────────────────► ブラウザ
                                         │ libjpeg で展開 → I420                     （WHEP の POST、
 USBマイク ──► ear.py ──UDP 16kHz PCM──► │ openh264（H.264）   [RR 優先度12]          <video>）
                                         │ libopus（Opus）     [RR 優先度13]
                                         │ RTP / RTCP SR、H.264 FU-A
                                         │ libsrtp（SRTP）  ◄── 鍵は DTLS から（OpenSSL）
                                         │ libjuice（ICE）  ──► UDP
                                         └ fMP4 に切り出し → /hls/*.m4s
```

学べること：

- **libjuice・libsrtp・openh264・libopus** を、普通の makefile だけで QNX 向けにビルドする方法
- WebRTC の接続手順を部品ごとに：**SDP の申し込みと返事 → ICE → DTLS → SRTP の鍵**
- **OpenSSL の DTLS** を、自分で用意した通信路の上で動かす方法（自作の BIO）
- H.264 の RTP 分割（**FU-A**）、**PLI** でのキーフレーム、Opus の時刻、口の動きと声をそろえる **RTCP 送信レポート**
- CPU が忙しくても声が途切れないようにする **QNX のリアルタイム優先度**
- 同じコマを手作業で **HLS（CMAF / fMP4）** にする方法
- QNX 8 と Pi 4 でハマった7つの罠と、その抜け方

> 机の上の家庭教師ロボット「つくえ先生」のために作りました。親はスマホからロボットに「憑依」できます。机の様子を見て子どもの声を聞き、打った文章をロボットにしゃべらせます。手順そのものは、どんな用途にも使えます。

---

## 1. なぜ既製の WebRTC を使わないのか

よく使われるもの（Google の libwebrtc、GStreamer の `webrtcbin`、Python の `aiortc`）は依存するものが多く、QNX には移植されていません。**libdatachannel** は小さくて移植しやすいのですが、データチャネル用に `usrsctp` が必要で、SCTP の部品まで移植したくはありませんでした。

ブラウザが映像と音声を「受け取るだけ」なら、必要なものはずっと少なくて済みます。

| 部品 | 役目 | 使うもの |
|---|---|---|
| ICE | Pi とブラウザの間の UDP の通り道を見つける | **libjuice**（C、小さくて移植しやすい） |
| DTLS | 相手を確かめ、SRTP の鍵を決める | **OpenSSL**（QNX SDP 8.0 に付属） |
| SRTP | RTP/RTCP を暗号化する | **libsrtp 2.7**（C） |
| H.264 | 映像の圧縮 | **openh264**（C++。Pi 4 なら C の実装で足りる） |
| Opus | 音声の圧縮 | **libopus 1.5**（C） |
| JPEG | カメラの MJPEG を展開する、静止画を書く | **libjpeg**（QNX SDP 8.0 に付属） |

SCTP もデータチャネルも使いません。それ以外は `tsukue_rtc.cpp` の約900行です。

## 2. ライブラリを makefile 1つでクロスビルドする

git が使える機械で [`native/webrtc/prepare.sh`](../../native/webrtc/prepare.sh) を実行し、バージョンを固定したソースを取ってきます。そのあと SDP の環境でビルドします。

```bat
E:\QNX\qnx800\qnxsdp-env.bat
cd native\webrtc
make -f build.mk -j8
```

[`build.mk`](../../native/webrtc/build.mk) は、それぞれのライブラリのソースを一覧で指定して `qcc -Vgcc_ntoaarch64le` / `q++` でコンパイルし、`ntoaarch64-ar` でまとめます。ライブラリごとの注意点です。

- **libjuice**：`src/*.c` を `-DUSE_NETTLE=0 -DJUICE_STATIC` でコンパイルします。SHA や HMAC は自前のものを持っています。
- **libsrtp 2.7**：configure がないので、[`config/config.h`](../../native/webrtc/config/config.h) を用意します。暗号には OpenSSL を使います（`OPENSSL 1`、`aes_icm_ossl.c`、`aes_gcm_ossl.c`、`hmac_ossl.c`）。
  - **罠**：`#define GCM 1` と `#define HAVE_AES_192 1` も必要です。ないと `srtp_aes_icm_192` や `srtp_aes_gcm_128` が「宣言されていない」になります。
  - **v2.7.0** に固定してください。`main` ブランチは 3.x の API で、関数の形が全部変わっています。
- **openh264**：エンコーダー・common・processing の `*.cpp` を、アセンブリなしでビルドします。Pi 4 なら C の実装でも、640×480・15fps を1コアで圧縮できます。
  - `GENERATED_VERSION_HEADER` は **定義しないでください**。値に関係なく、定義すると `#include "version_gen.h"` が有効になります。
- **libopus 1.5.2**：ライブラリに付いている `celt_sources.mk`、`silk_sources.mk`、`opus_sources.mk` をそのまま `include` します（中身はただの make の変数です）。浮動小数点版を `-DOPUS_BUILD -DVAR_ARRAYS -DHAVE_LRINTF` でビルドします。
- **リンク**：`-ljpeg -lm -lssl -lcrypto -lsocket`。QNX では BSD ソケットの関数が **libsocket** に入っています。

## 3. コマを渡す：生の YUY2 ではなく MJPEG で

`tsukue_rtc` は、標準入力から1行の見出しと、続けてコマを読みます。

- `Y <幅> <高さ>\n` のあとに、生の YUY2 のコマ（`usbcam -y`）
- `J <幅> <高さ>\n` のあとに、1コマごとに `[4バイトの長さ][JPEG]`（`usbcam -Y`）

> **罠1：生のコマがずれる。** 640×480・25fps の生の YUY2 は、USB の等時転送で毎秒約15MBが必要です。カメラはもっと遅いコマ間隔を選ばせてくれませんでした。コマの大きさは正しいのに、カメラの中のバッファーがあふれて、絵が **1/3ずれて** いました（あるコマの下1/3と、次のコマの上の部分がつながる）。MJPEG なら必要な量は約1/20です。libjpeg で展開し（`jpeg_mem_src`、`out_color_space = JCS_YCbCr`、`JDCT_IFAST`）、640×480 でも Pi で数ミリ秒です。

エラーの扱いに注意が必要です。libjpeg の標準の `error_exit` は `exit()` を呼びます。昔ながらの `setjmp`/`longjmp` を使ったエラー処理にして、壊れたコマが1枚来ても配信全体が止まらないようにします。

```cpp
struct JErr { jpeg_error_mgr mgr; jmp_buf jb; };
static void jerr_exit(j_common_ptr c) { longjmp(((JErr *)c->err)->jb, 1); }
```

（C++ の `throw` で libjpeg の C の関数をまたぐと `std::terminate` になります。）

## 4. 接続の手続き：HTTP の POST 1回（WHEP 方式）

ブラウザは「受け取るだけ」の申し込みを作り、ICE の候補が出そろうのを待ってから SDP を POST します。

```js
const pc = new RTCPeerConnection();
pc.addTransceiver('video', {direction: 'recvonly'});
pc.addTransceiver('audio', {direction: 'recvonly'});
pc.ontrack = e => video.srcObject = e.streams[0];
await pc.setLocalDescription(await pc.createOffer());
await new Promise(r => pc.iceGatheringState == 'complete' ? r() :
  (pc.onicegatheringstatechange = () => pc.iceGatheringState == 'complete' && r()));
const res = await fetch('/whep', {method: 'POST', headers: {'Content-Type': 'application/sdp'},
                                  body: pc.localDescription.sdp});
await pc.setRemoteDescription({type: 'answer', sdp: await res.text()});
```

`tsukue_rtc` は `201 Created` と SDP で返事をします。`make_answer()` で大事なところは次のとおりです。

- **コーデックを選ぶ。** H.264 は `packetization-mode=1` のもの（`profile-level-id=42e01f` を優先）、音声は `opus/48000/2`。それ以外の m 行は、ポート `0` と `a=inactive` で断ります。
- **BUNDLE と rtcp-mux。** 映像と音声で、ICE と DTLS の通り道を1本にまとめます（`a=group:BUNDLE 0 1`、`a=rtcp-mux`）。
- **`a=setup:passive`。** ブラウザが DTLS のクライアント、こちらがサーバーです。返事をするだけなので、このほうが簡単です。
- **`a=fingerprint:sha-256 …`。** 起動時に作る自己署名の証明書（ECDSA P-256）の指紋です。
- **`a=msid` と `a=ssrc … cname`。** 映像と音声に同じストリーム ID を付けます。`e.streams[0]` に両方が入り、ブラウザが口の動きと声をそろえます。

> **罠2：`.local` の候補。** Chrome は LAN のアドレスを mDNS の名前（`abcd.local`）で隠しますが、libjuice はこれを引けません。その候補は捨てます。それでもつながります。Pi は「従う側」なので、ブラウザからの確認パケットが Pi に届き、libjuice はブラウザのアドレスを **peer-reflexive** 候補として覚えます。

## 5. libjuice で ICE

```cpp
juice_config_t cfg{};
cfg.local_port_range_begin = 50000; cfg.local_port_range_end = 50099;
cfg.cb_state_changed = on_state; cfg.cb_gathering_done = on_gathered; cfg.cb_recv = on_recv;
cfg.user_ptr = session;
agent = juice_create(&cfg);
juice_set_remote_description(agent, "a=ice-ufrag:…\r\na=ice-pwd:…\r\n" + candidates);  // 先に相手：こちらは従う側
juice_gather_candidates(agent);
// cb_gathering_done を待ち、juice_get_local_description() の a= 行を返事にコピーする
```

ここから先のパケットは、`juice_send()` と `cb_recv` を全部通ります。DTLS も SRTP も SRTCP も、同じ通り道を使います。

## 6. 自分の通り道の上で DTLS、それから SRTP の鍵

届いたパケットは、最初の1バイトで振り分けます（[RFC 7983](https://www.rfc-editor.org/rfc/rfc7983)）。**20〜63 は DTLS、128〜191 は RTP/RTCP** です。

OpenSSL は、こちらが中身を入れるメモリの BIO から DTLS を読みます。書く側には、レコードを1つずつ別のパケットとして送る **自作の BIO** を使います。メモリの BIO だと、複数のメッセージがくっついて1つのパケットになってしまいます。

```cpp
static int bio_write(BIO *b, const char *in, int len) {
    Session *s = (Session *)BIO_get_data(b);
    juice_send(s->agent, in, len);                 // DTLS のレコード1つ ＝ UDP のパケット1つ
    return len;
}
static long bio_ctrl(BIO *, int cmd, long, void *) {
    return cmd == BIO_CTRL_FLUSH ? 1 : cmd == BIO_CTRL_DGRAM_QUERY_MTU ? 1200 : 0;
}
...
SSL_CTX_set_tlsext_use_srtp(ctx, "SRTP_AES128_CM_SHA1_80");
SSL_set_bio(ssl, rbio /* BIO_s_mem */, wbio /* 自作の BIO */);
SSL_set_mtu(ssl, 1200); SSL_set_accept_state(ssl);
```

DTLS のパケットが届くたびに `BIO_write(rbio, …)` で入れて、`SSL_do_handshake()` を呼びます。50ミリ秒ごとにタイマーで `DTLSv1_handle_timeout()` を呼び、失われたメッセージを送り直します。

ハンドシェイクが終わったら：

1. **相手を確かめる。** `SSL_get1_peer_certificate()` の SHA-256 を、申し込みの `a=fingerprint` と比べます。これをしないと、DTLS は誰も確かめていないのと同じです。
2. **鍵を取り出す。**

```cpp
unsigned char km[60];
SSL_export_keying_material(ssl, km, 60, "EXTRACTOR-dtls_srtp", 19, nullptr, 0, 0);
// クライアントの鍵 | サーバーの鍵 | クライアントの salt | サーバーの salt   （16+16+14+14）
// こちらは DTLS のサーバー → 送るのはサーバーの鍵と salt、受けるのはクライアントの鍵と salt
srtp_policy_t p{}; srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtp);
srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtcp);
p.ssrc.type = ssrc_any_outbound; p.key = tx_key_salt; srtp_create(&tx, &p);
```

## 7. RTP：H.264、Opus、それにブラウザが欲しがる RTCP

**H.264。** openh264 は Annex-B 形式の NAL を出すので、開始コードを取り除きます。約1150バイトまでの NAL はそのまま1パケットで送り、それより大きいものは **FU-A** に分けます（先頭は `(nal[0] & 0xE0) | 28`、2バイト目に S と E のビット）。RTP のマーカービットは各コマの最後のパケットに付け、時刻は 90kHz で数えます。

WebRTC で大事なエンコーダーの設定：

```cpp
p.iUsageType = CAMERA_VIDEO_REAL_TIME;  p.iRCMode = RC_BITRATE_MODE;
p.bPrefixNalAddingCtrl = false;          // SVC の prefix NAL（type 14）を出さない：ブラウザが嫌う
p.eSpsPpsIdStrategy = CONSTANT_ID;       p.uiIntraPeriod = fps * 4;   // 念のため4秒ごとに IDR
sl.uiProfileIdc = PRO_BASELINE;          sl.sSliceArgument.uiSliceMode = SM_SINGLE_SLICE;
```

**頼まれたらキーフレーム。** 届いた RTCP を `srtp_unprotect_rtcp()` で戻します。**PLI**（PT 206、FMT 1）か **FIR**（FMT 4）が来たら、次のコマで `ForceIntraFrame(true)` を呼びます。あとから見始めた人にも、すぐに絵が出ます。

**Opus。** 16kHz・モノラルの20ミリ秒（320サンプル）ずつ圧縮します。**Opus の RTP の時刻は必ず 48kHz** なので、1コマごとに 960 ずつ進めます。途切れたあとは実際の時刻に合わせ直し、マーカービットを立てます。

**送信レポート（SR）。** 1秒ごとに、それぞれの流れについて RTCP SR を送り、RTP の時刻と NTP の実時刻の対応を知らせます。映像も音声も、同じ `g_t0` から数えています。SR があると、ブラウザが声と絵をそろえて再生します。

**何人かで見る。** POST が来るたびに1人分の接続を足し、最大3人までにします。いっぱいなら、いちばん古い人に空けてもらいます。圧縮は1回だけで、パケットの暗号化と送信を人数分くり返します。

## 8. QNX のリアルタイム優先度を使う

机のロボットは、たくさんのことを同時にしています。音声認識（Whisper）、音声合成、AI とのやり取り、JPEG の圧縮。QNX では、スレッドごとに「どれくらい大事か」を決められます。

```cpp
static void set_rt(int prio) {
    sched_param sp{}; sp.sched_priority = prio;
    pthread_setschedparam(pthread_self(), SCHED_RR, &sp);
}
// 映像の圧縮スレッド：set_rt(12)   音声スレッド：set_rt(13)   ほかは標準の 10 のまま
```

実機で確かめます。

```
# pidin -p tsukue_rtc
     pid tid name               prio STATE
488292422   1 tsukue_rtc          10r SIGWAITINFO
488292422   3 tsukue_rtc          12r CONDVAR      ← 映像の圧縮
488292422   6 tsukue_rtc          13r RECEIVE      ← Opus の音声
```

音声スレッドを映像より上にしたのはわざとです。映像のコマが30ミリ秒遅れても目では分かりませんが、声が30ミリ秒途切れると耳で分かります。同じロボットのスピーカーへの送信スレッドは FIFO 25 で動いています。CPU を使い切るループを8本動かしても、そのスレッドの最大待ち時間は 0.0ms でした（リアルタイム優先度なしでは 32ms）。考え方は同じです。

## 9. おまけ：同じコマから HLS を、約200行で

WebRTC は UDP を使い、家の外からつなぐには TURN サーバーも要ります。**HLS** はただの HTTPS です。[`hls_mux.h`](../../native/webrtc/src/hls_mux.h) は、圧縮し直さずに、エンコーダーの出力を **CMAF / 分割 MP4** に詰めます。

- 初期化セグメント：`ftyp` ＋ `moov`（`avc1`/`avcC` の映像トラックと `Opus`/`dOps` の音声トラック）＋ `mvex/trex`
- 約1秒ずつのメディアセグメント：`moof`（`mfhd`、トラックごとの `traf`：`tfhd` は default-base-is-moof、`tfdt`、`trun`）＋ `mdat`
- 各セグメントは IDR で始まるように、エンコーダーにちょうどよいタイミングで IDR を出させます
- 再生リストは `#EXT-X-MAP` と `#EXT-X-VERSION:7` で、最新の8セグメントを載せます

切り出しは、直近15秒以内に誰かが再生リストを取りに来たときだけ動きます。Safari はそのまま再生でき、Chrome・Edge・Firefox は hls.js で、VLC でも再生できます。遅れは2〜4秒です。

> **罠3：Chrome が `InputSampleRate = 16000` の `dOps` を断る。** 仕様ではこの欄は「参考情報」なので、マイクの本当の周波数を書いていました。ところが Chrome の MSE は、初期化セグメントごと受け付けませんでした（"audiovideo SourceBuffer error"）。**48000** と書いてください。自分のセグメントと ffmpeg のセグメントをヘッドレス Chrome の `MediaSource` に入れて、箱ごとに見比べて見つけました。

## 10. 罠のまとめ

| # | 症状 | 原因 | 対策 |
|---|---|---|---|
| 1 | 絵が1/3ずれる | 生の YUY2 640×480 でカメラのバッファーがあふれる | MJPEG で受けて libjpeg で展開する |
| 2 | Chrome と ICE がつながらない | `.local` の mDNS 候補 | 捨てて、peer-reflexive に任せる |
| 3 | HLS で「audiovideo SourceBuffer error」 | `dOps` の InputSampleRate が 16000 | 48000 と書く |
| 4 | **USB の仕組みが丸ごと消える**（`/dev/usb/` がなくなり、マイクもカメラもシリアルも止まる） | 2つのプロセスが同じ UVC カメラから同時に映像を取った（例：静止画を撮っている間に見張りが再起動した） | `usbcam` に `fcntl` の排他ロック。消えたら `sh /proc/boot/usb_start.sh` で戻せる（再起動は不要） |
| 5 | `/dev/shmem` に静止画が出てこない | `/dev/shmem` への `rename()` が断られる | 失敗したらファイルをコピーする |
| 6 | 見る側がつなぎ直し続け、映像がカクカクする | 「新しい人が勝つ」作りで、2人がお互いを延々と追い出していた | 複数人で見られるようにし、`failed` のときだけつなぎ直す |
| 7 | `hls_mux.h` を直したのにバイナリが変わらない | `all:` より前に書いたヘッダーの依存行が、make の既定のターゲットになった | `.DEFAULT_GOAL := all` |

## 11. 結果

Raspberry Pi 4（QNX 8.0）と、同じ LAN の Chromium で測りました。

- WHEP の返事まで **51ms**。ICE → DTLS → 最初のコマまで1秒かからない
- **640×480 の H.264、約13fps・約620kbps、パケットの損失 0**
- **Opus は毎秒50パケット、補間したサンプル 0**。机の小さいマイク（ピークが数百）も、AGC で最大24倍まで持ち上げる
- HLS：1秒ずつの fMP4。ffprobe と Chrome の MSE で確認済み

## この先

- **LAN の外から**：VPS に TURN（coturn）を立てて、`juice_config_t.turn_servers` に渡します。HLS なら nginx や Cloudflare を前に置くだけです。
- **双方向の音声**：音声の m 行を `recvonly` から `sendrecv` にして、親の Opus を Pi で展開します。
- **ハードウェアでの圧縮**：Pi 4 の VideoCore の H.264 は、QNX 8.0 ではまだ使えません。640×480 なら openh264 のソフトウェア処理で足ります。

---

*[つくえ先生 / Tsukue-sensei](../../README.md) の一部として、QNX Global Hackathon 2026 のために作りました。MIT ライセンス。他者のソフトのライセンスは [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md) にあります。*
