# Tsukue-Sensei — a desk AI tutor that keeps teaching even when the AI is down

**Category:** Robotics & Medical
**Also entering:** Best Use of QNX-specific Technologies, Best Codelab/Tutorial ([UVC webcam driver on QNX 8.0](https://github.com/tinycore-hisanori/tsukue-sensei-qnx/blob/main/docs/codelab/uvc-webcam-on-qnx8.md))
**Target:** Raspberry Pi 4 (8 GB), QNX SDP 8.0 (QNX Everywhere quick-start image), aarch64le
**Repository:** https://github.com/tinycore-hisanori/tsukue-sensei-qnx (MIT)

---

## Inspiration

My son is in 4th grade. Like most kids, he studies at home alone after school, and I can't sit next to him every day.

AI tutors already exist, and they are smart. But a two-year study with 18 U.S. middle schools found that an AI tutor added almost nothing, because **the students hardly used it** (NBER working paper w35620). The real problem isn't how smart the AI is. The problem is that a child won't open the app.

So I built a tutor that **lives on the desk and starts the lesson itself**. It rings the bell, shows the slides, speaks, notices when the pencil stops, and calls the child back. Because it is physically there all the time, it has to behave like an appliance, not like an app. It must start at power-on and keep the timetable even when the network or the AI service fails. A child must not be able to silence it by pulling a cable. That is exactly what QNX is built for.

## What it does

- **Runs the lesson.** It follows a timetable (25–45 min lessons with breaks that always come) and makes a daily plan from the Japanese national curriculum, grades 4–6, plus junior-high entrance-exam units.
- **Teaches with slides and a voice.** Science and social-studies slides with diagrams appear on an HDMI screen. The teacher's face on an M5Stack reads each slide aloud. Its mouth moves with the voice and its face shows emotions.
- **Relates lessons to what the child likes.** Electric circuits are explained as a loop railway, and Japan's 47 prefectures as stages in a game map.
- **Watches the desk with a camera.** A USB webcam measures how much of the desk is moving, every half second. When the pencil and hands stop for too long, the teacher steps in, in three levels:
  1. a gentle nudge,
  2. a hint, given after the teacher **takes a photo of the notebook and sends it to the AI**,
  3. a note in the parent's report.
- **Never gives the answer.** The AI is told to give one hint at a time in 4th-grade words, and to say "show me again" when it can't read the notebook.
- **Listens.** Press the B button and ask a question by voice. The audio is recorded with our own USB-mic driver, turned into text by whisper.cpp **on the Pi**, and answered by the AI in about 2 seconds.
- **Reports to the parent.** A parent page shows the timetable, quiz results, stalls, how often the child asked for help, and what they asked.
- **Teaches note-taking for a 10-year-old.** It doesn't ask for perfect notes: three colours, write only what matters, one diagram. "If you can read it later, that's a pass."

## How it uses QNX (where to look)

Everything below runs on QNX 8.0 on the Pi. Nothing is offloaded to a Linux board.

| What | QNX technology | Where to look |
|---|---|---|
| **USB webcam driver (UVC).** Negotiates MJPEG/YUY2 with PROBE/COMMIT and reads high-bandwidth isochronous transfers (3 × 1024 bytes per microframe). Rebuilds frames from the payload headers, adds the missing JPEG Huffman tables, and has a motion "watch" mode. | `libusbdi`: `usbd_connect`, `usbd_attach`, `usbd_select_interface`, `usbd_setup_isochronous_stream`, `usbd_setup_vendor` | `native/usbcam/usbcam.c` (`main`, `vs_req`, `iso_done`, `add_packet`, `watch_frame`, `write_jpeg`) |
| **USB microphone driver (UAC1).** The stock `io-snd` rejected this mic's descriptors, so we wrote our own isochronous capture with 48 kHz → 16 kHz mono conversion. | `libusbdi` isochronous streams | `native/usbmic/usbmic.c` |
| **Real-time clock.** The Pi has no RTC, so we added a DS3231 on I2C. Time is set at boot, so the timetable is right even offline. | `devctl(DCMD_I2C_SENDRECV / DCMD_I2C_SEND)` on `/dev/i2c1` | `native/rtc/ds3231.c` (`rtc_read`, `rtc_write`, `rtc_set`) |
| **Self-healing services.** Nine processes run under the System Launch and Monitor. Kill the AI bridge and it is back in about 1 s, while the bell, the breaks and the watcher keep running. | **SLM** (`repair=restart`) | `app/slm-tsukue.xml`, `system/boot.sh` |
| **Boot customisation.** At power-on: RTC → clock → our SLM → camera service released to our driver → Weston kiosk with the slides. | `post_startup.sh` hook, `slm -n`, Weston `kiosk-shell` | `system/boot.sh`, `system/kiosk.sh`, `system/kiosk-weston.ini` |
| **Speech synthesis on QNX.** Open JTalk + hts_engine built with `qcc`. Only one line needed patching (glibc's `fpos_t.__pos` → `ftell()`). | QNX SDP toolchain (`qcc -Vgcc_ntoaarch64le`) | `native/openjtalk/` (`Makefile`, `prepare.sh`) |
| **Speech recognition on QNX.** whisper.cpp / ggml (CPU, NEON) built with `qcc`, kept loaded as a server. The decoder window is fitted to the audio length (about 5× faster). | QNX SDP toolchain | `native/whisper/` (`Makefile`, `stt.cpp`) |
| **Face and voice link.** USB-C serial to the M5Stack at 921600 bps, with credit-based audio streaming and a heartbeat. | `devc-serusb` (SDP), POSIX termios | `app/face_link.py`, `m5face/m5face.ino` |
| **Event bus.** Small UDP messages between processes. A separate, append-only logger means a child can't wipe the record. | — | `app/common.py`, `app/logger.py`, `app/watch.py` |

**Proof that it runs on QNX:** the demo video is filmed on the Pi running QNX 8.0. The build output of each native tool is a QNX aarch64le ELF made with `qcc`, and `pidin arg` lists the services under SLM.

## How we built it

- **Hardware:**
  - Raspberry Pi 4 (QNX 8.0)
  - M5Stack Core (face, speaker, three buttons) on USB-C
  - a USB webcam and a USB microphone
  - a DS3231 RTC module on I2C
  - an HDMI monitor
- **Native code:** C for the drivers and tools, and C/C++ ports (Open JTalk, whisper.cpp), all built with the QNX SDP 8.0 toolchain on Windows.
- **Services:** Python 3 on QNX, standard library only. The Claude API is called with `urllib`, the camera with our own driver, and speech with our own ports.
- **AI:**
  - Claude, via the Anthropic Messages API, for hints, notebook reviews, analogies and voice answers.
  - A daily call cap. When the cloud is unreachable or the cap is reached, a built-in fallback teacher answers.
  - Lesson slides can be prepared ahead and stored on the Pi, so a lesson needs no API call at all.

## Challenges we ran into

- **The microphone.**
  - QNX lists endpoint 0 first in every interface, so opening "endpoint 0" opened the control pipe. We now match endpoints by address.
  - Sending SET_CUR to a fixed-rate interface STALLed and jammed the hub's transaction translator.
- **The webcam.**
  - The first try requested too many isochronous transfers at once, the xHCI ring overflowed ("out of TRBs"), and the USB stack froze.
  - Then we mistook the camera's normal empty packets between frames for failures. We found both by dumping the raw URB buffers and analysing them offline.
  - QNX's own `sensor` service also claims every UVC camera, so the boot script now releases it.
- **Silent AI replies.** The model spent its whole token budget on hidden thinking. We turn thinking off for short spoken replies.
- **Slow AI replies.** Each reply took 11 s. The cause was the DHCP-provided DNS list: its first server never answered, so every lookup waited 10 s. Fixed, replies now take about 2 s.

## Accomplishments we're proud of

- Two USB class drivers (audio and video) written from scratch on libusbdi and working on real hardware.
- Speech in and speech out entirely on the QNX Pi, with no Linux helper board.
- Power on → the teacher wakes up, sets the clock from the RTC, and starts the lesson. Unplug the network and it still teaches.

## What we learned

- On QNX, a USB device is a set of descriptors and pipes that you drive directly. Once the descriptors are understood, a class driver is a few hundred lines.
- For a device a child uses every day, "it keeps working" matters more than "it is smart". SLM and separate processes made that cheap to get.

## What's next

- Use the camera image to point at mistakes on the page (a servo-driven LED pointer, limited by a QNX resource manager so it can never aim at the child's face).
- A daily report to the parent's phone.
- More grades and languages. The curriculum table and decks are plain JSON.

## Built with

QNX SDP 8.0 · Raspberry Pi 4 · C · C++ · Python · libusbdi · SLM · Weston · Open JTalk · whisper.cpp · Anthropic Claude API · M5Stack (M5Unified, M5Stack-Avatar)

---

## Build and run (summary — full steps in README)

- **QNX version:** SDP 8.0.0, QNX Everywhere Raspberry Pi 4 image
- **Target:** Raspberry Pi 4 (aarch64le), real hardware
- **Toolchain:** `qcc -Vgcc_ntoaarch64le` (SDP 8.0 on Windows; Linux host also works)

```sh
cd native/usbcam    && make          # then on the Pi: chown root:root usbcam && chmod 4755 usbcam
cd native/usbmic    && make
cd native/rtc       && make
cd native/openjtalk && ./prepare.sh && make -j8
cd native/whisper   && ./prepare.sh && make -j8
```

Copy `app/` to `/data/tsukue/app` and `system/*` plus the binaries to `/data/tsukue`, then add `/data/tsukue/boot.sh` to `/system/etc/startup/post_startup.sh`. Reboot.
