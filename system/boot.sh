#!/bin/sh
# tsukue-sensei: called from /system/etc/startup/post_startup.sh at boot (as root).
# Starts every part of the teacher under SLM, which restarts anything that dies.
D=/data/tsukue
mkdir -p $D/log
(
  # 0) QNX's camera service grabs every UVC camera; usbcam talks to ours directly, so stop it.
  slay -f sensor >/dev/null 2>&1
  # 1) The Pi has no clock of its own: read the DS3231 RTC on I2C first.
  [ -x $D/ds3231 ] && $D/ds3231 -s >> $D/log/boot.log 2>&1
  # 2) No RTC (or it lost its time): wait up to 90 s for NTP. Start anyway if offline.
  n=0
  while [ "$(date +%Y)" -lt 2025 ] && [ $n -lt 90 ]; do sleep 1; n=$((n+1)); done
  echo "$(date) tsukue boot (waited ${n}s for clock)" >> $D/log/boot.log
  slm -n /dev/slm-tsukue $D/app/slm-tsukue.xml >> $D/log/boot.log 2>&1 &
  # Slide screen on the HDMI monitor: wait for the QNX window manager, then start the kiosk as qnxuser.
  ( for i in $(seq 1 60); do pidin -f a | grep -q fullscreen-winmgr && break; sleep 1; done; sleep 5
    /usr/bin/sudo -i -u qnxuser /bin/bash -l -c $D/kiosk.sh > $D/log/kiosk.log 2>&1 ) &
  # 3) A few minutes later NTP has had its chance: copy the clock back into the RTC.
  sleep 300
  [ -x $D/ds3231 ] && $D/ds3231 -w >> $D/log/boot.log 2>&1
) &
