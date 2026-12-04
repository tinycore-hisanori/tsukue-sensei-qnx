#!/bin/bash
# Build the Japanese dictionary (mecab-naist-jdic, UTF-8) on a Linux/WSL host.
# The binary dictionary is little-endian and works as is on QNX/aarch64.
set -e
[ -d upstream/ojt ] || { echo "run prepare.sh first"; exit 1; }
g++ -O2 -DHAVE_CONFIG_H -DCHARSET_UTF_8 -DMECAB_CHARSET=utf-8 -DMECAB_UTF8_USE_ONLY -DDIC_VERSION=102 \
    -DMECAB_DEFAULT_RC='"dummy"' -DMECAB_WITHOUT_SHARE_DIC -DPACKAGE='"open_jtalk"' -DVERSION='"1.11"' \
    -Isrc/ojt/mecab/src upstream/ojt/src/mecab/src/mecab-dict-index.cpp src/ojt/mecab/src/*.cpp -o mecab-dict-index
rm -rf dic && cp -r upstream/ojt/src/mecab-naist-jdic dic && cd dic
for f in left-id rewrite pos-id right-id; do cp _$f.def $f.def; done
../mecab-dict-index -d . -o . -f UTF-8 -t utf-8
tar czf ../dic.tar.gz char.bin matrix.bin sys.dic unk.dic left-id.def right-id.def pos-id.def rewrite.def COPYING
echo "dic.tar.gz ready (copy to /data/tsukue and extract into /data/tsukue/dic)"
