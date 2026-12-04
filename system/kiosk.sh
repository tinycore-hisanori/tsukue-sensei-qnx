#!/bin/bash
# tsukue-sensei kiosk: Weston (kiosk shell) + Epiphany showing the slide screen, full screen.
# Runs as qnxuser; started by boot.sh.
export XDG_RUNTIME_DIR=/var/run/user/$(id -u)
export XKB_CONFIG_ROOT=/usr/share/X11/xkb
export XDG_CONFIG_HOME=$HOME/.config XDG_CONFIG_DIRS=/etc/xdg XDG_CACHE_HOME=$HOME/.cache
export XDG_DATA_HOME=$HOME/.local/share XDG_STATE_HOME=$HOME/.local/state XDG_DATA_DIRS=/usr/share
export XDG_SESSION_TYPE=wayland GDK_BACKEND=wayland GSK_RENDERER=cairo GDK_GL=gles
unset WAYLAND_DISPLAY
exec dbus-run-session -- bash -c '
  weston --config=/data/tsukue/kiosk-weston.ini --fullscreen &
  for i in $(seq 1 30); do ls $XDG_RUNTIME_DIR/wayland-* >/dev/null 2>&1 && break; sleep 1; done
  export WAYLAND_DISPLAY=$(basename $(ls $XDG_RUNTIME_DIR/wayland-* | grep -v lock | head -1))
  until curl -s -o /dev/null http://127.0.0.1:8080/; do sleep 2; done
  while true; do epiphany http://127.0.0.1:8080/slides; sleep 2; done
'
