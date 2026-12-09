#!/bin/sh
# Fetch third-party sources for tsukue_rtc (pinned to the commits we tested).
set -e
mkdir -p third_party && cd third_party
fetch() { [ -d "$1" ] || git clone -q https://github.com/$2 "$1"; (cd "$1" && git checkout -q "$3"); }
fetch libjuice paullouisageneau/libjuice  933814f4ebf9cbe5546e705dafec9c72d12214c9
fetch libsrtp  cisco/libsrtp              ee1a77c9f9dc02c42bda9901038c500c5efe4cfa
fetch openh264 cisco/openh264             78783f195ce116ecbaea83f7fac0ea8a355518b5
fetch opus     xiph/opus                  ddbe48383984d56acd9e1ab6a090c54ca6b735a6
