# Codelab: Stream live video and audio to a browser with WebRTC — natively on QNX 8.0

日本語版: [webrtc-on-qnx8_ja.md](webrtc-on-qnx8_ja.md)

**A Raspberry Pi 4 running QNX 8.0 sends its USB camera and microphone straight to a phone's browser: H.264 + Opus over DTLS-SRTP. There is no gateway, no Linux box and no media server in between. About 1,100 lines of C++.**

| | |
|---|---|
| Level | Advanced: you know C/C++, a little networking, and what SDP looks like |
| Time | 2–3 hours, or 30 minutes if you only build and run the finished code |
| Target | Raspberry Pi 4 running the QNX 8.0 (QNX Everywhere) image |
| Host | QNX SDP 8.0 on Windows or Linux (`qcc` / `q++`, GNU make). No CMake needed |
| You need | A UVC webcam (see the [webcam codelab](uvc-webcam-on-qnx8.md)), optionally a USB microphone, and a phone or PC on the same LAN |
| Finished code | [`native/webrtc/`](../../native/webrtc/): [`src/tsukue_rtc.cpp`](../../native/webrtc/src/tsukue_rtc.cpp), [`src/hls_mux.h`](../../native/webrtc/src/hls_mux.h) and [`build.mk`](../../native/webrtc/build.mk) (MIT) |

## What you'll build

`tsukue_rtc` is one process that reads camera frames on stdin and serves them to browsers:

```sh
usbcam -Y -r 15 -f 3 | tsukue_rtc -l 0.0.0.0 -p 5709     # camera → WebRTC (+ HLS) on :5709
tsukue_rtc -T 640x480 -H -l 0.0.0.0                       # no camera: test pattern + a test page on /
```

Open `http://<pi>:5709/` on a phone and live video appears, about 0.3 s behind. The same process can also serve the stream as **HLS** (`/hls/index.m3u8`), which works in VLC and through any HTTPS proxy.

```
 USB camera ──MJPEG──► usbcam ──stdin──► tsukue_rtc ───────────────────────────────► browser
                                          │ libjpeg decode → I420                     (WHEP POST,
 USB mic ──► ear.py ──UDP 16 kHz PCM──►   │ openh264 (H.264)     [RR prio 12]          <video>)
                                          │ libopus  (Opus)      [RR prio 13]
                                          │ RTP / RTCP SR, H.264 FU-A
                                          │ libsrtp  (SRTP)  ◄── keys from DTLS (OpenSSL)
                                          │ libjuice (ICE)   ──► UDP
                                          └ fMP4 packager → /hls/*.m4s
```

What you'll learn:

- how to cross-build **libjuice, libsrtp, openh264 and libopus** for QNX with a plain makefile,
- the WebRTC handshake, piece by piece: **SDP offer/answer → ICE → DTLS → SRTP keys**,
- how to drive **OpenSSL's DTLS** over a transport that you own (custom BIO),
- RTP packetization of H.264 (**FU-A**), keyframes on **PLI**, Opus timing, **RTCP sender reports** for lip sync,
- how to use **QNX real-time priorities**, so the voice keeps flowing while the CPU is busy,
- how to package the same frames as **HLS (CMAF/fMP4)** by hand,
- seven traps we hit on QNX 8 / Pi 4, and how to get out of each one.

> We built this for a desk tutor robot ("つくえ先生"). A parent can "possess" the robot from a phone: watch the desk and hear the child live, and type lines that the robot speaks. The tutorial itself is generic.

---

## 1. Why no off-the-shelf WebRTC stack?

The usual choices (Google's libwebrtc, GStreamer's `webrtcbin`, Python `aiortc`) bring big dependency trees and have no QNX port. **libdatachannel** is small and portable, but it needs `usrsctp` for data channels, and we did not want to port an SCTP stack.

A browser that only *receives* media needs much less:

| Piece | Job | Library |
|---|---|---|
| ICE | find a UDP path between Pi and browser | **libjuice** (C, small, portable) |
| DTLS | authenticate the peers, agree on SRTP keys | **OpenSSL**, which ships with QNX SDP 8.0 |
| SRTP | encrypt RTP/RTCP | **libsrtp 2.7** (C) |
| H.264 | video encoder | **openh264** (C++, C path is enough on a Pi 4) |
| Opus | audio encoder | **libopus 1.5** (C) |
| JPEG | decode camera MJPEG, write stills | **libjpeg**, which ships with QNX SDP 8.0 |

No SCTP and no data channels. Everything else is about 900 lines in `tsukue_rtc.cpp`.

## 2. Cross-build the libraries with one makefile

Fetch pinned sources with [`native/webrtc/prepare.sh`](../../native/webrtc/prepare.sh) on any machine with git, then build inside the SDP environment:

