#!/bin/bash
# Fetch Open JTalk + hts_engine API (pinned) and lay them out for the flat QNX Makefile.
# Run in this folder (Linux, WSL, or the bash that comes with the QNX SDP), then:
#   source qnxsdp-env.sh (or run qnxsdp-env.bat on Windows) && make -j8
set -e
HTS=214e26dfb7f728ff9db39c14a59db709abcc121d
OJT=462fc38e7520aa89e4d32b2611749208528c901e
rm -rf src upstream && mkdir -p src/hts src/ojt/mecab upstream
git clone -q https://github.com/r9y9/hts_engine_API.git upstream/hts && git -C upstream/hts checkout -q $HTS
git clone -q https://github.com/r9y9/open_jtalk.git upstream/ojt && git -C upstream/ojt checkout -q $OJT
cp -r upstream/hts/src/lib upstream/hts/src/include src/hts/
cp upstream/hts/src/COPYING src/hts/COPYING
O=upstream/ojt/src
cp -r $O/jpcommon $O/mecab2njd $O/njd $O/njd2jpcommon $O/njd_set_accent_phrase $O/njd_set_accent_type \
      $O/njd_set_digit $O/njd_set_long_vowel $O/njd_set_pronunciation $O/njd_set_unvoiced_vowel \
      $O/text2mecab $O/bin src/ojt/
cp -r $O/mecab/src src/ojt/mecab/
cp $O/COPYING src/ojt/COPYING
rm -f src/ojt/mecab/src/mecab-dict-index.cpp
# mecab's config.h is normally made by configure on Linux; it is portable to QNX/aarch64 as is.
# (upstream generates it with CMake; use the one CMake makes, or the copy in this folder)
cp qnx_config.h src/ojt/mecab/src/config.h
# QNX: fpos_t is opaque (no __pos member) -> use ftell()
python3 - <<'PY'
p = "src/hts/lib/HTS_misc.c"; s = open(p).read()
old = s[s.index("      fpos_t pos;"):s.index("#endif                          /* _WIN32 || __CYGWIN__ || __APPLE__ || __ANDROID__ */") + len("#endif                          /* _WIN32 || __CYGWIN__ || __APPLE__ || __ANDROID__ */")]
s = s.replace(old, "      /* portable: fpos_t is opaque on QNX (no __pos member) */\n      return (size_t) ftell((FILE *) fp->pointer);")
open(p, "w").write(s)
PY
echo "ready: now run make (with the QNX SDP environment)"
