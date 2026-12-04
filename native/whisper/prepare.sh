#!/bin/bash
# Fetch whisper.cpp (pinned) and lay it out for the flat QNX Makefile, then: make -j8 (QNX SDP env).
set -e
WC=197887742188b0ca0368e350b6815e57a80e1375
rm -rf upstream ggml src include app && mkdir -p app
git clone -q https://github.com/ggml-org/whisper.cpp.git upstream && git -C upstream checkout -q $WC
cp -r upstream/ggml upstream/src upstream/include .
cp stt.cpp app/stt.cpp
cat > ggml/src/ggml-version.h <<'H'
#pragma once
#define GGML_VERSION "1.1.0"
#define GGML_COMMIT  "1978877"
#define GGML_VERSION_MAJOR (1)
#define GGML_VERSION_MINOR (1)
#define GGML_VERSION_PATCH (0)
H
echo "ready: now run make -j8 (with the QNX SDP environment)"
echo "models: https://huggingface.co/ggerganov/whisper.cpp (ggml-base-q5_1.bin) -> /data/tsukue/models/"