```bat
E:\QNX\qnx800\qnxsdp-env.bat
cd native\webrtc
make -f build.mk -j8
```

[`build.mk`](../../native/webrtc/build.mk) compiles each library from an explicit source list with `qcc -Vgcc_ntoaarch64le` / `q++` and archives it with `ntoaarch64-ar`. Notes for each library:

- **libjuice:** compile `src/*.c` with `-DUSE_NETTLE=0 -DJUICE_STATIC`. It has its own SHA/HMAC code.
- **libsrtp 2.7:** there is no configure step, so we provide [`config/config.h`](../../native/webrtc/config/config.h). Use the OpenSSL back end (`OPENSSL 1`, `aes_icm_ossl.c`, `aes_gcm_ossl.c`, `hmac_ossl.c`).
  - **Trap:** you also need `#define GCM 1` and `#define HAVE_AES_192 1`. Without them, `srtp_aes_icm_192` / `srtp_aes_gcm_128` are undeclared.
  - Pin **v2.7.0**. The `main` branch is the 3.x API, which changes every call.
- **openh264:** encoder + common + processing `*.cpp`, without the assembly. A Pi 4 encodes 640×480 at 15 fps on one core in C.
  - Do **not** define `GENERATED_VERSION_HEADER`. Any value switches on `#include "version_gen.h"`.
- **libopus 1.5.2:** `include` the library's own `celt_sources.mk`, `silk_sources.mk` and `opus_sources.mk` (they are plain make variables) and build the float variant with `-DOPUS_BUILD -DVAR_ARRAYS -DHAVE_LRINTF`.
- **Link:** `-ljpeg -lm -lssl -lcrypto -lsocket`. On QNX the BSD socket calls live in **libsocket**.

## 3. Feed it frames: MJPEG, not raw YUY2

`tsukue_rtc` reads a one-line header and then frames on stdin:

- `Y <w> <h>\n` followed by raw YUY2 frames (`usbcam -y`), or
- `J <w> <h>\n` followed by `[u32 length][JPEG]` per frame (`usbcam -Y`).

> **Trap 1: torn raw frames.** Raw YUY2 at 640×480/25 fps needs about 15 MB/s of isochronous bandwidth. The camera offered no slower frame interval. Frames arrived complete in size, but the camera's FIFO overflowed, so they were **rotated**: the bottom third of one frame plus the top of the next. MJPEG needs about 1/20 of the bandwidth. We decode it with libjpeg (`jpeg_mem_src`, `out_color_space = JCS_YCbCr`, `JDCT_IFAST`); 640×480 takes a few ms on the Pi.

Error handling matters: libjpeg's default `error_exit` calls `exit()`. Use the classic `setjmp`/`longjmp` error manager, so one corrupt frame never kills the stream:

```cpp
struct JErr { jpeg_error_mgr mgr; jmp_buf jb; };
static void jerr_exit(j_common_ptr c) { longjmp(((JErr *)c->err)->jb, 1); }
```

