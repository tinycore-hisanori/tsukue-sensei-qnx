# Third-party software and data

This repository's own code is MIT licensed (see `LICENSE`). The projects below are **not** included in the repository. The build scripts download them at pinned versions, or you download them yourself. Each one stays under its own license.

| Component | Used for | License | Source |
|---|---|---|---|
| Open JTalk 1.11 (r9y9 fork, commit 462fc38e) | Japanese text-to-speech front end | Modified BSD | https://github.com/r9y9/open_jtalk |
| hts_engine API (commit 214e26df) | Speech waveform generation | Modified BSD | https://github.com/r9y9/hts_engine_API |
| MeCab / mecab-naist-jdic (inside Open JTalk) | Japanese morphological analysis and dictionary | BSD (MeCab is also LGPL/GPL; used under BSD), NAIST-jdic BSD | included in Open JTalk |
| HTS voice "tohoku-f01" | Teacher's voice (neutral / happy / sad / angry) | CC BY 4.0 — © Tohoku University, Nose & Ito Laboratory | https://github.com/icn-lab/htsvoice-tohoku-f01 |
| whisper.cpp / ggml (commit 19788774) | Speech recognition on the Pi | MIT | https://github.com/ggml-org/whisper.cpp |
| Whisper model weights (ggml-base-q5_1) | Speech recognition model | MIT (OpenAI) | https://huggingface.co/ggerganov/whisper.cpp |
| M5Unified | M5Stack display, speaker and buttons | MIT | https://github.com/m5stack/M5Unified |
| M5Stack-Avatar | Teacher's face on the M5Stack | MIT | https://github.com/stack-chan/m5stack-avatar |

## Patches we apply

- **hts_engine API** `src/lib/HTS_misc.c`: `HTS_ftell` uses `ftell()` instead of reading `fpos_t.__pos`, a glibc detail that does not exist on QNX. See `native/openjtalk/prepare.sh`.
- **MeCab**: we use a `config.h` for QNX (`native/openjtalk/qnx_config.h`).
- **whisper.cpp**: no source changes. We add a flat `Makefile` for `qcc`, a generated `ggml-version.h`, and our own server front end (`native/whisper/stt.cpp`).

## Attribution for the voice (CC BY 4.0)

Speech is synthesized with the HTS voice "tohoku-f01" by Tohoku University (Nose & Ito Laboratory), licensed under CC BY 4.0. The voice is used as-is.

## Services

- Anthropic Claude API, used under Anthropic's terms. You need your own API key, stored at `/data/tsukue/secrets/anthropic_key` and never committed.
