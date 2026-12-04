"""fake_sensor: stands in for the micro:bit until hardware is wired.
Writes for WRITE_SEC, then goes quiet for QUIET_SEC, repeating."""
import os, time
from common import send, cfg, WATCH_PORT
W = float(cfg("WRITE_SEC", "5")); Q = float(cfg("QUIET_SEC", "8"))
while True:
    t0 = time.time()
    while time.time() - t0 < W:
        send(WATCH_PORT, "sensor", dev="mbit_desk", active=True); time.sleep(0.5)
    t0 = time.time()
    while time.time() - t0 < Q:
        send(WATCH_PORT, "sensor", dev="mbit_desk", active=False); time.sleep(0.5)