(A C++ `throw` through libjpeg's C frames would `std::terminate`.)

## 4. Signaling: one HTTP POST (WHEP style)

The browser makes an offer that only receives media, waits for its ICE candidates, and POSTs the SDP:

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

`tsukue_rtc` answers `201 Created` with SDP. The parts that matter in `make_answer()`:

- **Pick the codecs.** H.264 with `packetization-mode=1`, preferring `profile-level-id=42e01f`, and `opus/48000/2`. Reject every other m-line with port `0` and `a=inactive`.
- **BUNDLE + rtcp-mux.** Video and audio share one ICE/DTLS transport: `a=group:BUNDLE 0 1`, `a=rtcp-mux`.
- **`a=setup:passive`.** The browser is the DTLS client and we are the DTLS server. This is simpler, because we only answer.
- **`a=fingerprint:sha-256 …`** of our self-signed certificate (ECDSA P-256, generated at start-up).
- **`a=msid` / `a=ssrc … cname`.** Use the same stream id for both tracks, so `e.streams[0]` holds both and the browser lip-syncs them.

> **Trap 2: `.local` candidates.** Chrome hides LAN addresses behind mDNS names (`abcd.local`), which libjuice cannot resolve. Drop those candidates. It still works: the Pi is the *controlled* agent, the browser's connectivity checks reach the Pi's host candidates, and libjuice learns the browser's address as a **peer-reflexive** candidate.

## 5. ICE with libjuice

```cpp
juice_config_t cfg{};
cfg.local_port_range_begin = 50000; cfg.local_port_range_end = 50099;
cfg.cb_state_changed = on_state; cfg.cb_gathering_done = on_gathered; cfg.cb_recv = on_recv;
cfg.user_ptr = session;
agent = juice_create(&cfg);
juice_set_remote_description(agent, "a=ice-ufrag:…\r\na=ice-pwd:…\r\n" + candidates);  // first: we are controlled
juice_gather_candidates(agent);
// wait for cb_gathering_done, then copy the a= lines of juice_get_local_description() into the answer
```

From here on, `juice_send()` and `cb_recv` carry every packet: DTLS, SRTP and SRTCP all share one 5-tuple.

## 6. DTLS over your own transport, then SRTP keys

Demultiplex incoming datagrams by their first byte ([RFC 7983](https://www.rfc-editor.org/rfc/rfc7983)): **20–63 is DTLS, 128–191 is RTP/RTCP.**

OpenSSL reads DTLS from a memory BIO that you fill. For writing, use a **custom BIO** that sends each record as its own datagram. A memory BIO would glue the flights together.

```cpp
static int bio_write(BIO *b, const char *in, int len) {
    Session *s = (Session *)BIO_get_data(b);
    juice_send(s->agent, in, len);                 // one DTLS record = one UDP datagram
    return len;
}
static long bio_ctrl(BIO *, int cmd, long, void *) {
    return cmd == BIO_CTRL_FLUSH ? 1 : cmd == BIO_CTRL_DGRAM_QUERY_MTU ? 1200 : 0;
}
...
SSL_CTX_set_tlsext_use_srtp(ctx, "SRTP_AES128_CM_SHA1_80");
SSL_set_bio(ssl, rbio /* BIO_s_mem */, wbio /* our BIO */);
SSL_set_mtu(ssl, 1200); SSL_set_accept_state(ssl);
```

Feed each DTLS datagram with `BIO_write(rbio, …)` and call `SSL_do_handshake()`. Every 50 ms, a timer calls `DTLSv1_handle_timeout()` so that lost flights are sent again.

When the handshake completes:

1. **Check the peer.** Compare the SHA-256 of `SSL_get1_peer_certificate()` with the `a=fingerprint` from the offer. Without this check, DTLS authenticates nobody.
2. **Export the keys.**

```cpp
unsigned char km[60];
SSL_export_keying_material(ssl, km, 60, "EXTRACTOR-dtls_srtp", 19, nullptr, 0, 0);
// client key | server key | client salt | server salt   (16+16+14+14)
// we are the DTLS server → send with server key+salt, receive with client key+salt
srtp_policy_t p{}; srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtp);
srtp_crypto_policy_set_aes_cm_128_hmac_sha1_80(&p.rtcp);
p.ssrc.type = ssrc_any_outbound; p.key = tx_key_salt; srtp_create(&tx, &p);
```

## 7. RTP: H.264, Opus and the RTCP that browsers want

**H.264.** openh264 emits Annex-B NAL units. Strip the start codes. NALs up to ~1150 bytes go out as single-NAL packets. Bigger ones are split into **FU-A** fragments (indicator `(nal[0] & 0xE0) | 28`, header with S/E bits). The RTP marker bit goes on the last packet of each frame, and the clock is 90 kHz.

Encoder settings that matter for WebRTC:

```cpp
p.iUsageType = CAMERA_VIDEO_REAL_TIME;  p.iRCMode = RC_BITRATE_MODE;
p.bPrefixNalAddingCtrl = false;          // no SVC prefix NALs (type 14): browsers dislike them
p.eSpsPpsIdStrategy = CONSTANT_ID;       p.uiIntraPeriod = fps * 4;   // an IDR every 4 s anyway
sl.uiProfileIdc = PRO_BASELINE;          sl.sSliceArgument.uiSliceMode = SM_SINGLE_SLICE;
```

**Keyframes on demand.** Unprotect incoming RTCP with `srtp_unprotect_rtcp()`. When you see a **PLI** (PT 206, FMT 1) or **FIR** (FMT 4), call `ForceIntraFrame(true)` on the next frame. A new viewer then sees a picture straight away.

**Opus.** We encode 20 ms frames of 16 kHz mono (320 samples). The **RTP clock of Opus is always 48 kHz**, so the timestamp grows by 960 per frame. After a gap, realign it with the wall clock and set the marker bit.

**Sender reports.** Once a second, send an RTCP SR for each stream that maps its RTP clock to NTP wall time. Both clocks count from the same `g_t0`. With SRs in place, the browser lines up voice and picture.

**Several viewers.** Each POST adds a session, up to 3; when full, the oldest one makes room. The encoder runs once, and its packets are protected and sent per session.

## 8. Use QNX real-time priorities

A desk robot does a lot at once: speech recognition (Whisper), TTS, an AI client, a JPEG encoder. QNX lets each thread say how much it matters:

```cpp
static void set_rt(int prio) {
    sched_param sp{}; sp.sched_priority = prio;
    pthread_setschedparam(pthread_self(), SCHED_RR, &sp);
}
// encoder thread: set_rt(12)   audio thread: set_rt(13)   everything else stays at the default 10
```

Check it on the target:

```
# pidin -p tsukue_rtc
     pid tid name               prio STATE
488292422   1 tsukue_rtc          10r SIGWAITINFO
488292422   3 tsukue_rtc          12r CONDVAR      ← video encoder
488292422   6 tsukue_rtc          13r RECEIVE      ← Opus audio
```

The audio thread sits above the video encoder on purpose: a video frame that is 30 ms late is invisible, but a 30 ms gap in a voice is not. On the same robot, the speaker thread runs at FIFO 25. Under 8 busy loops, its longest wait stayed at 0.0 ms, against 32 ms without a real-time priority. That is the same idea one layer down.

## 9. Bonus: HLS from the same frames, in 200 lines

WebRTC needs UDP, and from outside the house also a TURN server. **HLS** is plain HTTPS. [`hls_mux.h`](../../native/webrtc/src/hls_mux.h) packages the encoder's output into **CMAF / fragmented MP4** without re-encoding:

- an init segment: `ftyp` + `moov` (one `avc1`/`avcC` track and one `Opus`/`dOps` track) + `mvex/trex`,
- media segments of about 1 s: `moof` (`mfhd`, one `traf` per track with `tfhd` default-base-is-moof, `tfdt`, `trun`) + `mdat`,
- each segment starts with an IDR, which the encoder makes on time,
- a playlist with `#EXT-X-MAP`, `#EXT-X-VERSION:7` and the last 8 segments.

Packaging only runs while someone fetched the playlist in the last 15 s. Players: Safari plays it natively; Chrome, Edge and Firefox play it via hls.js; VLC works too. The delay is 2–4 s.

> **Trap 3: Chrome rejects `dOps` with `InputSampleRate = 16000`.** The spec says this field is informational, so we wrote the real microphone rate. Chrome's MSE refused the whole init segment ("audiovideo SourceBuffer error"). Write **48000**. We found this by appending our segments and ffmpeg's segments into a headless Chrome `MediaSource` and comparing them box by box.

## 10. The traps, all in one place

| # | Symptom | Cause | Fix |
|---|---|---|---|
| 1 | Picture rotated by a third | raw YUY2 640×480 overruns the camera FIFO | take MJPEG and decode it with libjpeg |
| 2 | ICE never pairs with Chrome | `.local` mDNS candidates | drop them and rely on peer-reflexive |
| 3 | HLS: "audiovideo SourceBuffer error" | `dOps` InputSampleRate 16000 | write 48000 |
| 4 | **The whole USB stack disappears** (`/dev/usb/` gone; mic, camera and serial all dead) | two processes streaming from the same UVC camera at once (e.g. a still photo while the watcher restarts) | an exclusive `fcntl` lock in `usbcam`; restart the stack with `sh /proc/boot/usb_start.sh` (no reboot needed) |
| 5 | Still JPEG never appears in `/dev/shmem` | `rename()` into `/dev/shmem` is refused | fall back to copying the file |
| 6 | Viewer keeps reconnecting, picture stutters | two viewers in "newest wins" mode kicked each other out forever | allow several sessions; reconnect only on `failed` |
| 7 | Edited `hls_mux.h`, binary unchanged | a header rule placed before `all:` became make's default goal | `.DEFAULT_GOAL := all` |

## 11. Results

Measured on a Raspberry Pi 4 (QNX 8.0), with Chromium on the same LAN:

- WHEP answer in **51 ms**; ICE → DTLS → first frame in well under a second
- **640×480 H.264 at ~13 fps, ~620 kbps, 0 packets lost**
- **Opus at 50 packets/s, 0 concealed samples**; AGC lifts the quiet desk mic (peaks of a few hundred) up to ×24
- HLS: 1 s fMP4 segments; validated with ffprobe and in Chrome MSE

## Where to go next

- **Outside the LAN:** run TURN (coturn) on a VPS and pass it to `juice_config_t.turn_servers`. For HLS, put nginx or Cloudflare in front.
- **Two-way audio:** add a `recvonly` → `sendrecv` audio m-line and decode the parent's Opus on the Pi.
- **Hardware encoding:** the Pi 4's VideoCore H.264 block is not exposed on QNX 8.0 yet. openh264 in software is enough for 640×480.

---

*Part of [つくえ先生 / Tsukue-sensei](../../README.md), built for the QNX Global Hackathon 2026. MIT licensed. Third-party licenses: [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md).*
