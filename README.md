# Tsukue-Sensei (つくえ先生) — a desk AI tutor on QNX

A study companion for an elementary-school kid, built for the **QNX Global Hackathon 2026**.
It runs on a **Raspberry Pi 4 with QNX 8.0** and talks through an **M5Stack** face.

- Plans the day's lessons from the Japanese school curriculum (grades 4–6) plus entrance-exam (中学受験) units
- Shows illustrated slides on an HDMI monitor in kiosk mode, and narrates each slide
- Notices when the child is stuck, gives hints, and reports to the parent
- **Speaks with on-device Japanese TTS** (Open JTalk ported to QNX) through the M5Stack speaker, with lip-sync
- **Looks at the notebook** through a USB webcam with a custom UVC driver (libusbdi)
- **Listens through a USB microphone** using a custom libusbdi UAC1 driver and **whisper.cpp ported to QNX**
- Starts by itself at power-on (SLM), keeps time offline with a DS3231 RTC

## Architecture

```
 USB mic ──usbmic(libusbdi)──► ear.py ──► stt (whisper.cpp) ──┐
                                                               ▼
 lesson_sched ─► UDP event bus (5700–5706) ◄─► ai_bridge (Claude API / mock)
      ▲               │        │
 watch/sensor         ▼        ▼
                   web_ui   face_link ──open_jtalk──► USB serial ──► M5Stack (face, speaker, A/B/C buttons)
                 (Weston kiosk + Epiphany on HDMI)
 all supervised by SLM; ds3231 sets the clock at boot
```

| Folder | What |
|---|---|
| `app/` | Python services (QNX `python3`), SLM config, curriculum JSON |
| `system/` | `boot.sh` (called from post_startup), kiosk launcher, Weston config |
| `native/usbmic/` | USB Audio Class 1 mic capture with QNX libusbdi (isochronous IN) |
| `native/usbcam/` | USB Video Class (UVC) webcam still grabber with QNX libusbdi (MJPEG over high-bandwidth isochronous IN) |
| `native/usbcam/` | USB Video Class (UVC) webcam still grabber with QNX libusbdi (MJPEG over high-bandwidth isochronous IN) |
| `native/rtc/` | DS3231 RTC tool over QNX I2C (`/dev/i2c1`) |
| `native/openjtalk/` | Flat Makefile + fetch script to build Open JTalk + hts_engine with `qcc` |
| `native/whisper/` | Flat Makefile + fetch script to build whisper.cpp (CPU, NEON) with `qcc`; `stt.cpp` server |
| `m5face/` | Arduino sketch for M5Stack (M5Unified + M5Stack-Avatar) |
| `docs/SPEC_ja.md` | Design notes (Japanese) |

## Build (QNX SDP 8.0, aarch64le)

```sh
cd native/usbmic   && make
cd native/usbcam   && make     # then: chown root:root usbcam && chmod 4755 usbcam
cd native/rtc      && make
cd native/openjtalk && ./prepare.sh && make -j8 && ./build_dic.sh   # build_dic runs on Linux/WSL
cd native/whisper  && ./prepare.sh && make -j8
```
Models: `ggml-base-q5_1.bin` from huggingface.co/ggerganov/whisper.cpp.
Voice: tohoku-f01 (`.htsvoice`) from github.com/icn-lab/htsvoice-tohoku-f01.

## Install on the Pi

Copy `app/` to `/data/tsukue/app`, binaries/dictionary/voice/models to `/data/tsukue`,
`system/*` to `/data/tsukue`, and append `/data/tsukue/boot.sh` to `/system/etc/startup/post_startup.sh`.
Put your Anthropic API key in `/data/tsukue/secrets/anthropic_key` (without it, a built-in mock teacher is used).

## Third-party software and data

| Component | License |
|---|---|
| Open JTalk, hts_engine API | Modified BSD |
| mecab-naist-jdic | BSD |
| HTS voice "tohoku-f01" (Tohoku Univ.) | CC BY 4.0 |
| whisper.cpp / ggml | MIT |
| Whisper models (OpenAI) | MIT |
| M5Unified, M5Stack-Avatar | MIT |

These are fetched by the scripts and are not stored in this repository.

## License

MIT (this repository's own code). See `LICENSE`.
